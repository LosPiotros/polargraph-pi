#!/usr/bin/env python3
"""pi-helper.py - runs on the Pi next to CNCjs. Three jobs, nothing else:

  1. GRBL settings backup: whenever CNCjs has a $$ listing that differs from the last saved one,
     save it as ~/gcode/backup/grbl-settings/grbl-YYYY-MM-DD_HHMM.txt and add the differences to
     ~/gcode/backup/grbl-settings/changes.log. (CNCjs reads $$ when it connects to the Uno and
     whenever $$ is typed in its console.)
  2. Plot history: one row per plot in ~/gcode/backup/plots.csv
     (start, end, file, lines sent of total, duration, result, pauses).
  3. Status page on port 8001 (HTTP_PORT, 0 = off) for a CNCjs Custom Widget, with only what
     CNCjs doesn't show: saved $$ against the expected key values, service states and backup
     times, Pi temperature / power flags / uptime / free space, newest G-code files, last plots,
     last $$ change. Read-only: no buttons, and it never shows the CNCjs secret.

It only reads CNCjs's web API (GET /api/controllers on localhost) with a token made from the
secret in ~/.cncrc. It never opens the serial port (opening it would reset the Uno) and never
sends anything to the plotter. Python standard library only.

  python3 pi-helper.py              run (normally the pi-helper systemd service)
  python3 pi-helper.py --status     print what CNCjs reports now, the saved settings and the last plots
"""
import base64
import csv
import datetime as dt
import hashlib
import hmac
import json
import os
import shutil
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HOME = os.path.expanduser('~')
CNCRC = os.environ.get('CNCRC', os.path.join(HOME, '.cncrc'))
URL = os.environ.get('CNCJS_URL', 'http://localhost:8000')
BACKUP = os.environ.get('BACKUP_DIR', os.path.join(HOME, 'gcode', 'backup'))
SETTINGS_DIR = os.path.join(BACKUP, 'grbl-settings')
PLOTS = os.path.join(BACKUP, 'plots.csv')
POLL_S = float(os.environ.get('POLL_S', '1'))
HTTP_PORT = int(os.environ.get('HTTP_PORT', '8001'))
GCODE_DIR = os.environ.get('GCODE_DIR', os.path.join(HOME, 'gcode'))
# $$ values that must not change (PROJECT_STATE section 2); the status page shows any difference.
# On the PC, tools\check_machine_values.py checks this list against PROJECT_STATE.
EXPECTED = {'$1': 255, '$3': 0, '$28': 645, '$29': 174.4, '$100': 80, '$101': 80,
            '$110': 1200, '$111': 1200, '$120': 100, '$121': 100}
SERVICES = ('cncjs', 'grbl-notify', 'pi-helper')
GCODE_EXT = ('.gcode', '.nc', '.ngc', '.gc', '.tap')
FIELDS = ['start', 'end', 'file', 'lines_done', 'lines_total', 'percent', 'duration',
          'result', 'pauses', 'note']


def log(*a):
    print(*a, flush=True)


# ---------------------------------------------------------------- CNCjs API (same as the TSP tool's cncjs.py)
def _b64(data):
    return base64.urlsafe_b64encode(data).rstrip(b'=').decode('ascii')


def make_token(secret, name='pi-helper', days=30):
    now = int(time.time())
    head = _b64(json.dumps({'alg': 'HS256', 'typ': 'JWT'}, separators=(',', ':')).encode())
    body = _b64(json.dumps({'id': '', 'name': name, 'iat': now, 'exp': now + days * 86400},
                           separators=(',', ':')).encode())
    sig = hmac.new(secret.encode(), f'{head}.{body}'.encode(), hashlib.sha256).digest()
    return f'{head}.{body}.{_b64(sig)}'


def read_secret():
    with open(CNCRC, encoding='utf-8') as f:
        return json.load(f)['secret']


def controllers(secret, timeout=5):
    req = urllib.request.Request(URL.rstrip('/') + '/api/controllers',
                                 headers={'Authorization': 'Bearer ' + make_token(secret)})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = json.loads(r.read().decode('utf-8'))
    return data if isinstance(data, list) else []


def first_port(statuses):
    return next((s for s in statuses if isinstance(s, dict) and s.get('port')), None)


