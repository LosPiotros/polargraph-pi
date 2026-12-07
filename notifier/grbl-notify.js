#!/usr/bin/env node
// grbl-notify.js - push a phone notification when GRBL reports an error or alarm.
// Connects to a running CNCjs server like a pendant does, watches the serial
// output, and posts to ntfy.sh (install the ntfy app and subscribe to TOPIC).
//
// It never opens the serial port itself: opening it toggles DTR, which resets the
// Uno, and the firmware then assumes the pen is at home. It only joins the port
// once CNCjs already has it open, and checks again every LIST_EVERY_MS.
//
// Setup on the Pi:
//   mkdir ~/grbl-notify && cd ~/grbl-notify
//   (copy this file here)
//   npm install socket.io-client@2 jsonwebtoken
//   NTFY_TOPIC=your-topic node grbl-notify.js --test    (sends one test push, then exits)
//   NTFY_TOPIC=your-topic node grbl-notify.js           (runs; normally a systemd service)
// Settings can come from the environment: NTFY_TOPIC, GRBL_PORT, CNCJS_URL, CNCRC.

const fs = require('fs');
const os = require('os');
const path = require('path');
const https = require('https');
const jwt = require('jsonwebtoken');
const io = require('socket.io-client');

// ---- settings --------------------------------------------------------------
const CNCJS_URL = process.env.CNCJS_URL || 'ws://localhost:8000';  // CNCjs address on the Pi
const PORT = process.env.GRBL_PORT || '/dev/ttyACM0';               // Uno serial port, as shown in CNCjs
const BAUDRATE = 115200;
const TOPIC = process.env.NTFY_TOPIC || 'polargraph-CHANGE-ME-1234'; // pick something hard to guess
const CNCRC = process.env.CNCRC || path.join(os.homedir(), '.cncrc'); // has CNCjs's secret
const MIN_GAP_MS = 30 * 1000;              // at most one notification per 30 s
const LIST_EVERY_MS = 10 * 1000;           // how often to look for CNCjs opening the port
const MAX_LINES = 20;                      // lines per push (ntfy cuts messages over 4 KB)
const RESET_QUIET_MS = 5 * 1000;           // after a "reset mid-plot" push, skip the banner push
// ---------------------------------------------------------------------------

if (TOPIC.includes('CHANGE-ME')) {
  console.error('Set NTFY_TOPIC to your ntfy topic first (see the setup notes at the top).');
  process.exit(1);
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
const token = jwt.sign({ id: '', name: 'grbl-notify' }, rc.secret, { expiresIn: '3650d' });

let lastSent = 0;
let lastReceived = 0; // lines acknowledged by GRBL in the current job
let pending = [];
let joined = false;     // listening to PORT through CNCjs
let jobRunning = false;
let connectErrorSent = false;
let resetAlertAt = 0;   // when the last "reset mid-plot" push went out

function push(title, message, priority) {
  const req = https.request({
    hostname: 'ntfy.sh',
    path: '/' + encodeURIComponent(TOPIC),
    method: 'POST',
    headers: { Title: title, Priority: priority, Tags: 'warning' },
  }, (res) => {
    if (res.statusCode < 200 || res.statusCode > 299) {
      console.error(new Date().toISOString(), 'ntfy refused the message: HTTP', res.statusCode);
    }
    res.resume();
  });
  req.on('error', (e) => console.error(new Date().toISOString(), 'ntfy failed:', e.message));
  req.end(message);
}

let flushTimer = null;

function flush() {
  flushTimer = null;
  if (!pending.length) return;
  lastSent = Date.now();
  const isAlarm = pending.some((l) => /^ALARM/i.test(l));
  const shown = pending.slice(0, MAX_LINES);
  if (pending.length > MAX_LINES) shown.push(`... and ${pending.length - MAX_LINES} more`);
  push(isAlarm ? 'Polargraph ALARM' : 'Polargraph error',
       shown.join('\n'), isAlarm ? 'urgent' : 'high');
  pending = [];
}

function report(line) {
  pending.push(`${line} (around line ${lastReceived + 1})`);
  const wait = lastSent + MIN_GAP_MS - Date.now();
  if (wait <= 0) flush();
  else if (!flushTimer) flushTimer = setTimeout(flush, wait); // batch bursts, never drop them
}

// Something that is always worth a message right away (not batched).
function alert(title, message) {
  console.log(new Date().toISOString(), title + ':', message);
  push(title, message, 'urgent');
}

if (process.argv.includes('--test')) {
  // One test push, then stop (does not touch CNCjs or the plotter).
  const req = https.request({
    hostname: 'ntfy.sh',
    path: '/' + encodeURIComponent(TOPIC),
    method: 'POST',
    headers: { Title: 'Polargraph notifier test', Priority: 'default', Tags: 'white_check_mark' },
  }, (res) => {
    const ok = res.statusCode >= 200 && res.statusCode <= 299;
    console.log(ok ? `Test push sent to ntfy topic "${TOPIC}". Check your phone.`
                   : `ntfy answered HTTP ${res.statusCode}`);
    res.resume();
    process.exit(ok ? 0 : 1);
  });
  req.on('error', (e) => { console.error('Cannot reach ntfy.sh:', e.message); process.exit(1); });
  req.end(`grbl-notify can reach your phone. CNCjs secret read from ${CNCRC}.`);
  return; // eslint-disable-line no-unreachable -- allowed at the top level of a CommonJS module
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
  if (wasJob) alert('Polargraph port closed', `${PORT} closed during a job (around line ${lastReceived + 1}).`);
  else console.log(PORT, 'closed; waiting for CNCjs to open it again');
});

socket.on('serialport:error', (o) => {
  alert('Polargraph port error', `${PORT}: ${(o && (o.err || o.message)) || 'serial port error'}`);
});

socket.on('connect_error', (err) => {
  console.error(new Date().toISOString(), 'Cannot reach CNCjs:', err && err.message);
  if (!connectErrorSent) {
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
    jobRunning = s.total > 0 && s.sent > 0 && s.received < s.total;
  }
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
