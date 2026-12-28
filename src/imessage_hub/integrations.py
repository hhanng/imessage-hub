"""Bridges for Apple Reminders (remindctl), Apple Calendar, Apple Notes, and Google Calendar links."""

from __future__ import annotations

import shutil
import subprocess
from datetime import datetime, timedelta
from typing import Any
from urllib.parse import urlencode

from imessage_hub.config import HubConfig
from imessage_hub.security import _escape_applescript


def _parse_iso_dt(value: str | None) -> datetime | None:
    if not value:
        return None
    s = value.strip().replace("Z", "+00:00")
    try:
        return datetime.fromisoformat(s)
    except ValueError:
        return None


def build_google_calendar_url(item: dict[str, Any]) -> str:
    """Build a zero-credential one-click Google Calendar template URL for any staged event."""
    params: dict[str, str] = {
        "action": "TEMPLATE",
        "text": item.get("title", "iMessage Event"),
        "details": item.get("description", ""),
    }
    if loc := item.get("location"):
        params["location"] = loc
    start_dt = _parse_iso_dt(item.get("start_iso"))
    end_dt = _parse_iso_dt(item.get("end_iso")) or (
        start_dt + timedelta(hours=1) if start_dt else None
    )
    if start_dt and end_dt:
        fmt = "%Y%m%dT%H%M%S"
        params["dates"] = f"{start_dt.strftime(fmt)}/{end_dt.strftime(fmt)}"
    return "https://calendar.google.com/calendar/render?" + urlencode(params)


def push_to_apple_reminders(cfg: HubConfig, item: dict[str, Any]) -> dict[str, Any]:
    """Create a reminder in Apple Reminders via `remindctl` (or AppleScript fallback)."""
    title = str(item.get("title") or "iMessage Follow-up").strip()
    due_iso = item.get("due_iso") or item.get("start_iso")
    list_name = cfg.integrations.apple_reminders_list

    remindctl = shutil.which("remindctl")
    if remindctl:
        cmd = [remindctl, "add", "--title", title, "--list", list_name]
        if due_iso:
            dt = _parse_iso_dt(due_iso)
            due_arg = dt.strftime("%Y-%m-%d %H:%M") if dt else str(due_iso)
            cmd.extend(["--due", due_arg])
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=15, check=False)
        if proc.returncode == 0:
            return {
                "synced": True,
                "destination": "apple_reminders",
                "method": "remindctl",
                "output": (proc.stdout or "").strip(),
            }

    # AppleScript fallback
    notes = str(item.get("description") or "")
    script = f'''
    tell application "Reminders"
        set targetList to default list
        try
            set targetList to list "{_escape_applescript(list_name)}"
        end try
        set newRem to make new reminder at end of targetList with properties {{name:"{_escape_applescript(title)}", body:"{_escape_applescript(notes)}"}}
        return id of newRem as string
    end tell
    '''
    proc = subprocess.run(["/usr/bin/osascript", "-e", script], capture_output=True, text=True, timeout=20, check=False)
    if proc.returncode != 0:
        raise RuntimeError(f"Apple Reminders sync failed: {(proc.stderr or proc.stdout).strip()}")
    return {
        "synced": True,
        "destination": "apple_reminders",
        "method": "osascript",
        "external_id": (proc.stdout or "").strip(),
    }