def grbl_settings(status):
    """{'$0': '10', ...} as CNCjs read them (empty when it has no $$ listing)."""
    table = (((status or {}).get('controller') or {}).get('settings') or {}).get('settings') or {}
    out = {}
    for k, v in table.items():
        k = str(k)
        if k.lstrip('$').isdigit():
            out['$' + k.lstrip('$')] = str(v)
    return out


def _num(v):
    try:
        return float(v)
    except ValueError:
        return v


LAST_KEY = '$132'   # last line of a $$ listing in grbl 0.9j (also in the 20261206 build)


class SettingsSettle:
    """CNCjs empties its settings table when a $$ reply starts and fills it line by line, so one poll
    can catch half a listing. Accept a listing only when it has the last line and is the same on two
    polls in a row."""

    def __init__(self):
        self.prev = None

    def complete(self, values):
        same = values == self.prev
        self.prev = values
        return same and LAST_KEY in values


# ---------------------------------------------------------------- 1. settings backup
def latest_settings():
    path = os.path.join(SETTINGS_DIR, 'latest.json')
    try:
        with open(path, encoding='utf-8') as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def save_settings(values, now):
    """Save when different from the last saved list. Returns the list of change texts."""
    old = latest_settings()
    if old is not None and {k: _num(v) for k, v in old.items()} == {k: _num(v) for k, v in values.items()}:
        return []
    os.makedirs(SETTINGS_DIR, exist_ok=True)
    order = sorted(values, key=lambda k: int(k[1:]))
    stamp = now.strftime('%Y-%m-%d_%H%M')
    with open(os.path.join(SETTINGS_DIR, f'grbl-{stamp}.txt'), 'w', encoding='utf-8') as f:
        f.write(''.join(f'{k}={values[k]}\n' for k in order))
    if old is None:
        changes = ['first backup']
    else:
        changes = [f'{k} {old.get(k, "(none)")} -> {values.get(k, "(none)")}'
                   for k in sorted(set(old) | set(values), key=lambda k: int(k[1:]))
                   if _num(old.get(k, '')) != _num(values.get(k, ''))]
    with open(os.path.join(SETTINGS_DIR, 'changes.log'), 'a', encoding='utf-8') as f:
        for c in changes:
            f.write(f'{now:%Y-%m-%d %H:%M}  {c}\n')
    tmp = os.path.join(SETTINGS_DIR, 'latest.json.part')
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(values, f, indent=1)
    os.replace(tmp, os.path.join(SETTINGS_DIR, 'latest.json'))
    return changes


# ---------------------------------------------------------------- 2. plot history
def job_view(status):
    """(key, info) of the loaded/running job, or (None, None)."""
    if not status:
        return None, None
    snd = status.get('sender') or {}
    wf = str((status.get('workflow') or {}).get('state', ''))
    start = int(snd.get('startTime') or 0)
    if not snd.get('name') or not start:
        return None, None
    info = {'file': str(snd['name']), 'total': int(snd.get('total') or 0),
            'received': int(snd.get('received') or 0), 'start_ms': start,
            'finish_ms': int(snd.get('finishTime') or 0), 'state': wf}
    return (info['file'], start), info


def write_row(row):
    os.makedirs(BACKUP, exist_ok=True)
    new = not os.path.exists(PLOTS)
    with open(PLOTS, 'a', newline='', encoding='utf-8') as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        if new:
            w.writeheader()
        w.writerow(row)


def fmt_dur(sec):
    sec = int(max(sec, 0))
    return f'{sec // 3600}:{sec // 60 % 60:02d}:{sec % 60:02d}'


END_SLACK = 30      # lines still in GRBL's buffers when CNCjs rewinds; within this of the end = finished
MISS_LIMIT = 30     # failed API polls in a row (30 s or more) before a running plot is logged as cut off


