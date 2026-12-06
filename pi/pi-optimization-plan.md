# Raspberry Pi optimization plan (from pi-report.txt, 2026-12-06 00:02 CET)

Nothing here has been applied. Pick numbers; each item stands alone.
**[PS]** = run in Windows PowerShell. **[Pi]** = run at the `pi@Polargraph:~ $` prompt (after `ssh pi@polargraph`).
Before any item that says "reboot" or restarts CNCjs, park the pen at home: when CNCjs opens the port again, the Uno resets.

## Finding: power (hardware, for your own time)
- `throttled=0x50005`: the Pi was **under-voltage right as the report ran**, and throttled to 600 MHz. Six "Undervoltage detected!" lines came within 4 minutes of boot while the Pi was almost idle (load 0.25).
- The Uno is powered from the Pi's USB, so it sits on the same sagging 5 V rail. This stays the top suspect for the Uno resets and for `error:24`.
- Check after each fix: `vcgencmd get_throttled` [Pi] should print `0x0` after a whole plot.

## Step 1: reboot the Pi
Park the pen at home first, because the Uno resets when CNCjs reconnects. Reboot the Pi your usual way, then wait about 1 minute (boot takes ~55 s).

## Step 2: run the check (3 lines, [PS])
`pi-check.sh` is already in `%USERPROFILE%\Documents\polargraph\pi\`. It is read-only and never opens the Uno's port. It asks for the Pi password once; press Enter to skip, and root-only checks then show as not done. Paste into PowerShell:
```
scp "%USERPROFILE%\Documents\polargraph\pi\pi-check.sh" pi@polargraph:~/
ssh -t pi@polargraph "bash ~/pi-check.sh"
scp pi@polargraph:~/pi-check.txt "%USERPROFILE%\Documents\polargraph\pi\pi-check.txt"
```
Each line prints `OK` / `NO` / `WARN` / `info`. It covers power, your three changes, grbl-notify, the Uno and CNCjs, and items 1-11 below. `NO` on an item you didn't pick is expected. Tell me when it's done; I'll read `pi-check.txt` from your folder.

The report most likely ran before your changes: it came from the older script, which has no APPLIED_TWEAKS section, and ran at 00:02 CET.
**Note on the CNCjs override:** the main unit already has `Restart=always` + `RestartSec=5`, which restarts CNCjs in every case. An override with `Restart=on-failure` is *weaker*, because it doesn't restart after a clean exit. If the check shows `on-failure`, see item 4.

---

## High value

**1. Keep logs across reboots (persistent journal).**
Why: Raspberry Pi OS keeps the journal in RAM only. The report shows only one boot and an empty "last boot" section, so after a crash or reboot, the under-voltage and USB lines from that moment are gone. This change keeps the log, capped at 50 MB.
[Pi]
```
sudo mkdir -p /etc/systemd/journald.conf.d /var/log/journal
printf '[Journal]\nStorage=persistent\nSystemMaxUse=50M\n' | sudo tee /etc/systemd/journald.conf.d/99-persistent.conf
sudo systemctl restart systemd-journald && sudo journalctl --flush
```
After an Uno reset or Pi reboot: `journalctl -b -1 -k --no-pager | grep -iE 'voltage|usb|ttyACM'`

**2. Make the CNCjs "Shutdown / Reboot / Restart CNCjs" buttons work.**
Why: `sudo` on this Pi asks for a password (the report's `sudo -n` calls were all refused). CNCjs can't type one, so those three buttons most likely do nothing. This lets `pi` run exactly those three commands without a password, and nothing else.
[Pi]
```
echo 'pi ALL=(root) NOPASSWD: /usr/sbin/shutdown -h now, /usr/sbin/reboot, /usr/bin/systemctl restart cncjs' > /tmp/cncjs-buttons
sudo visudo -cf /tmp/cncjs-buttons && sudo install -m 0440 /tmp/cncjs-buttons /etc/sudoers.d/cncjs-buttons
sudo -n -l
```
(The `visudo` check runs first, because a broken sudoers file would lock out sudo.)

**3. Cap the CPU at 1000 MHz (software stopgap until the power fix).**
Why: under-voltage already forces the Pi down to 600 MHz. CNCjs needs about 5% of the CPU. A lower cap draws less current at peak, so dips are rarer. This doesn't fix the supply. Undo it by deleting the line.
[Pi]
```
echo 'arm_freq=1000' | sudo tee -a /boot/firmware/config.txt
```
Takes effect after a reboot.

**4. CNCjs restart policy: go back to `always`** (only if the Step 2 check shows `on-failure`).
[Pi]
```
sudo rm -f /etc/systemd/system/cncjs.service.d/restart.conf
sudo systemctl daemon-reload && systemctl show cncjs -p Restart
```
This doesn't restart CNCjs, so the Uno isn't reset.

**5. `.cncrc` backup: already done by you; one optional tidy-up.**
Your daily line (`0 3 * * * cp ~/.cncrc ~/gcode/backup/cncrc-$(date +\%a)`) keeps 7 rotating copies, one per weekday. That's good. The old hourly line still overwrites `cncrc.json` every hour, which does no harm but is redundant. To remove only that line:
[Pi]
```
crontab -l | grep -v 'cncrc.json' | crontab -
crontab -l
```

## Medium

**6. Turn off Wi-Fi power saving.**
Why: the signal is weak (-73 dBm, quality 37/70) and power save is on. That makes the CNCjs page, SSH and the share laggy. The plot itself doesn't depend on Wi-Fi, because CNCjs streams locally. An Ethernet cable would help even more, since eth0 is free.
[Pi]
```
printf '[connection]\nwifi.powersave = 2\n' | sudo tee /etc/NetworkManager/conf.d/wifi-powersave-off.conf
```
Takes effect at the next reboot. After the reboot, `/usr/sbin/iwconfig wlan0 | grep Power` shows `Power Management:off`.

**7. Slim down Samba.**
Why: an AD domain controller service (`samba-ad-dc`) and `winbind` are enabled, but a single share needs neither. They cost about 5 s of boot time and roughly 40 MB of RAM. The config also has unused `[homes]` and printer shares. Only `[gcode]` stays, unchanged.
[Pi]
```
sudo systemctl disable --now samba-ad-dc winbind
sudo cp /etc/samba/smb.conf /etc/samba/smb.conf.bak-$(date +%F)
sudo tee /etc/samba/smb.conf >/dev/null <<'EOF'
[global]
   server role = standalone server
   map to guest = bad user
   logging = file
   log file = /var/log/samba/log.%m
   max log size = 1000
   load printers = no
   printing = bsd
   printcap name = /dev/null
   disable spoolss = yes

