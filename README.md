# WSL CertSync

Tray app that compares Windows root certificates (LocalMachine and CurrentUser) with the set synced into each WSL distro, and syncs them on request or automatically.

    python -m venv .venv
    .venv\Scripts\pip install -r requirements.txt
    .venv\Scripts\python -m certsync          # add --hidden to start in the tray only

Synced certs go to /usr/local/share/ca-certificates/wsl-certsync/<thumbprint>.crt, followed by update-ca-certificates (run as root). Stopped distros are not checked until you click Sync, so the app never wakes them on its own.

Demo mode (simulates N distros, touches nothing): `python -m certsync --demo 14`

Health tab: live per-distro CPU/memory/disk, a TLS trust check (default https://example.com, override with --trust-url or CERTSYNC_TRUST_URL) and a CNTLM chip (--cntlm-port, default 3128) that only appears when the cntlm service exists.

Drill-down tabs for the selected distro:

- **Overview**, **Memory** (process bubbles), **Disk** (VHDX size vs used, on-demand treemap scan).
- **Trust**: which tools actually trust the synced certificates. curl and git use the system store; Python (certifi), Node and Java keep their own lists, so they can still fail after a sync. **Fix** points them at the system store: `REQUESTS_CA_BUNDLE`, `SSL_CERT_FILE`, `PIP_CERT` and `NODE_EXTRA_CA_CERTS` in `/etc/profile.d/wsl-certsync.sh`, and the synced certificates imported into Java's keystore as `wsl-certsync-<thumbprint>`. **Undo fixes** removes both. Fixes apply to new terminals.
- **Certificate chain** (in the Trust tab): enter an address and the app does a TLS handshake from inside the distro with openssl, through its `https_proxy` if set. It shows the chain and says which link fails: root missing from the distro (with a Sync button when Windows already trusts it), root trusted by neither, expired, wrong host name, or a self-signed server. Needs `openssl` in the distro.

Logs tab: reads dmesg/syslog/journal/apt logs from a running distro (or a pasted error). Modes: Lines (viewer + known fixes), Clusters (message types as bubbles, no rules), Fleet (which messages only broken distros share), Since sync (what still fails after a baseline or sync). Known-fix rules live in certsync/logdoctor.py.

Settings (auto-sync, the trust address) are saved to `%APPDATA%\wsl-certsync\settings.json`. **Start with Windows** in the tray menu adds a per-user `HKCU\...\Run` entry; no admin rights needed.

## Packaged exe

    .venv\Scripts\pip install -r requirements-dev.txt
    .venv\Scripts\python build_exe.py         # writes dist\WSL CertSync.exe (about 48 MB, raccoon icon)

The exe needs no Python. It is **not code-signed**, and PCs with an application control policy (Smart App Control, WDAC or AppLocker, common on managed office machines) will refuse to run it. To deploy it there, have it signed with your company's code-signing certificate or allow-listed by IT. Until then, run from source with `pythonw -m certsync`.

## Development

    .venv\Scripts\pip install -r requirements-dev.txt
    .venv\Scripts\python -m pytest            # unit tests; wsl.exe and PowerShell are always mocked
    .venv\Scripts\ruff check .                # lint, including docstrings on every public definition

Layout of `certsync/`:

| Module | What it holds |
| --- | --- |
| `backend.py` | Every call to wsl.exe and PowerShell (through `_run`) and the parsing of their output |
| `engine.py` | `SyncEngine` and `HealthEngine` (worker threads, Qt signals) and the pure helpers the tray uses |
| `health.py` | Health score and plain-language diagnosis (pure) |
| `trust.py` | Tool trust detection, the fix/undo scripts, certificate chain parsing and judging (pure) |
| `logdoctor.py` | Known-failure rules and line classification (pure) |
| `logmine.py` | Rule-free log analysis: message templates, fleet comparison, since-baseline diff (pure) |
| `settings.py` | Settings file and the Start with Windows entry |
| `icon.py` | Writes the raccoon as a multi-size .ico |
| `demo.py` | The simulated fleet behind `--demo` |
| `theme.py`, `paint.py` | Colours, stylesheet and shared drawing helpers |
| `ui.py`, `health_ui.py`, `inspect_ui.py`, `intel_ui.py`, `logs_ui.py`, `trust_ui.py`, `raccoon.py` | Widgets |

Tests never start a real process: `tests/conftest.py` replaces `backend._run` for every test and fails the test if anything gets through. The chain tests use real openssl output captured from example.com and badssl.com (`tests/data`).
