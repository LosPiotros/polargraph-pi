#!/bin/bash
# pi-check.sh - Polargraph Pi check after reboot. READ-ONLY: changes nothing and
# never opens the Uno's serial port. Asks for the sudo password once at the start
# (press Enter to skip; root-only checks are then shown as SKIP).
# Output goes to the screen and to ~/pi-check.txt.

exec > >(tee ~/pi-check.txt) 2>&1
OK(){ echo "  OK    $*"; }
NO(){ echo "  NO    $*"; }
WARN(){ echo "  WARN  $*"; }
INFO(){ echo "  info  $*"; }
s(){ echo; echo "=== $1"; }
sudo -v 2>/dev/null && SUDO=1 || SUDO=0
S(){ [ $SUDO = 1 ] && sudo -n "$@"; }

s "BOOT"
INFO "now: $(date '+%F %T %Z'), up since $(uptime -s) ($(uptime -p))"
INFO "pi-check.sh 2026-12-11, sudo: $([ $SUDO = 1 ] && echo yes || echo 'SKIPPED (no password)')"

s "POWER (hardware: your own time)"
t=$(vcgencmd get_throttled | cut -d= -f2); v=$((t))
[ $((v & 0x1)) -ne 0 ] && WARN "under-voltage RIGHT NOW ($t)" || OK "no under-voltage right now ($t)"
[ $((v & 0x4)) -ne 0 ] && WARN "CPU throttled right now"
[ $((v & 0x10000)) -ne 0 ] && WARN "under-voltage happened since boot" || OK "no under-voltage since boot"
INFO "under-voltage lines this boot: $(journalctl -k -b --no-pager 2>/dev/null | grep -ci 'undervoltage detected')"
INFO "CPU now $(($(cat /sys/devices/system/cpu/cpu0/cpufreq/scaling_cur_freq)/1000)) MHz, max $(($(cat /sys/devices/system/cpu/cpu0/cpufreq/scaling_max_freq)/1000)) MHz, $(vcgencmd measure_temp)"

s "YOUR CHANGES"
a=$(cat /sys/module/usbcore/parameters/autosuspend)
[ "$a" = "-1" ] && OK "usbcore autosuspend = -1" || NO "usbcore autosuspend = $a (want -1)"
grep -q 'usbcore.autosuspend=-1' /boot/firmware/cmdline.txt && OK "cmdline.txt has usbcore.autosuspend=-1" || NO "cmdline.txt has no usbcore.autosuspend=-1"
r=$(systemctl show cncjs -p Restart --value); d=$(systemctl show cncjs -p DropInPaths --value)
[ "$r" = "always" ] && OK "cncjs Restart=always" || WARN "cncjs Restart=$r (always is stronger: plan item 4)"
INFO "cncjs override files: ${d:-none}"
INFO "cncjs: $(systemctl is-active cncjs), restarts since boot: $(systemctl show cncjs -p NRestarts --value)"
c=$(crontab -l 2>/dev/null | grep cncrc)
[ -n "$c" ] && OK "backup cron: $c" || NO "no .cncrc backup in crontab"
INFO "backups: $(ls ~/gcode/backup 2>/dev/null | tr '\n' ' ')"
e=$(systemctl is-enabled grbl-notify 2>/dev/null); ac=$(systemctl is-active grbl-notify 2>/dev/null)
[ "$e" = "enabled" ] && OK "grbl-notify enabled" || NO "grbl-notify not enabled ($e)"
[ "$ac" = "active" ] && OK "grbl-notify running, restarts: $(systemctl show grbl-notify -p NRestarts --value)" || NO "grbl-notify not running ($ac)"
journalctl -u grbl-notify -b --no-pager -n 8 -o cat 2>/dev/null | sed 's/^/        /'

s "UNO AND CNCJS"
lsusb | grep -qi '2341:0043' && OK "Uno on USB" || NO "Uno not seen on USB"
INFO "USB disconnects this boot: $(journalctl -k -b --no-pager 2>/dev/null | grep -ci 'usb .*disconnect')"
p=$(pgrep -f 'bin/cncjs' | head -1)
[ -n "$p" ] && find "/proc/$p/fd" -lname "*ttyACM*" 2>/dev/null | grep -q . && OK "CNCjs has the Uno port open" || INFO "CNCjs has no serial port open (connect in the CNCjs page)"
INFO "CNCjs warnings/errors this boot:"
journalctl -u cncjs -b --no-pager -o cat 2>/dev/null | grep -iE 'error|warn' | grep -v padLevels | tail -5 | sed 's/^/        /'

