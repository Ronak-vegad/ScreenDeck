# ScreenDeck

Phone-based remote control for multi-monitor Windows workspaces. A mobile web app connects over Tailscale HTTPS and WebSockets to a Python agent running in your interactive Windows desktop session.

## Workspace Layout

- `agent/` - FastAPI Windows agent (monitors, Win32 window placement and actions, launcher, scenes, security, local PC `/admin` page, and built static UI in `agent/static/`)
- `ui/` - Vite + React + TypeScript mobile-first PWA UI (builds into `agent/static/`)
- `scripts/phase0_spike.py` - safe, report-only Windows monitor and visible-window inspection script
- `scripts/seed_apps.py` - helper to populate initial app presets into `%APPDATA%\ScreenDeck\apps.json`
- `start_screendeck.ps1` - PowerShell startup script for Tailscale HTTPS mode
- `tests/` - unit and API tests (Win32 APIs are mocked so tests never launch or move real windows)
- `docs/positioning-phase1_5.md` - comparison against Stream Deck, AutoHotkey v2, and PowerToys FancyZones

## 1. Phase 0: Report-Only Verification

Uses the Python standard library only (`requirements-phase0.txt`):

```powershell
python --version
python .\scripts\phase0_spike.py
```

Compare `phase0-report.json` (device keys, negative desktop coordinates, work areas, scale factors, window classes, and titles) against Windows Display Settings.

## 2. Installing Dependencies

Python 3.12 or newer on Windows:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

## 3. Running with Tailscale HTTPS (Phone and PC)

1. Install Tailscale on both your Windows PC and phone, and sign in to the same account.
2. Enable MagicDNS and HTTPS Certificates in the Tailscale admin console.
3. Allow TCP port `8765` only from the Tailscale subnet (`100.64.0.0/10`) in Windows Defender Firewall (run in an Administrator PowerShell once):
   ```powershell
   New-NetFirewallRule -DisplayName "ScreenDeck Tailscale HTTPS" -Direction Inbound -Protocol TCP -LocalPort 8765 -RemoteAddress 100.64.0.0/10 -Action Allow
   ```
4. Start the agent using the startup script (auto-detects your Tailscale IPv4 and MagicDNS domain, generates or refreshes TLS certs in `certs/`, enables shell apps, seeds initial apps once, and starts `agent.main`):
   ```powershell
   .\start_screendeck.ps1
   ```
   Or start it manually with environment variables:
   ```powershell
   $env:SCREENDECK_HOST = "YOUR_TAILSCALE_IPV4"
   $env:SCREENDECK_PORT = "8765"
   $env:SCREENDECK_ADMIN_PORT = "8766"
   $env:SCREENDECK_ALLOW_REMOTE = "1"
   $env:SCREENDECK_ALLOWED_HOSTS = "YOUR_MACHINE.YOUR_TAILNET.ts.net"
   $env:SCREENDECK_TLS_CERT = "E:\Screendesk\certs\YOUR_MACHINE.YOUR_TAILNET.ts.net.crt"
   $env:SCREENDECK_TLS_KEY = "E:\Screendesk\certs\YOUR_MACHINE.YOUR_TAILNET.ts.net.key"
   # Optional: allow shell-command apps registered via /admin
   $env:SCREENDECK_ALLOW_SHELL_APPS = "1"
   python -m agent.main
   ```
5. Open `http://127.0.0.1:8766/admin` on the PC to manage approved apps, generate pairing QR codes, approve pending phones, or revoke paired devices.
6. Scan the QR code once in your phone browser (`https://YOUR_MACHINE.YOUR_TAILNET.ts.net:8765`) and tap Pair device. Use your browser's Add to Home screen / Install option to open ScreenDeck in full-screen standalone mode (portrait or landscape) without scanning the QR code again.

## 4. Local Loopback Test (PC Only)

```powershell
$env:SCREENDECK_ALLOWED_HOSTS = "localhost,127.0.0.1"
$env:SCREENDECK_ALLOW_REMOTE = "0"
python -m agent.main
```

Open `http://127.0.0.1:8765/admin` on the PC.

## 5. Rebuilding the Phone UI

```powershell
cd ui
npm install
npm run build
```

Built assets are written directly to `agent/static/`.

## 6. Tests

Run all unit and API tests (no real windows are launched or moved):

```powershell
python -m unittest discover -s tests -v
```
