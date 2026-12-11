#!/usr/bin/env node
// grbl-notify.js - phone notifications for the polargraph, through ntfy.sh (install the ntfy
// app and subscribe to TOPIC). Connects to a running CNCjs server like a pendant does.
//
// Pushes:
//   alarms   GRBL error/ALARM lines, the Uno resetting or locking, the port closing during a job,
//            a job that stops moving (stall), under-voltage during a job, CNCjs not reachable
//   info     plot finished, plotter waiting for you (M0/M1 pause or M6 pen change),
//            Pi started (with power and service state)
// Pushes that fail (no internet, ntfy down) are kept in pending-pushes.json and sent later.
// In quiet hours, info pushes arrive silently; alarms always ring.
//
// It never opens the serial port itself: opening it toggles DTR, which resets the Uno, and the
// firmware then assumes the pen is at home. It only joins the port once CNCjs already has it
// open, and checks again every LIST_EVERY_MS. It never sends anything to the plotter.
//
// Setup on the Pi:
//   mkdir ~/grbl-notify && cd ~/grbl-notify
//   (copy this file here; pi-install-helper on the PC does)
//   npm install socket.io-client@2 jsonwebtoken
//   NTFY_TOPIC=your-topic node grbl-notify.js --test    (sends one test push, then exits)
//   NTFY_TOPIC=your-topic node grbl-notify.js           (runs; normally a systemd service)
// Settings come from the environment (set them in the service file, never in this repo):
//   NTFY_TOPIC    your ntfy topic (required)
//   NTFY_CLICK    page to open when a push is tapped, e.g. the CNCjs or status page (optional)
//   QUIET_HOURS   e.g. 22-7: info pushes arrive silently then (optional)
//   STALL_MIN     minutes without progress before a stall alarm (default 5)
//   GRBL_PORT, CNCJS_URL, CNCRC, NTFY_QUEUE (where unsent pushes wait)

const fs = require('fs');
const os = require('os');
const path = require('path');
const https = require('https');
const { execFile } = require('child_process');

// ---- settings --------------------------------------------------------------
const CNCJS_URL = process.env.CNCJS_URL || 'ws://localhost:8000';  // CNCjs address on the Pi
const PORT = process.env.GRBL_PORT || '/dev/ttyACM0';               // Uno serial port, as shown in CNCjs
const BAUDRATE = 115200;
const TOPIC = process.env.NTFY_TOPIC || 'polargraph-CHANGE-ME-1234'; // pick something hard to guess
const CNCRC = process.env.CNCRC || path.join(os.homedir(), '.cncrc'); // has CNCjs's secret
const CLICK_URL = process.env.NTFY_CLICK || '';
const QUIET_HOURS = process.env.QUIET_HOURS || '';
const STALL_MS = (Number(process.env.STALL_MIN) || 5) * 60 * 1000;
const QUEUE_FILE = process.env.NTFY_QUEUE || path.join(__dirname, 'pending-pushes.json');
const MIN_GAP_MS = 30 * 1000;              // at most one error push per 30 s (bursts are batched)
const LIST_EVERY_MS = 10 * 1000;           // how often to look for CNCjs opening the port
const MAX_LINES = 20;                      // lines per push (ntfy cuts messages over 4 KB)
const RESET_QUIET_MS = 5 * 1000;           // after a "reset mid-plot" push, skip the banner push
const TICK_MS = 5 * 1000;                  // stall and power checks
const RETRY_MS = 60 * 1000;                // retry unsent pushes this often
const QUEUE_MAX = 50;                      // unsent pushes kept
const QUEUE_MAX_AGE_MS = 24 * 3600 * 1000; // older unsent pushes are dropped
const BOOT_WINDOW_S = 600;                 // started this soon after boot = the Pi (re)started
const BOOT_PUSH_DELAY_MS = 90 * 1000;      // give the services time to start before reporting
const SERVICES = ['cncjs', 'grbl-notify', 'pi-helper'];
// ---------------------------------------------------------------------------

function log(...a) { console.log(new Date().toISOString(), ...a); }

// ---- pure helpers (tested in tests/grbl-notify.test.js) --------------------------