def push_to_apple_calendar(cfg: HubConfig, item: dict[str, Any]) -> dict[str, Any]:
    """Create an event in macOS Calendar.app via AppleScript."""
    title = str(item.get("title") or "iMessage Event").strip()
    notes = str(item.get("description") or "")
    location = str(item.get("location") or "")
    cal_name = cfg.integrations.apple_calendar_name

    start_dt = _parse_iso_dt(item.get("start_iso")) or (datetime.now() + timedelta(hours=1)).replace(
        minute=0, second=0, microsecond=0
    )
    end_dt = _parse_iso_dt(item.get("end_iso")) or (start_dt + timedelta(hours=1))

    script = f'''
    set startDate to current date
    set year of startDate to {start_dt.year}
    set month of startDate to {start_dt.month}
    set day of startDate to {start_dt.day}
    set time of startDate to {start_dt.hour * 3600 + start_dt.minute * 60 + start_dt.second}

    set endDate to current date
    set year of endDate to {end_dt.year}
    set month of endDate to {end_dt.month}
    set day of endDate to {end_dt.day}
    set time of endDate to {end_dt.hour * 3600 + end_dt.minute * 60 + end_dt.second}

    tell application "Calendar"
        set targetCal to first calendar whose name is "{_escape_applescript(cal_name)}"
        set newEv to make new event at end of events of targetCal with properties {{summary:"{_escape_applescript(title)}", start date:startDate, end date:endDate, location:"{_escape_applescript(location)}", description:"{_escape_applescript(notes)}"}}
        return uid of newEv as string
    end tell
    '''
    proc = subprocess.run(["/usr/bin/osascript", "-e", script], capture_output=True, text=True, timeout=20, check=False)
    if proc.returncode != 0:
        raise RuntimeError(
            f"Apple Calendar sync failed (check calendar '{cal_name}' and Automation permissions): "
            f"{(proc.stderr or proc.stdout).strip()}"
        )
    return {
        "synced": True,
        "destination": "apple_calendar",
        "method": "osascript",
        "external_id": (proc.stdout or "").strip(),
    }


def push_to_apple_notes(cfg: HubConfig, item: dict[str, Any]) -> dict[str, Any]:
    """Create a note in Apple Notes inside the configured folder via AppleScript."""
    title = str(item.get("title") or "iMessage Context Note").strip()
    body_text = str(item.get("description") or "").replace("\n", "<br>")
    folder_name = cfg.integrations.apple_notes_folder
    html_body = f"<h1>{_escape_applescript(title)}</h1><p>{_escape_applescript(body_text)}</p>"

    script = f'''
    tell application "Notes"
        if not (exists folder "{_escape_applescript(folder_name)}") then
            make new folder with properties {{name:"{_escape_applescript(folder_name)}"}}
        end if
        set targetFolder to folder "{_escape_applescript(folder_name)}"
        set newNote to make new note at targetFolder with properties {{body:"{html_body}"}}
        return id of newNote as string
    end tell
    '''
    proc = subprocess.run(["/usr/bin/osascript", "-e", script], capture_output=True, text=True, timeout=20, check=False)
    if proc.returncode != 0:
        raise RuntimeError(f"Apple Notes sync failed: {(proc.stderr or proc.stdout).strip()}")
    return {
        "synced": True,
        "destination": "apple_notes",
        "method": "osascript",
        "external_id": (proc.stdout or "").strip(),
    }


def sync_staged_item(
    cfg: HubConfig,
    item: dict[str, Any],
    *,
    destination_override: str | None = None,
) -> dict[str, Any]:
    """Dispatch a staged item to Apple Calendar, Apple Reminders, Apple Notes, or Google Calendar link."""
    dest = (destination_override or item.get("destination") or "").strip().lower()
    if not dest:
        kind = item.get("kind", "calendar_event")
        dest = {
            "calendar_event": "apple_calendar",
            "reminder": "apple_reminders",
            "note": "apple_notes",
        }.get(kind, "apple_notes")

    if dest == "apple_calendar":
        return push_to_apple_calendar(cfg, item)
    if dest == "apple_reminders":
        return push_to_apple_reminders(cfg, item)
    if dest == "apple_notes":
        return push_to_apple_notes(cfg, item)
    if dest == "google_calendar":
        # Returns structured handoff + click URL so Antigravity's `gcalendar` CLI or browser can create it
        return {
            "synced": False,
            "handoff": True,
            "destination": "google_calendar",
            "google_calendar_url": build_google_calendar_url(item),
            "gcalendar_payload": {
                "summary": item.get("title", ""),
                "description": item.get("description", ""),
                "location": item.get("location", ""),
                "start": item.get("start_iso"),
                "end": item.get("end_iso"),
            },
            "note": (
                "Open google_calendar_url directly or ask Antigravity to push this payload via its "
                "connected gcalendar plugin, then mark the staged item synced."
            ),
        }
    raise ValueError(f"Unsupported sync destination: {dest!r}")
