"""Tests for pi-helper.py (run on the PC: python -m pytest -q tests).
Standard library + pytest only; nothing here touches CNCjs or the Pi."""
import csv
import datetime as dt
import importlib.util
import json
import os
import threading
import time
import urllib.error
import urllib.request

import pytest

HERE = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'pi')


@pytest.fixture
def helper(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location('pi_helper', os.path.join(HERE, 'pi-helper.py'))
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    monkeypatch.setattr(mod, 'BACKUP', str(tmp_path))
    monkeypatch.setattr(mod, 'PLOTS', str(tmp_path / 'plots.csv'))
    monkeypatch.setattr(mod, 'SETTINGS_DIR', str(tmp_path / 'grbl-settings'))
    monkeypatch.setattr(mod, 'GCODE_DIR', str(tmp_path / 'gcode'))
    monkeypatch.setattr(mod, 'LIMITS', str(tmp_path / 'machine-limits.json'))
    monkeypatch.setattr(mod, 'log', lambda *_: None)
    os.makedirs(mod.GCODE_DIR)
    return mod


def status(state, received, total=1000, finish=0, start=None):
    return {'port': '/dev/ttyACM0', 'workflow': {'state': state},
            'sender': {'name': 'cat.gcode', 'total': total, 'received': received,
                       'startTime': start, 'finishTime': finish}}


def rows(mod):
    if not os.path.exists(mod.PLOTS):
        return []
    with open(mod.PLOTS, encoding='utf-8') as f:
        return list(csv.DictReader(f))


def test_one_missed_poll_does_not_split_the_plot(helper):
    start = int(time.time() * 1000)
    t = helper.PlotTracker()
    now = dt.datetime.now()
    t.update(status('running', 100, start=start), now)
    t.missed(now)                                    # one 5 s timeout of the CNCjs API
    t.update(status('running', 400, start=start), now)
    t.update(status('running', 1000, finish=start + 60000, start=start), now)
    t.update(status('idle', 0, start=start), now)    # CNCjs rewinds after the end
    r = rows(helper)
    assert len(r) == 1
    assert r[0]['result'] == 'finished' and r[0]['note'] == ''


def test_long_outage_ends_the_record(helper):
    start = int(time.time() * 1000)
    t = helper.PlotTracker()
    now = dt.datetime.now()
    t.update(status('running', 100, start=start), now)
    for _ in range(helper.MISS_LIMIT):
        t.missed(now)
    r = rows(helper)
    assert len(r) == 1
    assert r[0]['result'] == 'stopped' and 'not reachable' in r[0]['note']


def test_port_closed_mid_plot_is_logged_at_once(helper):
    start = int(time.time() * 1000)
    t = helper.PlotTracker()
    now = dt.datetime.now()
    t.update(status('running', 100, start=start), now)
    t.update(None, now)                              # CNCjs answered: no port open
    r = rows(helper)
    assert len(r) == 1
    assert r[0]['result'] == 'stopped' and 'port' in r[0]['note']


def test_missed_poll_without_a_plot_does_nothing(helper):
    t = helper.PlotTracker()
    for _ in range(helper.MISS_LIMIT + 5):
        t.missed(dt.datetime.now())
    assert rows(helper) == []


# ---------------------------------------------------------------- settings backup
LISTING = {'$0': '10', '$28': '600', '$29': '150', '$132': '0'}


def test_half_a_listing_is_not_saved(helper):
    settle = helper.SettingsSettle()
    half = {'$0': '10', '$28': '600'}                   # CNCjs is still filling its table
    assert not settle.complete(half)
    assert not settle.complete(half)                    # same twice, but no last line yet
    assert not settle.complete(LISTING)                 # the full list, first time
    assert settle.complete(LISTING)                     # the same full list on the next poll


def test_settings_backup_keeps_only_real_changes(helper):
    t = dt.datetime(2026, 12, 11, 10, 0, 5)
    assert helper.save_settings(LISTING, t) == ['first backup']
    assert helper.save_settings({**LISTING, '$28': '600.000'}, t) == []        # same number
    assert helper.save_settings({**LISTING, '$29': '160'}, t.replace(second=40)) == ['$29 150 -> 160']
    files = sorted(f for f in os.listdir(helper.SETTINGS_DIR) if f.startswith('grbl-'))
    assert files == ['grbl-2026-12-11_100005.txt', 'grbl-2026-12-11_100040.txt']  # same minute: both kept
    log = open(os.path.join(helper.SETTINGS_DIR, 'changes.log'), encoding='utf-8').read()
    assert '$29 150 -> 160' in log
    assert helper.latest_settings()['$29'] == '160'


# ---------------------------------------------------------------- G-code check
# made-up machine for the tests (the real values come from the engine at install time)
LIMITS = {'area_x_margin': 50, 'area_y_min': 100, 'area_y_max': 400, 'm28': 600, 'm29': 150}
GOOD = 'G21\nG90\nG1 F1200\nG0 X0.00 Y0.00\nM0\nG1 X10.00 Y0.00\nG1 X10.00 Y10.00 F900\n; a comment\nG0 X0.00 Y0.00\nM2\n'


def write(helper, name, text):
    path = os.path.join(helper.GCODE_DIR, name)
    with open(path, 'w', encoding='utf-8') as f:
        f.write(text)
    return path


def limits(helper, **over):
    with open(helper.LIMITS, 'w', encoding='utf-8') as f:
        json.dump({**LIMITS, **over}, f)
    return helper.machine_limits()


def test_engine_style_file_passes(helper):
    info = helper.analyse(write(helper, 'a.gcode', GOOD), limits(helper))
    assert info['errors'] == [] and info['warnings'] == []
    assert info['moves'] == 4 and info['path_mm'] == 34     # 10 + 10 + 14 back home


@pytest.mark.parametrize('bad', ['G2 X1 Y1 I1 J0', 'G3 X1.00 Y1.00 R5', 'G1 Z1.00', 'M3 S90', 'M5',
                                 'G0 X1.00', 'G20', 'G91', 'S1000', 'G1 X1 Y1 E5', 'G1 X1 X2 Y1', 'hello'])
def test_what_the_firmware_refuses_is_an_error(helper, bad):
    info = helper.analyse(write(helper, 'b.gcode', GOOD.replace('M0\n', 'M0\n' + bad + '\n')), limits(helper))
    assert len(info['errors']) == 1 and 'line 6' in info['errors'][0]


def test_points_outside_the_area(helper):
    lim = limits(helper)          # machine X 50..550 = G-code X -250..250; Y 100..400 = G-code Y -50..250
    info = helper.analyse(write(helper, 'c.gcode', GOOD.replace('X10.00 Y10.00', 'X260.00 Y10.00')), lim)
    assert any('outside the drawing area' in e and 'line 7' in e for e in info['errors'])
    info = helper.analyse(write(helper, 'd.gcode', GOOD.replace('X10.00 Y10.00', 'X10.00 Y-60.00')), lim)
    assert any('outside' in e for e in info['errors'])


def test_the_live_settings_move_the_area(helper):
    helper.save_settings({**LISTING, '$28': '700'}, dt.datetime(2026, 12, 11))
    assert limits(helper)['m28'] == 700.0                     # the saved $$ wins over the file


def test_warnings(helper):
    info = helper.analyse(write(helper, 'e.gcode', GOOD.replace('M2\n', 'G0 X5.00 Y5.00\n')), limits(helper))
    assert any('extra G0' in w for w in info['warnings'])
    assert any('M2' in w for w in info['warnings'])
    info = helper.analyse(write(helper, 'f.gcode', GOOD), None)
    assert any('not checked' in w for w in info['warnings'])


def test_the_picture_is_thinned(helper):
    lines = ''.join(f'G1 X{i % 100}.00 Y{i // 100}.00\n' for i in range(20000))
    info = helper.analyse(write(helper, 'g.gcode', 'G0 X0.00 Y0.00\n' + lines + 'M2\n'), None)
    assert len(info['points']) <= helper.THUMB_POINTS + 1
    assert info['points'][-1] == [99.0, 199.0]               # ends where the path ends
    assert info['box'] == [0.0, 0.0, 99.0, 199.0]


def test_only_bare_gcode_names_are_served(helper):
    write(helper, 'ok.gcode', GOOD)
    write(helper, 'notes.txt', 'x')
    assert helper.gcode_path('ok.gcode')
    for name in ('../ok.gcode', 'notes.txt', '', 'missing.gcode', os.path.join('sub', 'ok.gcode')):
        assert helper.gcode_path(name) is None


# ---------------------------------------------------------------- estimate and statistics
def plot(helper, file, duration, result='finished', start='2026-12-01 10:00', total=1000, note=''):
    helper.write_row({'start': start, 'end': start, 'file': file, 'lines_done': total, 'lines_total': total,
                      'percent': 100, 'duration': duration, 'result': result, 'pauses': 0, 'note': note})


def test_estimate_from_the_plot_history(helper):
    write(helper, 'old.gcode', GOOD)                                    # 34 mm of path
    plot(helper, 'old.gcode', '0:01:08')                                # 34 mm in 68 s: 0.5 mm/s
    plot(helper, 'stopped.gcode', '0:00:10', result='stopped')          # not used
    info = helper.analyse(write(helper, 'new.gcode', GOOD.replace('X10.00', 'X20.00')), None)  # 20 + 10 + 22 = 52 mm
    assert helper.estimate_s(info, helper.plot_rates()) == 104


def test_estimate_by_lines_when_the_old_file_is_gone(helper):
    plot(helper, 'gone.gcode', '0:01:40', total=500)                    # 5 lines a second
    info = helper.analyse(write(helper, 'new.gcode', GOOD), None)       # 10 lines
    assert helper.estimate_s(info, helper.plot_rates()) == 2
    assert helper.estimate_s(info, (None, None)) is None


def test_month_statistics(helper):
    plot(helper, 'a.gcode', '2:00:00', start='2026-12-02 10:00')
    plot(helper, 'b.gcode', '0:30:00', result='stopped', start='2026-12-03 10:00', note='serial port closed')
    plot(helper, 'c.gcode', '0:30:00', result='stopped', start='2026-12-04 10:00',
         note='helper joined while running; serial port closed')
    plot(helper, 'd.gcode', '1:00:00', start='2026-11-30 10:00')        # last month
    st = helper.plot_stats(dt.date(2026, 12, 11))
    assert st == {'month': '2026-12', 'plots': 3, 'finished': 1, 'stopped': 2, 'hours': 3.0,
                  'top_stop': 'serial port closed (2)'}


# ---------------------------------------------------------------- the status page over HTTP
def test_status_page_serves_json_and_files(helper):
    write(helper, 'drawing.gcode', GOOD)
    limits(helper)
    srv = helper.ThreadingHTTPServer(('127.0.0.1', 0), helper.StatusHandler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f'http://127.0.0.1:{srv.server_address[1]}'
    try:
        d = json.loads(urllib.request.urlopen(base + '/status.json?token=x', timeout=5).read())
        assert d['files'][0]['file'] == 'drawing.gcode' and d['files'][0]['errors'] == []
        assert 'points' not in d['files'][0] and d['limits'] is True
        f = json.loads(urllib.request.urlopen(base + '/file.json?f=drawing.gcode', timeout=5).read())
        assert f['points'][0] == [0.0, 0.0] and f['box'] == [0.0, 0.0, 10.0, 10.0]
        for bad in ('../drawing.gcode', 'nothing.gcode'):
            with pytest.raises(urllib.error.HTTPError) as e:
                urllib.request.urlopen(base + '/file.json?f=' + urllib.request.quote(bad), timeout=5)
            assert e.value.code == 404
        assert b'Polargraph status' in urllib.request.urlopen(base + '/', timeout=5).read()
    finally:
        srv.shutdown()


def test_check_command_exit_code(helper, capsys):
    limits(helper)
    assert helper.check_report(write(helper, 'ok.gcode', GOOD)) == 0
    assert helper.check_report(write(helper, 'bad.gcode', GOOD.replace('M0', 'M3 S90'))) == 1
    assert "DON'T PLOT" in capsys.readouterr().out
