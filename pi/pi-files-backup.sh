#!/bin/bash
# pi-files-backup.sh - copy of the Pi's plotter files into ~/gcode/backup, one per weekday
# (7 copies). Runs from cron at every start-up (@reboot), so it saves once per boot.
# Saves ~/grbl-notify (without node_modules), ~/polargraph-tools and the 3 service files.
# The copies stay on the SD card: run pi-backup on the PC to get them off the Pi.
out=/home/pi/gcode/backup/pi-files-$(date +%a).tgz
if tar czf "$out" --exclude=node_modules -C /home/pi grbl-notify polargraph-tools \
     /etc/systemd/system/cncjs.service /etc/systemd/system/grbl-notify.service \
     /etc/systemd/system/pi-helper.service; then
  echo "saved $out ($(du -h "$out" | cut -f1))"
else
  echo "pi-files-backup: tar FAILED (exit $?), $out is incomplete" >&2
  exit 1
fi