s "PLAN ITEMS (NO = not done yet, that's expected for items you didn't pick)"
[ "$(journalctl --list-boots --no-pager -q 2>/dev/null | grep -cE '^ *-?[0-9]+ ')" -gt 1 ] && OK "1 journal keeps old boots" || NO "1 journal keeps only this boot"
[ -f /etc/sudoers.d/cncjs-buttons ] && OK "2 CNCjs buttons sudoers file present" || NO "2 CNCjs buttons: no sudoers file"
sudo -n -l 2>/dev/null | grep -q 'systemctl restart cncjs' && OK "2 pi may run the 3 button commands without a password" || NO "2 button commands still need a password"
grep -q '^arm_freq=' /boot/firmware/config.txt && OK "3 CPU cap: $(grep '^arm_freq=' /boot/firmware/config.txt)" || NO "3 no CPU cap"
[ "$r" = "always" ] && OK "4 cncjs restart policy fine" || NO "4 cncjs Restart=$r"
crontab -l 2>/dev/null | grep -q 'cncrc-' && OK "5 daily rotating backup line present" || NO "5 no daily backup line"
crontab -l 2>/dev/null | grep -q 'cncrc.json' && INFO "5 old hourly line still there (optional to remove)"
ps=$(PATH=$PATH:/usr/sbin:/sbin iwconfig wlan0 2>/dev/null | grep -o 'Power Management:[a-z]*' | cut -d: -f2)
[ "$ps" = "off" ] && OK "6 Wi-Fi power save off" || NO "6 Wi-Fi power save $ps"
INFO "6 Wi-Fi signal: $(grep wlan0 /proc/net/wireless | awk '{print $4}' | tr -d .) dBm (better than -67 is good)"
for u in samba-ad-dc winbind; do [ "$(systemctl is-enabled $u 2>/dev/null)" = "enabled" ] && NO "7 $u still enabled" || OK "7 $u off"; done
INFO "7 shares: $(testparm -s 2>/dev/null | grep '^\[' | tr '\n' ' ')"
dpkg -l unattended-upgrades 2>/dev/null | grep -q '^ii' && WARN "8 unattended-upgrades IS installed" || OK "8 no automatic installs (unattended-upgrades not installed)"
[ "$(systemctl is-enabled apt-daily.timer 2>/dev/null)" = "enabled" ] && NO "8 apt-daily timers still on" || OK "8 apt-daily timers off"
INFO "8 updates waiting: $(apt list --upgradable 2>/dev/null | grep -c upgradable)"
[ -f /etc/cloud/cloud-init.disabled ] && OK "9 cloud-init off" || NO "9 cloud-init on"
grep -q 'console=serial0' /boot/firmware/cmdline.txt && NO "9 serial console still in cmdline.txt" || OK "9 serial console off"
[ "$(stat -c %a /lib/netplan/00-network-manager-all.yaml 2>/dev/null)" = "600" ] && OK "9 netplan permissions" || NO "9 netplan file still readable by others"
grep -q '"users"' ~/.cncrc 2>/dev/null && OK "10 CNCjs has a user account" || NO "10 CNCjs has no login"
dpkg -l rpi-connect-lite 2>/dev/null | grep -q '^ii' && NO "11 rpi-connect-lite installed" || OK "11 rpi-connect-lite removed"

s "NEW TOOLS (13, 14, 19, 20)"
k=$(grep -c '^ssh-' ~/.ssh/authorized_keys 2>/dev/null); k=${k:-0}
[ "$k" -gt 0 ] && OK "13 SSH key login: $k key(s) in authorized_keys" || NO "13 no SSH key in authorized_keys"
c=$(crontab -l 2>/dev/null | grep pi-files-backup.sh)
[ -n "$c" ] && OK "14 file backup cron: $c" || NO "14 no pi-files-backup.sh line in crontab"
b=$(ls -t ~/gcode/backup/pi-files-*.tgz 2>/dev/null | head -1)
if [ -z "$b" ]; then NO "14 no pi-files-*.tgz yet"
elif [ "$(stat -c %Y "$b")" -ge "$(date -d "$(uptime -s)" +%s)" ]; then OK "14 $(basename "$b") made since this boot ($(du -h "$b" | cut -f1))"
else WARN "14 newest $(basename "$b") is from $(date -r "$b" '+%F %H:%M'), before this boot"; fi
h=$(systemctl is-active pi-helper 2>/dev/null)
[ "$h" = "active" ] && OK "19/20 pi-helper running, restarts: $(systemctl show pi-helper -p NRestarts --value)" || NO "19/20 pi-helper not running ($h)"
g=$(ls -t ~/gcode/backup/grbl-settings/grbl-*.txt 2>/dev/null | head -1)
[ -n "$g" ] && OK "19 latest \$\$ backup: $(basename "$g")" || NO "19 no \$\$ backup yet (connect CNCjs to the Uno)"
INFO "19 last settings change: $(tail -1 ~/gcode/backup/grbl-settings/changes.log 2>/dev/null || echo none)"
n=0; [ -f ~/gcode/backup/plots.csv ] && n=$(($(wc -l < ~/gcode/backup/plots.csv) - 1))
INFO "20 plots logged: $n$([ $n -gt 0 ] && echo ", last: $(tail -1 ~/gcode/backup/plots.csv)")"

s "CLOCK AND SD CARD"
# no battery clock on the Pi 3B+: without internet at boot the time (and every log and backup date) is wrong
n=$(timedatectl show -p NTPSynchronized --value 2>/dev/null)
[ "$n" = "yes" ] && OK "clock synced over the internet ($(date '+%F %T'))" || WARN "clock NOT synced ($(date '+%F %T')): plot history and backup times may be wrong"
# a wearing-out SD card shows read/write errors first, then turns read-only
e=$(journalctl -k -b --no-pager 2>/dev/null | grep -ciE 'mmc[0-9]+:.*(error|timeout)|I/O error.*mmcblk|mmcblk.*I/O error|EXT4-fs error')
[ "${e:-0}" -eq 0 ] && OK "no SD card errors this boot" || WARN "$e SD card error line(s) this boot (card wearing out? journalctl -k -b | grep -iE 'mmc|I/O|EXT4')"
o=$(findmnt -no OPTIONS / 2>/dev/null)
case ",$o," in *,ro,*) NO "root file system is READ-ONLY: SD card trouble, back up ~/gcode now";; *) OK "root file system writable";; esac

s "OTHER"
f=$(systemctl --failed --no-legend --plain | awk '{print $1}' | tr '\n' ' ')
[ -z "$f" ] && OK "no failed services" || WARN "failed services: $f"
INFO "disk: $(df -h / | awk 'NR==2{print $5" used, "$4" free"}'), RAM free: $(free -m | awk '/Mem/{print $7}') MB"
INFO "boot: $(systemd-analyze 2>/dev/null | head -1)"

echo; echo "Saved to ~/pi-check.txt"