class PlotTracker:
    """Follows CNCjs's sender. CNCjs marks the end (finishTime), waits for the machine to go
    idle and then rewinds the job (lines back to 0), so the last values seen before that are kept."""

    def __init__(self):
        self.key = None
        self.info = None
        self.pauses = 0
        self.last_state = ''
        self.note = ''
        self.finished_seen = False
        self.misses = 0

    def _add_note(self, text):
        self.note = (self.note + '; ' if self.note else '') + text

    def missed(self, now):
        """The CNCjs API did not answer this poll. One miss (a slow Pi, a timeout) says nothing
        about the plot, so only a long outage ends the record."""
        if self.key is None:
            return
        self.misses += 1
        if self.misses >= MISS_LIMIT:
            self._add_note(f'CNCjs not reachable for {MISS_LIMIT} polls')
            self.finish(now)

    def finish(self, now):
        i = self.info
        total = i['total'] or 0
        done = self.finished_seen or (total and i['received'] >= total - END_SLACK)
        result = 'finished' if done else 'stopped'
        start = dt.datetime.fromtimestamp(i['start_ms'] / 1000)
        end = dt.datetime.fromtimestamp(i['finish_ms'] / 1000) if i['finish_ms'] else now
        lines_done = total if done else i['received']
        row = {'start': f'{start:%Y-%m-%d %H:%M}', 'end': f'{end:%Y-%m-%d %H:%M}',
               'file': i['file'], 'lines_done': lines_done, 'lines_total': total,
               'percent': f'{100 * lines_done / total:.0f}' if total else '',
               'duration': fmt_dur((end - start).total_seconds()), 'result': result,
               'pauses': self.pauses, 'note': self.note}
        write_row(row)
        log('plot logged:', row)
        self.__init__()

    def update(self, status, now):
        """status: CNCjs's answer for the open port, or None when CNCjs answered but has no port
        open. (A poll that got no answer at all goes to missed() instead.)"""
        self.misses = 0
        key, info = job_view(status)
        if self.key is not None:
            running = key == self.key and info['state'] in ('running', 'paused')
            if not running:
                if status is None:
                    self._add_note('serial port closed')
                self.finish(now)              # ended, stopped, rewound, replaced or port closed
            else:
                if info['state'] == 'paused' and self.last_state != 'paused':
                    self.pauses += 1
                self.last_state = info['state']
                if info['finish_ms']:
                    self.finished_seen = True
                if info['received'] >= self.info['received'] or info['finish_ms']:
                    self.info = info          # keep the furthest progress seen
                return
        if key is not None and info['state'] in ('running', 'paused') and not info['finish_ms']:
            self.key, self.info, self.last_state = key, info, info['state']
            if (time.time() * 1000 - info['start_ms']) > 3 * POLL_S * 1000:
                self.note = 'helper joined while running'
            log('plot started:', info['file'])


# ---------------------------------------------------------------- 3. status page
_THROTTLE = {'t': 0.0, 'v': None}


def _read(path):
    try:
        with open(path, encoding='utf-8') as f:
            return f.read()
    except OSError:
        return None


def throttled():
    """vcgencmd get_throttled as an int (cached 10 s), None when it cannot be read."""
    if time.time() - _THROTTLE['t'] > 10:
        try:
            out = subprocess.run(['vcgencmd', 'get_throttled'], capture_output=True, text=True,
                                 timeout=3).stdout
            _THROTTLE['v'] = int(out.strip().split('=')[1], 16)
        except Exception:
            _THROTTLE['v'] = None
        _THROTTLE['t'] = time.time()
    return _THROTTLE['v']


def pi_health():
    temp = _read('/sys/class/thermal/thermal_zone0/temp')
    up = _read('/proc/uptime')
    t = throttled()
    out = {'temp_c': round(int(temp) / 1000, 1) if temp and temp.strip().isdigit() else None,
           'uptime_s': int(float(up.split()[0])) if up else None,
           'throttled': None if t is None else f'0x{t:x}',
           'uv_now': None if t is None else bool(t & 0x1),
           'thr_now': None if t is None else bool(t & 0x4),
           'uv_boot': None if t is None else bool(t & 0x10000),
           'thr_boot': None if t is None else bool(t & 0x40000)}
    try:
        du = shutil.disk_usage(GCODE_DIR if os.path.isdir(GCODE_DIR) else HOME)
        out['disk_free_gb'] = round(du.free / 1e9, 1)
        out['disk_used_pct'] = round(100 * du.used / du.total)
    except OSError:
        out['disk_free_gb'] = out['disk_used_pct'] = None
    return out


