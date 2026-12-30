# WSL Watch

When new company certificates arrive on Windows, WSL distros stop trusting internal services until the certificates are copied across. WSL Watch tells you when that is needed and does it for you, and lets the team check each distro's health and logs.

## Download

[`releases/WSL-Watch-Setup-0.2.0.zip`](releases/WSL-Watch-Setup-0.2.0.zip): unzip and run `WSL Watch Setup 0.2.0.exe`. No admin rights needed; uninstall from Settings > Apps.
SHA-256 of the setup exe: `1F92069F364FBEB794B55FCA3CF14A25406C4C54BA2C2A532921B6A94E8BBA2B`

It is not code-signed, so Windows SmartScreen may warn ("More info" > "Run anyway"), and PCs with an application control policy will block the app until it is signed or allow-listed.

## Run from source

    python -m venv .venv
    .venv\Scripts\pip install -r requirements.txt
    .venv\Scripts\pythonw -m wslwatch          # add --hidden to start in the tray only

- The window answers one question: **does anything need a sync?** If so, press **Sync now**.
- The tray icon shows the same answer, and you get one notification when a sync becomes needed.
- **Sync automatically** does the sync for you instead of notifying. **Start with Windows** starts the app in the tray when you log in.
- Running distros are checked every 30 seconds. Sleeping distros are never started; they are checked once they run.
- **Health** shows each distro's CPU, memory and disk, with a line of recent CPU. Readings are taken only while the view is open.
- **Logs** shows a distro's recent journal, kernel log and syslog, with problems tinted. Filter by All / Problems, by source (System or Kernel) and by search. **Export** saves what is on screen, with a header naming the distro, its sync state, the time and the filters, ready to attach to an issue.
- **Distros** shows every distro with **Start** or **Stop**, and **Stop all** (`wsl --shutdown`) at the top, also in the tray menu. Stopping asks first, because open shells and VS Code sessions close. **Delete** (`wsl --unregister`) asks you to type the distro's name. **New distro** installs one from Microsoft's catalogue under the name you choose, or copies a distro you have (export and import, works offline), and adds the company certificates straight away. A started distro stays running until it is stopped. **Open** gives a terminal in the distro (a Windows Terminal tab if installed, otherwise a console window), its files in Explorer (`\\wsl.localhost\<name>`), or VS Code connected to it (offered when `code` is installed). Opening a sleeping distro starts it.

A sync copies the Windows root certificates (LocalMachine and CurrentUser) into `/usr/local/share/ca-certificates/wsl-certsync/` and runs `update-ca-certificates` as root. (The folder keeps the app's old name, CertSync, so distros synced by earlier versions stay in sync.)

Demo mode (simulated distros, touches nothing): `pythonw -m wslwatch --demo 12`

## Installer

    .venv\Scripts\pip install -r requirements-dev.txt
    winget install JRSoftware.InnoSetup                  # once, on the build PC
    .venv\Scripts\python build_exe.py --installer       # writes dist\WSL Watch Setup <version>.exe

The setup installs for the current user (no admin rights) into `%LOCALAPPDATA%\Programs\WSL Watch`, adds a Start menu shortcut, and can add a desktop shortcut and Start with Windows. Installing a newer setup upgrades in place and keeps settings. Silent install: `"WSL Watch Setup 0.2.0.exe" /VERYSILENT /TASKS=autostart`.

Uninstall from **Settings > Apps > WSL Watch**. It closes the app and removes its files, shortcuts and Start with Windows entry, then asks whether to delete the settings (`%APPDATA%\wsl-watch`). Distros copied with New distro (`%LOCALAPPDATA%\wsl-watch\distros`) are never touched; delete those from the Distros view.

Neither the installer nor the app is code-signed. On PCs with an application control policy (common on managed office machines) the installed app is refused until it is signed with a company certificate or allow-listed by IT. Signing belongs in the build pipeline, after `build_exe.py` and before the setup is published.

## Development

    .venv\Scripts\python -m pytest             # wsl.exe and PowerShell are always mocked
    .venv\Scripts\ruff check .

| Module | What it holds |
| --- | --- |
| `backend.py` | Reading the Windows store, checking and syncing distros (every process call goes through `_run`) |
| `engine.py` | Checks, syncs, health readings and logs on worker threads, and `verdict()`, the one-line answer; `DistroManager` for start, stop, delete and create |
| `ui.py` | The window, radar and tray icon |
| `views.py` | The Health and Logs views |
| `manage.py` | The Distros view, the New distro panel and confirmations |
| `raccoon.py`, `icon.py`, `theme.py` | The neon raccoon, the .ico writer, colours and stylesheet |
| `settings.py`, `about_ui.py`, `demo.py` | Settings and Start with Windows, the About panel, the demo fleet |

The full-featured earlier version (health, logs, trust tools) is in git history at commit `a708ff8`.

WSL Watch was called WSL CertSync until version 0.2.0. Settings and the Start with Windows entry carry over on first run.
