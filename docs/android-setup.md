# Android Setup Guide (`android_web`, `android_http`, & `android_adb`)

`imessage-hub` supports **Android phones** in addition to Apple iMessage, running on **macOS, Linux, or Windows**. All 40 MCP tools, Voice Twin profiling, prompt-injection quarantine, OTP redaction, and the human approval gateway work identically across both platforms.

Choose whichever Android transport fits your setup:

| Transport | Best for | SMS + RCS + GIFs | Phone app / proxy needed? |
|-----------|----------|------------------|---------------------------|
| **`android_web`** *(Recommended)* | **Zero phone app, zero proxy/Tailscale** — scan QR once at Google Messages for Web | **SMS + RCS + Photos/GIFs** | **None** (uses Google Messages already on Android) |
| **`android_http`** | Headless 24/7 local SMS + Contacts over USB or Wi-Fi/Tailscale | SMS + Contacts | Termux + Termux:API (free, F-Droid) |
| **`android_adb`** | Quick USB or Wireless Debugging setup without browser or phone app | SMS + Contacts | None (Android Developer Options + `adb`) |

---

## Option 1: Google Messages for Web (`android_web`, Recommended — Zero Phone App)

Uses your **real Android SIM/RCS number** directly via Google Messages for Web (`messages.google.com/web`), stored in a private local Chromium profile (`~/.imessage-hub/google_messages_profile`, `chmod 700`). Zero cloud relays, zero phone proxies, and supports **SMS, RCS, photos, videos, and GIFs**.

### 1. Install Playwright Chromium (one-time)
```bash
~/.imessage-hub/venv/bin/pip install playwright
~/.imessage-hub/venv/bin/playwright install chromium
```
*(Or when installing from source: `uv sync --extra android-web && uv run playwright install chromium`.)*

### 2. Pair your Android phone once (QR code)
```bash
imessage-hub android-pair
```
1. A local Chromium window opens to `https://messages.google.com/web/authentication`.
2. On your Android phone, open **Google Messages → Profile icon → Device pairing → QR code scanner** and scan the QR code *(toggle **"Remember this computer"** so future runs stay signed in headlessly)*.
3. Once your conversations load, `imessage-hub android-pair` automatically saves the local session and switches your hub to `android_web`.

### 3. Verify
```bash
imessage-hub doctor
```

---

## Option 2: Termux HTTP Companion Bridge (`android_http`)

Works on **every Android version** (including Android 14–16) with zero browser memory overhead, Bearer token auth, and zero cloud relays.

### 1. Install Termux & Termux:API on your Android phone
1. Install **Termux** and **Termux:API** from [F-Droid](https://f-droid.org/) *(use F-Droid builds, not the outdated Play Store version)*.
2. Grant **SMS** and **Contacts** permissions to **Termux:API** in Android Settings (and set Battery to **Unrestricted**).
3. Inside Termux, install Python and the API CLI:
   ```bash
   pkg update && pkg install -y python termux-api
   ```

### 2. Copy the bridge script & shared Bearer token
1. On your computer, print your local `0600` Android bridge token:
   ```bash
   imessage-hub android-token
   ```
2. Copy [`android_bridge/termux_bridge.py`](../android_bridge/termux_bridge.py) to your Android phone.
3. Start the bridge inside Termux:
   - **Over USB (strictly loopback `127.0.0.1`):**
     ```bash
     termux-wake-lock
     ANDROID_BRIDGE_TOKEN="<paste-token-from-step-1>" python3 termux_bridge.py
     ```
     Then on your computer, forward port `8766`:
     ```bash
     imessage-hub android-devices --forward
     ```
   - **Over Wi-Fi LAN or Tailscale (wireless 24/7):**
     ```bash
     termux-wake-lock
     ANDROID_BRIDGE_TOKEN="<paste-token-from-step-1>" python3 termux_bridge.py --host 0.0.0.0 --port 8766
     ```

### 3. Switch `imessage-hub` to `android_http`
```bash
# USB port-forward (default http://127.0.0.1:8766):
imessage-hub transport android_http

# Or Wi-Fi / Tailscale IP:
imessage-hub transport android_http --bridge-url http://192.168.1.50:8766

# Verify connection:
imessage-hub doctor
```

---

## Option 3: Direct ADB Transport (`android_adb`, Zero Android App Install)

Connects directly over USB or Android Wireless Debugging using `adb`.

### 1. Install Android Platform Tools (`adb`)
- **macOS:** `brew install android-platform-tools`
- **Ubuntu/Debian:** `sudo apt install adb`
- **Windows:** `winget install Google.PlatformTools`

### 2. Enable Debugging on Android
1. Open **Settings → About phone** and tap **Build number** 7 times.
2. Open **Settings → System → Developer options** and enable **USB debugging** (and optionally **Wireless debugging**).
3. Connect via USB (tap **Allow USB debugging** on phone) or pair wirelessly:
   ```bash
   adb pair 192.168.1.50:<pair-port>
   adb connect 192.168.1.50:<connect-port>
   ```
4. Verify your phone appears as `device`:
   ```bash
   imessage-hub android-devices
   ```

### 3. Switch `imessage-hub` to `android_adb`
```bash
# Auto-detect the connected USB/Wi-Fi device:
imessage-hub transport android_adb

# Or pin a specific device serial / Wireless Debugging address:
imessage-hub transport android_adb --adb-serial 192.168.1.50:5555

# Verify connection:
imessage-hub doctor
```

> **Note for Android 14+ OEMs:** Some manufacturers restrict `adb shell service call isms` for sending SMS without a companion app. Reading SMS and Contacts works via ADB, and if sending is blocked by your OEM, switch to Option 1 (`android_web`) or Option 2 (`android_http`).

---

## Switching Back to iMessage Anytime

```bash
imessage-hub transport imessage
```

Or configure `[transport]` directly in `~/.imessage-hub/config.toml`, or override per-process with environment variables:
- `IMESSAGE_HUB_TRANSPORT=android_web` (or `android_http`, `android_adb`, `imessage`, `auto`)
- `IMESSAGE_HUB_ANDROID_BRIDGE_URL=http://127.0.0.1:8766`
- `IMESSAGE_HUB_ADB_SERIAL=192.168.1.50:5555`
- `ANDROID_BRIDGE_TOKEN=<secret>`

---

## Security Notes

- Every outbound Android message still passes through the exact same **human approval gate** in `services.py` (Web Inbox click, `imessage-hub approve <id>`, or owner-token `send_now`). MCP tools can never bypass drafts.
- All incoming Android texts are wrapped in `UNTRUSTED_EXTERNAL_DATA` envelopes, stripped of hidden Unicode, OTP-redacted, and prompt-injection scanned before any AI sees them.
- `google_messages_profile/` (`0700`), `android_web_state.json` (`0600`), and `android_bridge_token` (`0600`) stay strictly local in `~/.imessage-hub/` and are never logged or synced to Google Drive.
- All dynamic arguments sent to `adb shell` are strictly `shlex.quote()`-escaped against shell injection.
