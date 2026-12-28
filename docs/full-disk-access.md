# One-Time macOS Full Disk Access Setup

macOS protects `~/Library/Messages/chat.db` and Apple Contacts with System Integrity Protection (SIP/TCC). Because no script can modify Full Disk Access programmatically, you grant it once in System Settings:

1. Run diagnostics to get the exact resolved binary paths on your Mac:
   ```bash
   ~/.imessage-hub/venv/bin/imessage-hub doctor
   ```
   Look for:
   - `permissions.resolved_python_bin` (the real Python binary behind your venv symlink)
   - `permissions.imsg_path` (typically `/opt/homebrew/bin/imsg`)

2. Open **System Settings → Privacy & Security → Full Disk Access** and click **`+`**.

3. In the file picker, press **`⌘⇧G`** (Go to Folder), paste `resolved_python_bin`, press **Enter**, and click **Open**. Repeat for `imsg_path`.

4. Restart the 24/7 daemon and verify:
   ```bash
   launchctl kickstart -k "gui/$(id -u)/com.imessage-hub.daemon"
   ~/.imessage-hub/venv/bin/imessage-hub doctor
   ```
   Confirm `chat_db_readable: true` and `contacts_readable: true`.

5. **Automation Prompts:** The first time you send a message or sync a staged Calendar/Reminder/Note item, macOS will prompt you to allow Automation for **Messages**, **Calendar**, **Reminders**, or **Notes**—click **Allow**.
