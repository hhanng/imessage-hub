/**
 * iMessage Hub — Gemini iOS Outbox Bridge (Google Apps Script)
 *
 * Watches your Google Tasks list "iMessage Outbox" (written by your Gemini iOS Custom Gem)
 * and writes HMAC-SHA256 signed JSON files to your Google Drive folder:
 *   My Drive / <WORKSPACE_FOLDER_NAME> / outbox / pending /
 *
 * Google Drive for Desktop syncs those signed files to your 24/7 MacBook, where
 * imessage-hub verifies the HMAC signature against ~/.imessage-hub/outbox_secret and sends.
 *
 * Setup:
 * 1. Set WORKSPACE_FOLDER_NAME below to match your Google Drive folder synced to `outbox_dir`
 * 2. Add Service: Tasks API (identifier: Tasks)
 * 3. Project Settings -> Script Properties -> add OUTBOX_HMAC_SECRET (from `imessage-hub outbox-secret`)
 * 4. Add a Time-driven trigger for `syncOutboxTasksToDrive` every 1 minute.
 */

const TASK_LIST_NAME = "iMessage Outbox";
const WORKSPACE_FOLDER_NAME = "iMessage Hub";

function syncOutboxTasksToDrive() {
  const secret = PropertiesService.getScriptProperties().getProperty("OUTBOX_HMAC_SECRET");
  if (!secret) {
    throw new Error("Missing Script Property OUTBOX_HMAC_SECRET. Run `imessage-hub outbox-secret` on your MacBook.");
  }

  const listId = getOrCreateTaskListId_(TASK_LIST_NAME);
  const response = Tasks.Tasks.list(listId, { showCompleted: false, maxResults: 20 });
  const items = response.items || [];
  if (!items.length) return;

  const pendingFolder = getPendingOutboxFolder_();

  for (const task of items) {
    if (task.status === "completed") continue;

    const parsed = parseOutboxTask_(task.title || "", task.notes || "");
    if (!parsed) {
      continue;
    }

    const requestId = "gtask_" + task.id;
    const createdAt = new Date().toISOString();
    const sig = computeHmacSha256Hex_(
      secret,
      requestId + "\n" + parsed.recipient + "\n" + parsed.body + "\n" + createdAt
    );

    const payload = {
      id: requestId,
      source: "gemini_ios_google_tasks",
      recipient: parsed.recipient,
      body: parsed.body,
      created_at: createdAt,
      hmac_sha256: sig,
    };

    const filename = requestId.replace(/[^a-zA-Z0-9_-]/g, "_") + ".json";
    pendingFolder.createFile(filename, JSON.stringify(payload, null, 2), MimeType.PLAIN_TEXT);

    Tasks.Tasks.patch({ status: "completed" }, listId, task.id);
  }
}

function parseOutboxTask_(title, notes) {
  const cleanTitle = title.trim();
  const cleanNotes = notes.trim();

  // Format 1: Title="TO: Jordan Taylor", Notes="Hey! Grabbing coffee..."
  let m = cleanTitle.match(/^TO\s*:\s*(.+)$/i);
  if (m && cleanNotes) {
    return { recipient: m[1].trim(), body: cleanNotes };
  }

  // Format 2: Single-line Title="TO: Jordan Taylor | MSG: Hey! Grabbing coffee..."
  m = cleanTitle.match(/^TO\s*:\s*([^|]+)\|\s*MSG\s*:\s*(.+)$/i);
  if (m) {
    return { recipient: m[1].trim(), body: m[2].trim() };
  }

  return null;
}

function computeHmacSha256Hex_(secret, message) {
  const rawBytes = Utilities.computeHmacSha256Signature(
    message,
    secret,
    Utilities.Charset.UTF_8
  );
  return rawBytes
    .map(function (b) {
      const v = b < 0 ? b + 256 : b;
      return ("0" + v.toString(16)).slice(-2);
    })
    .join("");
}

function getOrCreateTaskListId_(name) {
  const lists = Tasks.Tasklists.list().items || [];
  for (const l of lists) {
    if ((l.title || "").trim().toLowerCase() === name.toLowerCase()) {
      return l.id;
    }
  }
  const created = Tasks.Tasklists.insert({ title: name });
  return created.id;
}

function getPendingOutboxFolder_() {
  const wsIter = DriveApp.getFoldersByName(WORKSPACE_FOLDER_NAME);
  if (!wsIter.hasNext()) {
    throw new Error("Google Drive folder not found: " + WORKSPACE_FOLDER_NAME);
  }
  const ws = wsIter.next();
  const outbox = getOrCreateSubfolder_(ws, "outbox");
  return getOrCreateSubfolder_(outbox, "pending");
}

function getOrCreateSubfolder_(parent, name) {
  const iter = parent.getFoldersByName(name);
  return iter.hasNext() ? iter.next() : parent.createFolder(name);
}
