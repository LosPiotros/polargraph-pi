"""export-machine-limits.py - the polargraph firmware's drawing area, taken from the TSP art tool's
engine, written as a small JSON file for pi-helper.py's G-code check on the Pi.

Runs on the PC (pi-install-helper does it and copies the file to the Pi):
    python tools\\export-machine-limits.py OUT.json

The values are never typed into this repo: they come from the engine (engine/machine.py) each
time. pi-helper uses the live $28/$29 from the Pi's saved $$ when it has them, and these only
for the firmware's area margins (and as a fallback for $28/$29).
Engine folder: the TSP_ENGINE environment variable, else "TSP art tool" two folders up.
"""
import datetime as dt
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ENGINE = os.environ.get('TSP_ENGINE', os.path.normpath(os.path.join(HERE, '..', '..', '..', 'TSP art tool')))


def main(out):
    if not os.path.isfile(os.path.join(ENGINE, 'engine', 'machine.py')):
        sys.exit(f'TSP art tool engine not found at {ENGINE} (set TSP_ENGINE)')
    sys.path.insert(0, ENGINE)
    from engine.machine import MachineConfig     # noqa: E402 (needs the engine folder first)
    m = MachineConfig()
    if m.machine != 'polargraph':
        sys.exit(f'The engine default machine is "{m.machine}"; this check is for the polargraph.')
    try:
        commit = subprocess.run(['git', '-C', ENGINE, 'rev-parse', '--short', 'HEAD'],
                                capture_output=True, text=True, timeout=10).stdout.strip()
    except OSError:
        commit = ''
    data = {'machine': m.machine, 'area_x_margin': m.area_x_margin, 'area_y_min': m.area_y_min,
            'area_y_max': m.area_y_max, 'm28': m.m28, 'm29': m.m29,
            'engine_commit': commit or 'unknown', 'written': dt.datetime.now().strftime('%Y-%m-%d %H:%M')}
    with open(out, 'w', encoding='utf-8') as f:
        json.dump(data, f, indent=1)
    print(f'machine limits from engine {data["engine_commit"]} written to {out}')


if __name__ == '__main__':
    if len(sys.argv) != 2:
        sys.exit('usage: python export-machine-limits.py OUT.json')
    main(sys.argv[1])