/** True when date falls in quiet hours like "22-7" (hours, may wrap past midnight). */
function inQuietHours(date, spec) {
  const m = /^\s*(\d{1,2})\s*-\s*(\d{1,2})\s*$/.exec(spec || '');
  if (!m) return false;
  const from = Number(m[1]) % 24, to = Number(m[2]) % 24, h = date.getHours();
  if (from === to) return false;
  return from < to ? h >= from && h < to : h >= from || h < to;
}

/** 3723000 -> "1 h 02 m", 125000 -> "2 m 05 s". */
function fmtDuration(ms) {
  const s = Math.max(0, Math.round(ms / 1000));
  const h = Math.floor(s / 3600), m = Math.floor(s / 60) % 60;
  if (h) return `${h} h ${String(m).padStart(2, '0')} m`;
  return `${m} m ${String(s % 60).padStart(2, '0')} s`;
}

/** The pause CNCjs makes for a program pause (M0/M1) or a tool (pen) change (M6), or ''. */
function programPause(s) {
  const r = s && s.hold && s.holdReason && String(s.holdReason.data || '');
  return /^M[016]$/.test(r || '') ? r : '';
}

/** Follows CNCjs's sender:status for the finished, waiting and stall pushes.
 *  send(kind, title, message, priority): kind 'info' or 'alarm'. */
class JobWatch {
  constructor(send, stallMs) {
    this.send = send;
    this.stallMs = stallMs;
    this.startTime = 0;
    this.clear();
  }

  clear() {
    this.name = '';
    this.received = -1;
    this.total = 0;
    this.progressAt = 0;
    this.running = false;
    this.sawRunning = false;     // only a job seen running gets a "finished" push
    this.held = false;
    this.finishedSent = false;
    this.waitingSent = false;
    this.stallSent = false;
  }

  status(s, now) {
    if (!s) return;
    const start = Number(s.startTime) || 0;
    if (!start) { this.startTime = 0; this.clear(); return; }   // no job, or rewound after one
    if (start !== this.startTime) { this.startTime = start; this.clear(); this.progressAt = now; }
    this.name = String(s.name || this.name || 'the drawing');
    this.total = Number(s.total) || 0;
    const received = Number(s.received) || 0;
    if (received !== this.received) { this.received = received; this.progressAt = now; this.stallSent = false; }
    if (this.held || s.hold) this.progressAt = now; // waiting on hold, or just resumed: not a stall
    this.held = !!s.hold;
    const pause = programPause(s);
    if (pause && !this.waitingSent) {
      this.waitingSent = true;
      const what = pause === 'M6' ? 'is waiting for a pen change' : 'is waiting for you';
      this.send('info', 'Polargraph waiting', `${this.name} ${what} (${pause} at line ${received + 1}). ` +
                'Check the pen, then press Resume in CNCjs.', 'high');
    } else if (!s.hold) {
      this.waitingSent = false;
    }
    if (s.finishTime && !this.finishedSent && this.sawRunning) {
      this.finishedSent = true;
      this.send('info', 'Polargraph finished', `${this.name} finished: ${this.total} lines in ` +
                `${fmtDuration(Number(s.finishTime) - start)}.`, 'default');
    }
    this.running = this.total > 0 && !s.finishTime && received < this.total;
    if (this.running) this.sawRunning = true;
  }

  tick(now) {
    if (this.held) this.progressAt = now;          // the clock only runs while not on hold
    if (this.running && !this.held && !this.stallSent && now - this.progressAt >= this.stallMs) {
      this.stallSent = true;
      this.send('alarm', 'Polargraph stalled', `${this.name}: no progress for ` +
                `${fmtDuration(now - this.progressAt)} at line ${this.received + 1} of ${this.total}. ` +
                'Check the plotter, the USB cable and CNCjs.', 'urgent');
    }
  }
}

/** Sends pushes through transport(push) -> Promise<HTTP status>; keeps failed ones in a file
 *  and retries them oldest first. A push is {title, message, priority, tags, at}. */
class Pusher {
  constructor(transport, file, opts = {}) {
    this.transport = transport;
    this.file = file;
    this.max = opts.max || QUEUE_MAX;
    this.maxAge = opts.maxAge || QUEUE_MAX_AGE_MS;
    this.queue = [];
    this.busy = false;
    try {
      const q = JSON.parse(fs.readFileSync(file, 'utf8'));
      if (Array.isArray(q)) this.queue = q;
    } catch (e) { /* no unsent pushes */ }
  }

