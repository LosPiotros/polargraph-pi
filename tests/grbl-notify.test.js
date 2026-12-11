// Tests for grbl-notify.js's logic: node --test tests/grbl-notify.test.js
// Node's own test runner only; nothing here touches CNCjs, ntfy or the plotter.
const test = require('node:test');
const assert = require('node:assert');
const fs = require('fs');
const os = require('os');
const path = require('path');
const n = require('../notifier/grbl-notify.js');

function watch() {
  const sent = [];
  const w = new n.JobWatch((kind, title, message, priority) => sent.push({ kind, title, message, priority }), 5 * 60000);
  return { w, sent };
}

const T0 = 1_000_000;
const job = (over) => ({ name: 'cat.gcode', startTime: T0, total: 1000, sent: 10, received: 0, hold: false,
                         holdReason: null, finishTime: 0, ...over });

test('quiet hours wrap past midnight', () => {
  const at = (h) => new Date(2026, 11, 11, h, 30);
  assert.ok(n.inQuietHours(at(23), '22-7'));
  assert.ok(n.inQuietHours(at(3), '22-7'));
  assert.ok(!n.inQuietHours(at(7), '22-7'));
  assert.ok(!n.inQuietHours(at(12), '22-7'));
  assert.ok(n.inQuietHours(at(13), '13-15'));
  assert.ok(!n.inQuietHours(at(13), ''));
  assert.ok(!n.inQuietHours(at(13), 'nonsense'));
});

test('info pushes go silent in quiet hours, alarms do not', () => {
  const night = new Date(2026, 11, 11, 23, 0);
  assert.strictEqual(n.ntfyHeaders({ kind: 'info', title: 't', priority: 'high' }, night, '22-7', '').Priority, 'low');
  assert.strictEqual(n.ntfyHeaders({ kind: 'alarm', title: 't', priority: 'urgent' }, night, '22-7', '').Priority, 'urgent');
  assert.strictEqual(n.ntfyHeaders({ kind: 'info', title: 't', priority: 'high' }, night, '', '').Priority, 'high');
});

test('a tap opens the click page only when one is set', () => {
  const d = new Date();
  assert.strictEqual(n.ntfyHeaders({ kind: 'info', title: 't', priority: 'default' }, d, '', 'http://p:8000').Click, 'http://p:8000');
  assert.ok(!('Click' in n.ntfyHeaders({ kind: 'info', title: 't', priority: 'default' }, d, '', '')));
});

test('finished push once, with the duration', () => {
  const { w, sent } = watch();
  w.status(job({ received: 500 }), T0 + 1000);
  w.status(job({ received: 1000, finishTime: T0 + 3723000 }), T0 + 3723000);
  w.status(job({ received: 1000, finishTime: T0 + 3723000 }), T0 + 3724000);
  assert.strictEqual(sent.length, 1);
  assert.strictEqual(sent[0].title, 'Polargraph finished');
  assert.match(sent[0].message, /1000 lines in 1 h 02 m/);
});

test('no finished push for a job that was already done when the notifier started', () => {
  const { w, sent } = watch();
  w.status(job({ received: 1000, finishTime: T0 + 5000 }), T0 + 6000);
  assert.strictEqual(sent.length, 0);
});

test('M0 and M6 pauses ask for you; a pause you press yourself does not', () => {
  const { w, sent } = watch();
  w.status(job({ received: 2, hold: true, holdReason: { data: 'M0' } }), T0);
  w.status(job({ received: 2, hold: true, holdReason: { data: 'M0' } }), T0 + 1000);   // same pause: once
  assert.strictEqual(sent.length, 1);
  assert.match(sent[0].message, /waiting for you \(M0 at line 3\)/);
  w.status(job({ received: 50 }), T0 + 2000);
  w.status(job({ received: 60, hold: true, holdReason: null }), T0 + 3000);           // pressed Pause in CNCjs
  assert.strictEqual(sent.length, 1);
  w.status(job({ received: 70 }), T0 + 4000);
  w.status(job({ received: 80, hold: true, holdReason: { data: 'M6' } }), T0 + 5000);
  assert.strictEqual(sent.length, 2);
  assert.match(sent[1].message, /pen change/);
});