def last_plots(n=3):
    try:
        with open(PLOTS, encoding='utf-8') as f:
            rows = list(csv.DictReader(f))[-n:]
    except OSError:
        return []
    return [{k: r.get(k) or '' for k in ('start', 'duration', 'result', 'percent', 'pauses', 'file')}
            for r in reversed(rows)]


def last_change():
    text = _read(os.path.join(SETTINGS_DIR, 'changes.log'))
    lines = [s for s in (text or '').splitlines() if s.strip()]
    return lines[-1] if lines else None


def _stamp(t):
    return dt.datetime.fromtimestamp(t).strftime('%Y-%m-%d %H:%M') if t else None


def _newest(folder, prefix, suffix):
    try:
        times = [e.stat().st_mtime for e in os.scandir(folder)
                 if e.is_file() and e.name.startswith(prefix) and e.name.endswith(suffix)]
    except OSError:
        return None
    return _stamp(max(times)) if times else None


def settings_check():
    """Saved $$ (latest.json) against EXPECTED: {'saved': date, 'bad': ['$29 is 160 (should be 174.4)']}."""
    saved = latest_settings()
    if saved is None:
        return {'saved': None, 'bad': None}
    bad = []
    for k, want in EXPECTED.items():
        have = _num(str(saved.get(k, '')))
        if not isinstance(have, float) or abs(have - want) > 1e-6:
            bad.append(f'{k} is {saved.get(k, "missing")} (should be {want:g})')
    return {'saved': _stamp(os.path.getmtime(os.path.join(SETTINGS_DIR, 'latest.json'))), 'bad': bad}


_LINES = {}     # path -> (mtime, size, line count): count each file once, not every 5 s


def line_count(path, mtime, size):
    hit = _LINES.get(path)
    if hit and hit[:2] == (mtime, size):
        return hit[2]
    n = 0
    with open(path, 'rb') as f:
        for block in iter(lambda: f.read(1 << 16), b''):
            n += block.count(b'\n')
    _LINES[path] = (mtime, size, n)
    return n


def newest_gcode(n=3):
    try:
        files = [e for e in os.scandir(GCODE_DIR)
                 if e.is_file() and e.name.lower().endswith(GCODE_EXT)]
    except OSError:
        return []
    out = []
    for e in sorted(files, key=lambda e: e.stat().st_mtime, reverse=True)[:n]:
        st = e.stat()
        try:
            lines = line_count(e.path, st.st_mtime, st.st_size)
        except OSError:
            lines = None
        out.append({'file': e.name, 'kb': round(st.st_size / 1024), 'lines': lines,
                    'date': _stamp(st.st_mtime)})
    return out


_SVC = {'t': 0.0, 'v': {}}


def services():
    """systemctl is-active for SERVICES (cached 10 s); {} when systemctl is missing."""
    if time.time() - _SVC['t'] > 10:
        try:
            out = subprocess.run(['systemctl', 'is-active', *SERVICES], capture_output=True,
                                 text=True, timeout=5).stdout.split()
            _SVC['v'] = dict(zip(SERVICES, out))
        except Exception:
            _SVC['v'] = {}
        _SVC['t'] = time.time()
    return _SVC['v']


def page_data():
    """Only what CNCjs's own widgets don't show (its G-code widget has lines and times)."""
    return {'time': dt.datetime.now().strftime('%H:%M:%S'), 'settings': settings_check(),
            'services': services(),
            'backups': {'pi_files': _newest(BACKUP, 'pi-files-', '.tgz'),
                        'grbl': _newest(SETTINGS_DIR, 'grbl-', '.txt')},
            'pi': pi_health(), 'files': newest_gcode(),
            'plots': last_plots(), 'change': last_change()}


