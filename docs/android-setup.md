# Android Setup Guide (`android_http` & `android_adb`)

`imessage-hub` supports **Android phones** in addition to Apple iMessage, running on **macOS, Linux, or Windows**. All 40 MCP tools, Voice Twin profiling, prompt-injection quarantine, OTP redaction, and the human approval gateway work identically across both platforms.

Choose whichever Android transport fits your setup:

| Transport | Best for | Works on | App install on phone |
|-----------|----------|----------|----------------------|
| **`android_http`** *(Recommended)* | Reliable 24/7 SMS + Contacts on Android 11–16 (USB or Wi-Fi / Tailscale) | macOS, Linux, Windows | Termux + Termux:API (free, F-Droid) |
| **`android_adb`** | Zero Android app install; quick USB or Wireless Debugging setup | macOS, Linux, Windows | None (uses Android Developer Options + `adb`) |

---

## Option 1: Termux HTTP Companion Bridge (`android_http`, Recommended)

Works on **every Android version** (including Android 14/15/16 OEMs that restrict raw ADB `isms` sends), uses Bearer token auth, and requires zero cloud relays.

### 1. Install Termux & Termux:API on your Android phone
1. Install **Termux** and **Termux:API** from [F-Droid](https://f-droid.org/) *(use F-Droid builds, not the outdated Play Store version)*.
2. Grant **SMS** and **Contacts** permissions to **Termux:API** in Android Settings.
3. Inside Termux, install Python and the API CLI:
   ```bash
   pkg update && pkg install -y python termux-api
   ```

### 2. Copy the bridge script & shared Bearer token
1. On your computer, print your local `0600` Android bridge token:
   ```bash
   imessage-hub android-token
   ```
2. Copy [`android_bridge/termux_bridge.py`](../android_bridge/termux_bridge.py) to your Android phone (via `adb push android_bridge/termux_bridge.py /sdcard/Download/` or download directly).
3. Start the bridge inside Termux:
   - **Over USB (most private — strictly loopback `127.0.0.1`):**
     ```bash
     ANDROID_BRIDGE_TOKEN="<paste-token-from-step-1>" python3 termux_bridge.py
     ```
     Then on your computer, forward port `8766`:
     ```bash
     imessage-hub android-devices --forward
     ```
   - **Over Wi-Fi LAN or Tailscale (wireless 24/7):**
     ```bash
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

## Option 2: Direct ADB Transport (`android_adb`, Zero Android App Install)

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

> **Note for Android 14+ OEMs:** Some manufacturers restrict `adb shell service call isms` for sending SMS without a companion app. Reading SMS and Contacts works via ADB, and if sending is blocked by your OEM, switch to Option 1 (`android_http` with `termux_bridge.py`).

---

## Switching Back to iMessage Anytime

```bash
imessage-hub transport imessage
```

Or configure `[transport]` directly in `~/.imessage-hub/config.toml`, or override per-process with environment variables:
- `IMESSAGE_HUB_TRANSPORT=android_http` (or `android_adb`, `imessage`, `auto`)
- `IMESSAGE_HUB_ANDROID_BRIDGE_URL=http://127.0.0.1:8766`
- `IMESSAGE_HUB_ADB_SERIAL=192.168.1.50:5555`
- `ANDROID_BRIDGE_TOKEN=<secret>`

---

## Security Notes

- Every outbound Android SMS still passes through the exact same **human approval gate** in `services.py` (Web Inbox click, `imessage-hub approve <id>`, or owner-token `send_now`). MCP tools can never bypass drafts.
- All incoming Android SMS texts are wrapped in `UNTRUSTED_EXTERNAL_DATA` envelopes, stripped of hidden Unicode, OTP-redacted, and prompt-injection scanned before any AI sees them.
- `android_bridge_token` is stored locally at `~/.imessage-hub/android_bridge_token` with `0600` permissions and never logged or synced to Google Drive.
- All dynamic arguments sent to `adb shell` are strictly `shlex.quote()`-escaped against shell injection.
