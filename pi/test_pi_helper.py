"""Tests for pi-helper.py's plot log (run on the PC: python -m pytest -q pi\\test_pi_helper.py).
Standard library + pytest only; nothing here touches CNCjs or the Pi."""
import csv
import datetime as dt
import importlib.util
import os
import time

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))


@pytest.fixture
def helper(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location('pi_helper', os.path.join(HERE, 'pi-helper.py'))
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    monkeypatch.setattr(mod, 'BACKUP', str(tmp_path))
    monkeypatch.setattr(mod, 'PLOTS', str(tmp_path / 'plots.csv'))
    monkeypatch.setattr(mod, 'log', lambda *_: None)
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