test('stall alarm after the set time without progress, once', () => {
  const { w, sent } = watch();
  w.status(job({ received: 100 }), T0);
  w.tick(T0 + 4 * 60000);
  assert.strictEqual(sent.length, 0);
  w.tick(T0 + 5 * 60000);
  w.tick(T0 + 6 * 60000);
  assert.strictEqual(sent.length, 1);
  assert.strictEqual(sent[0].kind, 'alarm');
  assert.match(sent[0].message, /line 101 of 1000/);
});

test('no stall while paused, after the end, or with progress', () => {
  const { w, sent } = watch();
  w.status(job({ received: 100, hold: true, holdReason: null }), T0);
  w.tick(T0 + 60 * 60000);
  w.status(job({ received: 100 }), T0 + 60 * 60000);     // resumed: the clock starts again
  w.tick(T0 + 63 * 60000);
  w.status(job({ received: 200 }), T0 + 64 * 60000);
  w.tick(T0 + 68 * 60000);
  w.status(job({ received: 1000, finishTime: T0 + 69 * 60000 }), T0 + 69 * 60000);
  w.tick(T0 + 99 * 60000);
  assert.deepStrictEqual(sent.map((s) => s.title), ['Polargraph finished']);
});

test('power flags', () => {
  assert.deepStrictEqual(n.powerFlags('throttled=0x50005'), { uvNow: true, uvBoot: true, hex: '0x50005' });
  assert.deepStrictEqual(n.powerFlags('throttled=0x0'), { uvNow: false, uvBoot: false, hex: '0x0' });
  assert.strictEqual(n.powerFlags(''), null);
});

function tmpQueue() {
  return path.join(fs.mkdtempSync(path.join(os.tmpdir(), 'grbl-notify-')), 'pending.json');
}

test('pushes that fail wait in the file and go out later, oldest first', async () => {
  const file = tmpQueue();
  let online = false;
  const got = [];
  const transport = async (p) => { if (!online) throw new Error('offline'); got.push(p); return 200; };
  const p = new n.Pusher(transport, file);
  await p.push({ kind: 'alarm', title: 'one', message: 'a', priority: 'urgent', at: Date.now() - 10 * 60000 });
  await p.push({ kind: 'info', title: 'two', message: 'b', priority: 'default' });
  assert.strictEqual(JSON.parse(fs.readFileSync(file, 'utf8')).length, 2);
  const again = new n.Pusher(transport, file);              // survives a restart of the service
  online = true;
  await again.flush();
  assert.deepStrictEqual(got.map((x) => x.title), ['one', 'two']);
  assert.match(got[0].message, /sent late/);
  assert.doesNotMatch(got[1].message, /sent late/);
  assert.ok(!fs.existsSync(file));
});

test('a push ntfy refuses for good is dropped; too old ones too', async () => {
  const file = tmpQueue();
  const got = [];
  const p = new n.Pusher(async (x) => { got.push(x.title); return x.title === 'bad' ? 400 : 200; }, file,
                         { maxAge: 60000 });
  p.queue.push({ title: 'old', message: '', at: Date.now() - 120000 });
  await p.push({ title: 'bad', message: '' });
  await p.push({ title: 'good', message: '' });
  assert.deepStrictEqual(got, ['bad', 'good']);
  assert.strictEqual(p.queue.length, 0);
});

test('HTTP 429 (too many) is kept for later', async () => {
  const p = new n.Pusher(async () => 429, tmpQueue());
  await p.push({ title: 'x', message: '' });
  assert.strictEqual(p.queue.length, 1);
});
