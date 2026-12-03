---
name: pi-admin
description: Administer the owner's Raspberry Pi (this machine) - health, services (Gitea, AdGuard Home, Nextcloud and others), updates, backups, secrets. Use for anything about the Pi itself, its services, passwords or tokens, or when the owner taps an action in LiteBro's «Админ Pi».
---
# Pi admin

## Look first
- `lb status | python3 -m json.tool` - temperature, memory, disk, services, sessions, last job.
- `systemctl --failed`, `journalctl -u <unit> -n 80 --no-pager`, `df -h`, `free -m`, `vcgencmd get_throttled` (0x0 = fine).

## Services
The list LiteBro shows is `~/.config/litebro/services` (one per line: `Title<TAB>systemd-unit`).
Add a service there when you install one. Restart: `lb restart <unit>` (only listed units) or `sudo systemctl restart <unit>`.

## Jobs
`lb job update` (apt upgrade + Claude Code update) and `lb job backup` (~/work and ~/.claude to
~/backups, keeps 5) run in the background; log in ~/.cache/litebro/job.log.

## Secrets
- Store: pipe the value from the program that produced it into `lb-secret set NAME` (stdin, never as an
  argument), or ask the owner to run `lb-secret set NAME` in the terminal and type it (no echo).
- Use: `with-secret NAME -- cmd` (env var NAME in upper case, or `--env VAR`) or `with-secret NAME --stdin -- cmd`.
  Example: `with-secret github-pat --env GH_TOKEN -- gh pr list`.
- Never `cat`, `echo` or `grep` a file in ~/.secrets, never print a value.

## Before risky steps
Deleting data, formatting disks, firewall or sshd changes, reboot: say what and why, wait for «да».
Reboot: `lb reboot` (the phone loses the terminal for about a minute).

## iPhone
Use the `iphone` skill. Photos, videos, notes and audio are off limits.