[gcode]
   path = /home/pi/gcode
   read only = no
   valid users = pi
EOF
testparm -s >/dev/null && sudo systemctl restart smbd nmbd
```
Then open `\\polargraph\gcode` in Explorer to check. To undo, copy the `.bak` back.

**8. Keep updates manual, and stop background apt runs during plots.**
Why: auto-*install* is already off (`unattended-upgrades` isn't installed, so nothing reboots mid-plot). Keep it that way. The `apt-daily` timers still wake up to download lists and read the SD card, and one ran 7 s right after boot.
[Pi]
```
sudo systemctl disable --now apt-daily.timer apt-daily-upgrade.timer man-db.timer
```
When the plotter is idle, update by hand. 37 updates are waiting, including kernel 6.18.65 and Tailscale 1.106.3.
[Pi]
```
sudo apt update && sudo apt full-upgrade -y && sudo apt autoremove -y && sudo reboot
```

## Low / tidy-up

**9. Boot cleanup:** turn off cloud-init, which was only needed on first boot. Remove the serial console on GPIO14/15, which the plotter doesn't use. Fix the netplan permissions warning, which was logged 4 times per boot.
[Pi]
```
sudo touch /etc/cloud/cloud-init.disabled
sudo sed -i 's/console=serial0,115200 //' /boot/firmware/cmdline.txt
sudo systemctl disable serial-getty@ttyAMA0
sudo chmod 600 /lib/netplan/00-network-manager-all.yaml
```
Takes effect after a reboot.

**10. CNCjs login.** CNCjs warns at every start that remote access is on with no user account, so anyone on your Wi-Fi can move the plotter. Add one under Settings → User Accounts. **Before you do:** grbl-notify connects with CNCjs's secret, so test a notifier push afterwards, because it may then need the account name.

**11. Remove Raspberry Pi Connect if you don't use it.** `rpi-connect-lite` is installed. It's a second remote-access route next to Tailscale.
[Pi] `rpi-connect status` → if unused: `sudo apt purge -y rpi-connect-lite`

**12. Re-run the newer report** after you apply your picks, so it checks the changes too. Use `ssh -t` and run `sudo -v` first, so the root-only checks (cron for root, open ports, lsof) aren't skipped.
[PS]
```
ssh -t pi@polargraph "sudo -v && bash ~/pi-report-all.sh" > pi-report.txt
```
(Copy the current `pi-report-all.sh` from the project files to `~/` first if the Pi still has the old one.)

## Considered and left out
- Re-prioritising CNCjs (nice/realtime): the CPU is 97% idle, and serial streaming at 115200 baud is tiny.
- New under-voltage alerts or notifier features: you said no new notifiers.
- Removing Bluetooth packages and old kernels: Bluetooth is already off (`disable-bt`), and the disk is only 8% used.