  save() {
    try {
      if (this.queue.length) fs.writeFileSync(this.file, JSON.stringify(this.queue));
      else if (fs.existsSync(this.file)) fs.unlinkSync(this.file);
    } catch (e) { log('cannot save unsent pushes:', e.message); }
  }

  /** Queue a push and try to send everything waiting. Returns a promise for tests. */
  push(p) {
    this.queue.push({ ...p, at: p.at || Date.now() });
    if (this.queue.length > this.max) this.queue.splice(0, this.queue.length - this.max);
    return this.flush();
  }

  async flush(now = Date.now()) {
    if (this.busy) return;
    this.busy = true;
    try {
      this.queue = this.queue.filter((p) => now - p.at < this.maxAge);
      while (this.queue.length) {
        const p = this.queue[0];
        const late = now - p.at > 2 * 60 * 1000;
        const msg = late ? `${p.message}\n(from ${new Date(p.at).toTimeString().slice(0, 5)}, sent late)` : p.message;
        let status;
        try { status = await this.transport({ ...p, message: msg }); } catch (e) { status = 0; }
        if (status >= 200 && status < 300) { this.queue.shift(); continue; }
        if (status >= 400 && status < 500 && status !== 429) {   // refused for good: don't retry forever
          log('ntfy refused a push for good: HTTP', status, p.title);
          this.queue.shift();
          continue;
        }
        break;                                    // no internet / ntfy busy: try again later
      }
    } finally {
      this.busy = false;
      this.save();
    }
  }
}

/** ntfy headers for one push: info pushes go silent in quiet hours. */
function ntfyHeaders(p, date, quiet, click) {
  let priority = p.priority;
  if (p.kind === 'info' && inQuietHours(date, quiet)) priority = 'low';
  const h = { Title: p.title, Priority: priority, Tags: p.tags || (p.kind === 'info' ? 'pencil2' : 'warning') };
  if (click) h.Click = click;
  return h;
}

/** Bits of vcgencmd get_throttled: under-voltage now / since boot. */
function powerFlags(text) {
  const m = /=\s*(0x[0-9a-f]+)/i.exec(text || '');
  if (!m) return null;
  const v = parseInt(m[1], 16);
  return { uvNow: !!(v & 0x1), uvBoot: !!(v & 0x10000), hex: m[1] };
}

// ---- the running service ----------------------------------------------------

function httpsTransport(p) {
  return new Promise((resolve, reject) => {
    const req = https.request({
      hostname: 'ntfy.sh',
      path: '/' + encodeURIComponent(TOPIC),
      method: 'POST',
      timeout: 15000,
      headers: ntfyHeaders(p, new Date(), QUIET_HOURS, CLICK_URL),
    }, (res) => { res.resume(); resolve(res.statusCode); });
    req.on('timeout', () => req.destroy(new Error('timeout')));
    req.on('error', reject);
    req.end(p.message);
  });
}

function run(cmd, args) {
  return new Promise((resolve) => {
    execFile(cmd, args, { timeout: 5000 }, (err, stdout) => resolve(err && !stdout ? '' : String(stdout)));
  });
}

