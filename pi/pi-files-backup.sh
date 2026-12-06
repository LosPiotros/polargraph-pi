#!/bin/bash
# pi-files-backup.sh - daily copy of the Pi's plotter files into ~/gcode/backup (7 weekday copies).
# Saves ~/grbl-notify (without node_modules), ~/polargraph-tools and the 3 service files.
out=/home/pi/gcode/backup/pi-files-$(date +%a).tgz
tar czf "$out" --exclude=node_modules -C /home/pi grbl-notify polargraph-tools \
  /etc/systemd/system/cncjs.service /etc/systemd/system/grbl-notify.service \
  /etc/systemd/system/pi-helper.service 2>/dev/null
echo "saved $out ($(du -h "$out" | cut -f1))"