PAGE = """<!DOCTYPE html>
<html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Polargraph status</title>
<style>
html,body{background:#2b2b2b}
body{margin:0;padding:8px 10px;font:13px/1.45 "Helvetica Neue",Helvetica,Arial,sans-serif;color:#ddd}
h2{font-size:11px;font-weight:bold;text-transform:uppercase;letter-spacing:.04em;color:#999;
   margin:10px 0 4px;padding-bottom:2px;border-bottom:1px solid #444}
h2:first-child{margin-top:0}
.row{display:flex;justify-content:space-between;gap:8px}
.k{color:#aaa}.v{text-align:right;font-variant-numeric:tabular-nums}
.ok{color:#6cc070}.warn{color:#f0ad4e}.bad{color:#ff6b66;font-weight:bold}
table{width:100%;border-collapse:collapse;font-size:12px}
td{padding:2px 4px 2px 0;vertical-align:top;font-variant-numeric:tabular-nums}
td.f{word-break:break-all}
.small{font-size:11px;color:#777;margin-top:8px}
</style></head><body>
<h2>Status</h2><div id="status">...</div>
<h2>Newest G-code in ~/gcode</h2><div id="files">...</div>
<h2>Last plots</h2><div id="plots">...</div>
<div class="small" id="foot"></div>
<script>
function el(tag, cls, text){var e=document.createElement(tag);if(cls)e.className=cls;if(text!=null)e.textContent=text;return e}
function row(k, v, cls){var r=el('div','row');r.appendChild(el('span','k',k));r.appendChild(el('span','v '+(cls||''),v));return r}
function up(s){if(s==null)return '?';var d=Math.floor(s/86400),h=Math.floor(s/3600)%24,m=Math.floor(s/60)%60;
  return d?d+'d '+h+'h':(h?h+'h '+m+'m':m+'m')}
function md(t){return t?t.slice(5):'none'}
function fill(id, nodes){var b=document.getElementById(id);b.textContent='';nodes.forEach(function(n){b.appendChild(n)})}
function show(d){
  // Status: one line per check when fine; a red/orange line for each thing that is not
  var s=d.settings,sv=d.services,names=Object.keys(sv),p=d.pi,n=[];
  if(s.bad==null)n.push(el('div','warn','No $$ saved yet (type $$ in the CNCjs console)'));
  else if(!s.bad.length)n.push(row('$$','key settings OK','ok'));
  else s.bad.forEach(function(b){n.push(el('div','bad',b))});
  if(!names.length)n.push(el('div','warn','Service states unknown'));
  else{var down=names.filter(function(k){return sv[k]!=='active'});
    if(!down.length)n.push(row('Services','all running','ok'));
    down.forEach(function(k){n.push(el('div','bad',k+': '+sv[k]))})}
  if(p.throttled==null)n.push(el('div','warn','Pi power flags unknown'));
  else{
    if(p.uv_now)n.push(el('div','bad','Under-voltage now'));
    if(p.thr_now)n.push(el('div','bad','CPU throttled now'));
    if(!p.uv_now&&!p.thr_now&&(p.uv_boot||p.thr_boot))
      n.push(el('div','warn',(p.uv_boot?'Under-voltage':'Throttled')+' since boot ('+p.throttled+')'));
  }
  if(p.disk_used_pct>=90)n.push(el('div','bad','~/gcode disk '+p.disk_used_pct+'% full'));
  n.push(row('Pi',(p.temp_c==null?'?':Math.round(p.temp_c))+' \\u00b0C \\u00b7 up '+up(p.uptime_s)+
    ' \\u00b7 '+(p.disk_free_gb==null?'?':p.disk_free_gb)+' GB free',
    p.temp_c>=80?'bad':(p.temp_c>=70?'warn':'')));
  n.push(row('Backups','files '+md(d.backups.pi_files)+' \\u00b7 $$ '+md(d.backups.grbl),
    d.backups.pi_files&&d.backups.grbl?'':'warn'));
  if(d.change)n.push(row('Last $$ change',d.change.slice(5)));
  fill('status',n);
  if(!d.files.length)fill('files',[el('div','k','none')]);
  else{var ft=el('table');d.files.forEach(function(f){var tr=el('tr');
    tr.appendChild(el('td','',(f.date||'').slice(5)));tr.appendChild(el('td','f',f.file));
    tr.appendChild(el('td','v',(f.lines==null?'?':f.lines.toLocaleString('en').replace(/,/g,' '))+' l'));
    tr.appendChild(el('td','v',(f.kb<1?'<1':f.kb)+' KB'));ft.appendChild(tr)});fill('files',[ft])}
  if(!d.plots.length)fill('plots',[el('div','k','none yet')]);
  else{var t=el('table');d.plots.forEach(function(r){var tr=el('tr');
    tr.appendChild(el('td','',r.start.slice(5)));tr.appendChild(el('td','',r.duration));
    tr.appendChild(el('td',r.result==='finished'?'ok':'warn',r.result==='finished'?'done':(r.percent?r.percent+'%':r.result||'?')));
    tr.appendChild(el('td','f',r.file));t.appendChild(tr)});fill('plots',[t])}
  document.getElementById('foot').textContent='Updated '+d.time;
}
function tick(){fetch('status.json',{cache:'no-store'}).then(function(r){return r.json()}).then(show)
  .catch(function(){document.getElementById('foot').textContent='pi-helper not reachable'})}
tick();setInterval(tick,5000);
</script></body></html>
"""


class StatusHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        path = urllib.parse.urlparse(self.path).path    # CNCjs adds ?token=...: ignored
        if path in ('/', '/index.html'):
            body, ctype = PAGE.encode('utf-8'), 'text/html; charset=utf-8'
        elif path == '/status.json':
            try:
                body = json.dumps(page_data()).encode('utf-8')
            except Exception as e:
                log('status page error:', repr(e))
                self.send_error(500)
                return
            ctype = 'application/json'
        else:
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format, *args):    # no journal line for every 5 s refresh
        pass


def start_status_page():
    if HTTP_PORT <= 0:
        return
    try:
        srv = ThreadingHTTPServer(('', HTTP_PORT), StatusHandler)
    except OSError as e:                # never stop the backup and plot log over the page
        log(f'status page: cannot listen on port {HTTP_PORT}: {e}')
        return
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    log(f'status page on port {HTTP_PORT}')


# ---------------------------------------------------------------- main
def status_report():
    reached = True
    try:
        st = first_port(controllers(read_secret()))
    except Exception as e:
        print('CNCjs: not reachable (' + str(e) + ')')
        st, reached = None, False
    if st:
        key, info = job_view(st)
        print('CNCjs port:', st.get('port'), '| workflow:', (st.get('workflow') or {}).get('state'))
        if info:
            print(f'Job: {info["file"]}  {info["received"]}/{info["total"]} lines')
        vals = grbl_settings(st)
        print('Settings CNCjs has:', ' '.join(f'{k}={v}' for k, v in
                                               sorted(vals.items(), key=lambda kv: int(kv[0][1:]))) or '(none)')
    elif reached:
        print('CNCjs has no serial port open.')
    print('\nLast settings changes (' + os.path.join(SETTINGS_DIR, 'changes.log') + '):')
    try:
        with open(os.path.join(SETTINGS_DIR, 'changes.log'), encoding='utf-8') as f:
            print(''.join(f.readlines()[-10:]) or '(none yet)', end='')
    except OSError:
        print('(none yet)')
    print('\nLast plots (' + PLOTS + '):')
    try:
        with open(PLOTS, encoding='utf-8') as f:
            rows = list(csv.DictReader(f))[-10:]
        for r in rows:
            print(f'{r["start"]}  {r["duration"]}  {r["result"]:<11} {r["percent"]:>3}%  '
                  f'pauses {r["pauses"]}  {r["file"]}')
        if not rows:
            print('(none yet)')
    except OSError:
        print('(none yet)')


def run():
    log(f'pi-helper: watching CNCjs at {URL}; backups in {BACKUP}')
    tracker = PlotTracker()
    settle = SettingsSettle()
    secret, down = None, False
    start_status_page()
    while True:
        now = dt.datetime.now()
        try:
            secret = secret or read_secret()
            st = first_port(controllers(secret))
            if down:
                log('CNCjs reachable again')
            down = False
        except Exception as e:
            if not down:
                log('CNCjs not reachable:', e)
            down, st, secret = True, None, None
        try:
            if down:
                tracker.missed(now)           # no answer: don't end a plot over one slow poll
            else:
                if st:
                    vals = grbl_settings(st)
                    if vals and settle.complete(vals):
                        for c in save_settings(vals, now):
                            log('settings:', c)
                tracker.update(st, now)
        except Exception as e:                  # never die on one bad answer
            log('error:', repr(e))
        time.sleep(POLL_S)


if __name__ == '__main__':
    if '--status' in sys.argv:
        status_report()
    else:
        run()