function main() {
  if (TOPIC.includes('CHANGE-ME')) {
    console.error('Set NTFY_TOPIC to your ntfy topic first (see the setup notes at the top).');
    process.exit(1);
  }

  const pusher = new Pusher(httpsTransport, QUEUE_FILE);
  function send(kind, title, message, priority) {
    log(title + ':', message);
    pusher.push({ kind, title, message, priority });
  }
  setInterval(() => pusher.flush(), RETRY_MS);
  if (pusher.queue.length) log(pusher.queue.length, 'unsent push(es) from before; sending');

  if (process.argv.includes('--test')) {
    // One test push, then stop (does not touch CNCjs or the plotter).
    httpsTransport({ kind: 'alarm', title: 'Polargraph notifier test', priority: 'default', tags: 'white_check_mark',
                     message: `grbl-notify can reach your phone. CNCjs secret read from ${CNCRC}.` })
      .then((code) => {
        const ok = code >= 200 && code <= 299;
        console.log(ok ? `Test push sent to ntfy topic "${TOPIC}". Check your phone.` : `ntfy answered HTTP ${code}`);
        process.exit(ok ? 0 : 1);
      })
      .catch((e) => { console.error('Cannot reach ntfy.sh:', e.message); process.exit(1); });
    return;
  }

  let rc;
  try {
    rc = JSON.parse(fs.readFileSync(CNCRC, 'utf8'));
  } catch (e) {
    console.error(`Cannot read the CNCjs settings ${CNCRC} (${e.message}).`,
                  'If CNCjs runs as another user, set CNCRC to its .cncrc.');
    process.exit(1);
  }
  if (!rc.secret) {
    console.error(`${CNCRC} has no "secret": start CNCjs once so it writes one.`);
    process.exit(1);
  }
  const jwt = require('jsonwebtoken');
  const io = require('socket.io-client');
  const token = jwt.sign({ id: '', name: 'grbl-notify' }, rc.secret, { expiresIn: '3650d' });

  let lastSent = 0;
  let lastReceived = 0; // lines acknowledged by GRBL in the current job
  let pending = [];
  let joined = false;     // listening to PORT through CNCjs
  let jobRunning = false;
  let connectErrorSent = false;
  let resetAlertAt = 0;   // when the last "reset mid-plot" push went out
  let flushTimer = null;
  const job = new JobWatch(send, STALL_MS);
  let power = { sentFor: 0, bootAtStart: null };   // under-voltage push once per job

  function flush() {
    flushTimer = null;
    if (!pending.length) return;
    lastSent = Date.now();
    const isAlarm = pending.some((l) => /^ALARM/i.test(l));
    const shown = pending.slice(0, MAX_LINES);
    if (pending.length > MAX_LINES) shown.push(`... and ${pending.length - MAX_LINES} more`);
    send('alarm', isAlarm ? 'Polargraph ALARM' : 'Polargraph error', shown.join('\n'), isAlarm ? 'urgent' : 'high');
    pending = [];
  }

  function report(line) {
    pending.push(`${line} (around line ${lastReceived + 1})`);
    const wait = lastSent + MIN_GAP_MS - Date.now();
    if (wait <= 0) flush();
    else if (!flushTimer) flushTimer = setTimeout(flush, wait); // batch bursts, never drop them
  }

  // Something that is always worth a message right away (not batched).
  function alert(title, message) { send('alarm', title, message, 'urgent'); }

  // Under-voltage during a job: the "now" bit, or the "since boot" bit turning on mid-job
  // (catches dips shorter than the 5 s between checks).
  async function checkPower() {
    if (!jobRunning || power.sentFor === job.startTime) return;
    const f = powerFlags(await run('vcgencmd', ['get_throttled']));
    if (!f) return;
    if (power.bootAtStart === null) power.bootAtStart = f.uvBoot;
    if (f.uvNow || (f.uvBoot && !power.bootAtStart)) {
      power.sentFor = job.startTime;
      send('alarm', 'Polargraph power', `Under-voltage during ${job.name} (around line ${lastReceived + 1}, ` +
           `flags ${f.hex}). The Uno or the motors may misbehave: check the drawing and the power supply.`, 'high');
    }
  }

  setInterval(() => { job.tick(Date.now()); checkPower(); }, TICK_MS);

  // The Pi (re)started: one push once the services had time to come up.
  if (os.uptime() < BOOT_WINDOW_S) {
    setTimeout(async () => {
      const states = (await run('systemctl', ['is-active', ...SERVICES])).trim().split(/\s+/);
      const f = powerFlags(await run('vcgencmd', ['get_throttled']));
      const down = SERVICES.filter((s, i) => states[i] !== 'active');
      const lines = [
        `Pi started at ${new Date(Date.now() - os.uptime() * 1000).toTimeString().slice(0, 5)}.`,
        down.length ? `Not running: ${down.map((s) => `${s} (${states[SERVICES.indexOf(s)] || '?'})`).join(', ')}.`
                    : 'All services running.',
        f ? (f.uvBoot ? `Under-voltage since boot (${f.hex}).` : 'No under-voltage since boot.') : 'Power flags unknown.',
      ];
      send(down.length || (f && f.uvBoot) ? 'alarm' : 'info', 'Polargraph Pi started', lines.join(' '),
           down.length || (f && f.uvBoot) ? 'high' : 'default');
    }, BOOT_PUSH_DELAY_MS);
  }

  const socket = io.connect(CNCJS_URL, { query: 'token=' + token });

  function lookForPort() {
    if (!joined && socket.connected) socket.emit('list');
  }
  setInterval(lookForPort, LIST_EVERY_MS);

  socket.on('connect', () => {
    console.log('Connected to CNCjs, waiting for it to open', PORT);
    connectErrorSent = false;
    joined = false;
    lookForPort();
  });

  // CNCjs answers 'list' with every port and whether a controller has it open.
  socket.on('serialport:list', (ports) => {
    const p = (ports || []).find((x) => x.port === PORT);
    if (!joined && p && p.inuse) {
      // CNCjs already has the port open, so this only joins that connection (no reset).
      socket.emit('open', PORT, { baudrate: BAUDRATE, controllerType: 'Grbl' }, (err) => {
        if (err) console.error('Could not join', PORT + ':', err);
        else if (!joined) { joined = true; console.log('Listening to', PORT); }
      });
    }
  });

  socket.on('serialport:open', (o) => {
    if (o && o.port && o.port !== PORT) return;
    joined = true;
    console.log('Listening to', PORT);
  });

  socket.on('serialport:close', (o) => {
    if (o && o.port && o.port !== PORT) return;
    const wasJob = jobRunning;
    joined = false;
    jobRunning = false;
    job.running = false;
    if (wasJob) alert('Polargraph port closed', `${PORT} closed during a job (around line ${lastReceived + 1}).`);
    else console.log(PORT, 'closed; waiting for CNCjs to open it again');
  });

  socket.on('serialport:error', (o) => {
    alert('Polargraph port error', `${PORT}: ${(o && (o.err || o.message)) || 'serial port error'}`);
  });

  socket.on('connect_error', (err) => {
    console.error(new Date().toISOString(), 'Cannot reach CNCjs:', err && err.message);
    // right after boot CNCjs is often still starting: only push once it should be up
    if (!connectErrorSent && os.uptime() > 180) {
      connectErrorSent = true;
      alert('Polargraph notifier', `Cannot reach CNCjs at ${CNCJS_URL}: ${err && err.message}`);
    }
  });

  socket.on('error', (err) => console.error('Socket error:', err));
  socket.on('disconnect', () => {
    joined = false;
    console.log('Disconnected from CNCjs, retrying...');
  });

  socket.on('sender:status', (s) => {
    if (!s) return;
    if (typeof s.received === 'number') lastReceived = s.received;
    if (typeof s.sent === 'number' && typeof s.total === 'number') {
      const was = jobRunning;
      jobRunning = s.total > 0 && s.sent > 0 && s.received < s.total;
      if (jobRunning && !was) power.bootAtStart = null;   // new job: read the boot flag afresh
    }
    job.status(s, Date.now());
  });

  socket.on('serialport:read', (data) => {
    const line = String(data).trim();
    if (/^(error|ALARM)/i.test(line) || /^\[Serial error/i.test(line)) {
      // [Serial error: line refused] (firmware 20261206): a damaged or glued line was not drawn
      console.log(new Date().toISOString(), line);
      report(line);
    } else if (/^\[Reset while moving/i.test(line)) {
      // firmware 20261206: reset mid-move, position lost, Uno locked in ALARM
      resetAlertAt = Date.now();
      alert('Polargraph reset mid-plot', `${line} (around line ${lastReceived + 1}). ` +
            'Park the pen at home, then send $H.');
    } else if (/\$H'?\|'?\$X/.test(line) || /to unlock/i.test(line)) {
      // ['$H'|'$X' to unlock]: the Uno is locked and will not draw until unlocked
      alert('Polargraph locked', `${line} The plotter refuses moves until $H (pen at home) or $X.`);
    } else if (/^\[Position restored/i.test(line)) {
      console.log(new Date().toISOString(), line);
    } else if (/^Grbl /.test(line)) {
      // Start-up banner: the Uno was reset. Older firmware then assumes the pen is at home;
      // the 20261206 build restores the saved position or locks (messages above).
      const justReported = Date.now() - resetAlertAt < RESET_QUIET_MS;
      if (jobRunning && !justReported) alert('Polargraph reset', `The Uno reset during a job (around line ${lastReceived + 1}). ` +
                            'Check where the pen is before going on.');
      else console.log(new Date().toISOString(), 'Uno reset:', line);
    }
  });
}

module.exports = { inQuietHours, fmtDuration, programPause, JobWatch, Pusher, ntfyHeaders, powerFlags };
if (require.main === module) main();
