#!/usr/bin/env python3
"""MCP server for Google Workspace: Gmail, Calendar, Drive, Docs, Sheets, Contacts.

So Sensei (and the web app) can read and write the user's Google files
directly instead of the user copying and pasting between them.

Sign-in: reuses the Google OAuth token the google-workspace skill already
keeps (default ~/.hermes/google_token.json; override with
GOOGLE_WORKSPACE_TOKEN). Refreshed tokens are written back to that file.
The token is never returned by any tool.

Safety: email is draft-only. gmail_draft saves a draft in Gmail; nothing is
sent from here. The user reviews and sends it from Gmail.
"""

from __future__ import annotations

import base64
import json
import os
from datetime import datetime, timedelta, timezone
from email.mime.text import MIMEText
from pathlib import Path

try:
    from mcp.server.mcpserver import MCPServer as _Server
except ImportError:  # pragma: no cover - mcp 1.x
    from mcp.server import fastmcp as _fastmcp

    _Server = _fastmcp.FastMCP  # type: ignore

mcp = _Server("google_workspace")

_MAX_TEXT = 20000  # cap on text returned from one file or email


def _token_path() -> Path:
    override = os.environ.get("GOOGLE_WORKSPACE_TOKEN", "").strip()
    return (
        Path(override).expanduser()
        if override
        else Path.home() / ".hermes" / "google_token.json"
    )


def _creds():
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials

    path = _token_path()
    if not path.exists():
        raise RuntimeError(
            "Google isn't signed in yet. Run the google-workspace skill's setup "
            "(scripts/setup.py) once, then try again."
        )
    data = json.loads(path.read_text())
    creds = Credentials.from_authorized_user_info(data, data.get("scopes"))
    if not creds.valid:
        if not creds.refresh_token:
            raise RuntimeError(
                "The Google sign-in has no refresh token. Sign in again."
            )
        try:
            creds.refresh(Request())
        except Exception as exc:  # expired/revoked refresh token
            raise RuntimeError(
                "Google sign-in expired and could not be renewed "
                f"({type(exc).__name__}). Sign in again."
            ) from None
        fresh = json.loads(creds.to_json())
        for key in ("account", "type", "universe_domain"):
            if key in data and key not in fresh:
                fresh[key] = data[key]
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(fresh, indent=2))
        os.chmod(tmp, 0o600)
        tmp.replace(path)
    return creds


def _svc(api: str, version: str):
    from googleapiclient.discovery import build

    return build(api, version, credentials=_creds(), cache_discovery=False)


def _ok(payload) -> str:
    return json.dumps(payload, ensure_ascii=False, indent=1)


def _err(exc: Exception) -> str:
    return _ok({"ok": False, "error": str(exc) or type(exc).__name__})


def _cap(text: str) -> str:
    return text if len(text) <= _MAX_TEXT else text[:_MAX_TEXT] + "\n…[cut: too long]"


def _clamp(n: int, lo: int = 1, hi: int = 50) -> int:
    return max(lo, min(hi, int(n)))


# ─────────────────────────────────────────────────────────────── Gmail ──


def _header(msg: dict, name: str) -> str:
    for h in msg.get("payload", {}).get("headers", []):
        if h.get("name", "").lower() == name.lower():
            return h.get("value", "")
    return ""


def _body_text(payload: dict) -> str:
    """Prefer text/plain anywhere in the MIME tree; fall back to text/html."""
    found = {"text/plain": "", "text/html": ""}

    def walk(part: dict) -> None:
        mime = part.get("mimeType", "")
        data = part.get("body", {}).get("data")
        if data and mime in found and not found[mime]:
            found[mime] = base64.urlsafe_b64decode(data + "==").decode(
                "utf-8", "replace"
            )
        for sub in part.get("parts", []) or []:
            walk(sub)

    walk(payload)
    return found["text/plain"] or found["text/html"]


@mcp.tool()
def gmail_search(query: str = "is:unread", max_results: int = 10) -> str:
    """Search Gmail with normal Gmail search words (e.g. 'from:bank newer_than:7d').

    Returns id, from, subject, date and a short preview for each email.
    """
    try:
        g = _svc("gmail", "v1")
        res = (
            g.users()
            .messages()
            .list(userId="me", q=query, maxResults=_clamp(max_results))
            .execute()
        )
        out = []
        for m in res.get("messages", []):
            msg = (
                g.users()
                .messages()
                .get(
                    userId="me",
                    id=m["id"],
                    format="metadata",
                    metadataHeaders=["From", "Subject", "Date"],
                )
                .execute()
            )
            out.append(
                {
                    "id": m["id"],
                    "from": _header(msg, "From"),
                    "subject": _header(msg, "Subject"),
                    "date": _header(msg, "Date"),
                    "preview": msg.get("snippet", ""),
                }
            )
        return _ok({"ok": True, "count": len(out), "emails": out})
    except Exception as exc:
        return _err(exc)


@mcp.tool()
def gmail_read(message_id: str) -> str:
    """Read one email's full text by its id (from gmail_search)."""
    try:
        msg = (
            _svc("gmail", "v1")
            .users()
            .messages()
            .get(userId="me", id=message_id, format="full")
            .execute()
        )
        return _ok(
            {
                "ok": True,
                "id": message_id,
                "thread_id": msg.get("threadId"),
                "from": _header(msg, "From"),
                "to": _header(msg, "To"),
                "subject": _header(msg, "Subject"),
                "date": _header(msg, "Date"),
                "body": _cap(_body_text(msg.get("payload", {}))),
            }
        )
    except Exception as exc:
        return _err(exc)


@mcp.tool()
def gmail_draft(to: str, subject: str, body: str, reply_to_message_id: str = "") -> str:
    """Save an email as a DRAFT in Gmail. Nothing is sent: the user sends it from Gmail.

    Give reply_to_message_id to make the draft a reply in that email's thread.
    """
    try:
        g = _svc("gmail", "v1")
        mime = MIMEText(body)
        mime["to"] = to
        mime["subject"] = subject
        draft: dict = {}
        if reply_to_message_id:
            orig = (
                g.users()
                .messages()
                .get(
                    userId="me",
                    id=reply_to_message_id,
                    format="metadata",
                    metadataHeaders=["Message-ID"],
                )
                .execute()
            )
            mid = _header(orig, "Message-ID")
            if mid:
                mime["In-Reply-To"] = mid
                mime["References"] = mid
            draft["threadId"] = orig.get("threadId")
        draft["raw"] = base64.urlsafe_b64encode(mime.as_bytes()).decode()
        res = g.users().drafts().create(userId="me", body={"message": draft}).execute()
        return _ok(
            {
                "ok": True,
                "draft_id": res.get("id"),
                "note": "Saved as a draft in Gmail. Not sent.",
            }
        )
    except Exception as exc:
        return _err(exc)


# ──────────────────────────────────────────────────────────── Calendar ──


@mcp.tool()
def calendar_events(days_ahead: int = 7, max_results: int = 20) -> str:
    """List upcoming events on the main calendar, from now through days_ahead days."""
    try:
        now = datetime.now(timezone.utc)
        res = (
            _svc("calendar", "v3")
            .events()
            .list(
                calendarId="primary",
                timeMin=now.isoformat(),
                timeMax=(now + timedelta(days=_clamp(days_ahead, 1, 90))).isoformat(),
                maxResults=_clamp(max_results, 1, 100),
                singleEvents=True,
                orderBy="startTime",
            )
            .execute()
        )
        events = [
            {
                "id": e.get("id"),
                "title": e.get("summary", "(no title)"),
                "start": e.get("start", {}).get("dateTime")
                or e.get("start", {}).get("date"),
                "end": e.get("end", {}).get("dateTime") or e.get("end", {}).get("date"),
                "where": e.get("location", ""),
            }
            for e in res.get("items", [])
        ]
        return _ok({"ok": True, "count": len(events), "events": events})
    except Exception as exc:
        return _err(exc)


@mcp.tool()
def calendar_add_event(
    title: str, start: str, end: str, description: str = "", location: str = ""
) -> str:
    """Add an event to the main calendar. start/end are ISO times with an offset,
    e.g. '2026-12-30T15:00:00-05:00'. Invites nobody."""
    try:
        body = {
            "summary": title,
            "start": {"dateTime": start},
            "end": {"dateTime": end},
            "description": description,
            "location": location,
        }
        e = (
            _svc("calendar", "v3")
            .events()
            .insert(calendarId="primary", body=body, sendUpdates="none")
            .execute()
        )
        return _ok({"ok": True, "id": e.get("id"), "link": e.get("htmlLink")})
    except Exception as exc:
        return _err(exc)


# ─────────────────────────────────────────────────────── Drive / Docs ──

_EXPORT = {
    "application/vnd.google-apps.document": "text/plain",
    "application/vnd.google-apps.spreadsheet": "text/csv",
    "application/vnd.google-apps.presentation": "text/plain",
}


@mcp.tool()
def drive_search(text: str, max_results: int = 10) -> str:
    """Find files in Google Drive whose name or contents contain the text."""
    try:
        safe = text.replace("\\", "\\\\").replace("'", "\\'")
        res = (
            _svc("drive", "v3")
            .files()
            .list(
                q=f"fullText contains '{safe}' and trashed = false",
                pageSize=_clamp(max_results),
                fields="files(id,name,mimeType,modifiedTime,webViewLink)",
                orderBy="modifiedTime desc",
            )
            .execute()
        )
        return _ok({"ok": True, "files": res.get("files", [])})
    except Exception as exc:
        return _err(exc)


@mcp.tool()
def drive_read(file_id: str) -> str:
    """Read a Drive file's text: Google Docs, Sheets (as CSV), Slides, or plain text files."""
    try:
        d = _svc("drive", "v3")
        meta = (
            d.files()
            .get(fileId=file_id, fields="id,name,mimeType,webViewLink")
            .execute()
        )
        mime = meta.get("mimeType", "")
        if mime in _EXPORT:
            raw = d.files().export(fileId=file_id, mimeType=_EXPORT[mime]).execute()
        elif mime.startswith("text/") or mime in ("application/json",):
            raw = d.files().get_media(fileId=file_id).execute()
        else:
            return _ok(
                {
                    "ok": False,
                    "name": meta.get("name"),
                    "error": f"Can't read this kind of file as text ({mime}).",
                }
            )
        text = raw.decode("utf-8", "replace") if isinstance(raw, bytes) else str(raw)
        return _ok(
            {
                "ok": True,
                "name": meta.get("name"),
                "link": meta.get("webViewLink"),
                "text": _cap(text),
            }
        )
    except Exception as exc:
        return _err(exc)


@mcp.tool()
def docs_create(title: str, text: str = "") -> str:
    """Create a new Google Doc, optionally with starting text. Returns its link."""
    try:
        docs = _svc("docs", "v1")
        doc = docs.documents().create(body={"title": title}).execute()
        if text:
            docs.documents().batchUpdate(
                documentId=doc["documentId"],
                body={
                    "requests": [
                        {"insertText": {"location": {"index": 1}, "text": text}}
                    ]
                },
            ).execute()
        return _ok(
            {
                "ok": True,
                "id": doc["documentId"],
                "link": f"https://docs.google.com/document/d/{doc['documentId']}/edit",
            }
        )
    except Exception as exc:
        return _err(exc)


@mcp.tool()
def docs_append(doc_id: str, text: str) -> str:
    """Add text to the end of an existing Google Doc."""
    try:
        docs = _svc("docs", "v1")
        doc = (
            docs.documents()
            .get(documentId=doc_id, fields="body(content(endIndex))")
            .execute()
        )
        end = max(1, doc["body"]["content"][-1]["endIndex"] - 1)
        docs.documents().batchUpdate(
            documentId=doc_id,
            body={
                "requests": [{"insertText": {"location": {"index": end}, "text": text}}]
            },
        ).execute()
        return _ok({"ok": True, "id": doc_id})
    except Exception as exc:
        return _err(exc)


# ────────────────────────────────────────────────────────────── Sheets ──


@mcp.tool()
def sheets_read(sheet_id: str, cell_range: str = "A1:Z200") -> str:
    """Read cells from a Google Sheet, e.g. cell_range='Sheet1!A1:D50'."""
    try:
        res = (
            _svc("sheets", "v4")
            .spreadsheets()
            .values()
            .get(spreadsheetId=sheet_id, range=cell_range)
            .execute()
        )
        return _ok(
            {"ok": True, "range": res.get("range"), "rows": res.get("values", [])}
        )
    except Exception as exc:
        return _err(exc)


@mcp.tool()
def sheets_add_rows(
    sheet_id: str, rows: list[list[str]], cell_range: str = "A1"
) -> str:
    """Add rows below the existing data in a Google Sheet. rows is a list of rows,
    each a list of cell values."""
    try:
        res = (
            _svc("sheets", "v4")
            .spreadsheets()
            .values()
            .append(
                spreadsheetId=sheet_id,
                range=cell_range,
                valueInputOption="USER_ENTERED",
                insertDataOption="INSERT_ROWS",
                body={"values": rows},
            )
            .execute()
        )
        return _ok({"ok": True, "updated": res.get("updates", {}).get("updatedRange")})
    except Exception as exc:
        return _err(exc)


# ──────────────────────────────────────────────────────────── Contacts ──


@mcp.tool()
def contacts_search(text: str, max_results: int = 10) -> str:
    """Look up contacts by name, email or phone."""
    try:
        p = _svc("people", "v1")
        # The People API wants one empty warm-up search before real results.
        p.people().searchContacts(query="", readMask="names").execute()
        res = (
            p.people()
            .searchContacts(
                query=text,
                pageSize=_clamp(max_results, 1, 30),
                readMask="names,emailAddresses,phoneNumbers",
            )
            .execute()
        )
        out = []
        for r in res.get("results", []):
            person = r.get("person", {})
            out.append(
                {
                    "name": (person.get("names") or [{}])[0].get("displayName", ""),
                    "emails": [
                        e.get("value") for e in person.get("emailAddresses", [])
                    ],
                    "phones": [
                        ph.get("value") for ph in person.get("phoneNumbers", [])
                    ],
                }
            )
        return _ok({"ok": True, "contacts": out})
    except Exception as exc:
        return _err(exc)


# ──────────────────────────────────────────────────── more Gmail tools ──


@mcp.tool()
def gmail_labels() -> str:
    """List Gmail labels (folders) with their ids."""
    try:
        res = _svc("gmail", "v1").users().labels().list(userId="me").execute()
        return _ok(
            {
                "ok": True,
                "labels": [
                    {"id": l["id"], "name": l["name"]} for l in res.get("labels", [])
                ],
            }
        )
    except Exception as exc:
        return _err(exc)


@mcp.tool()
def gmail_organize(
    message_id: str,
    add_labels: list[str] | None = None,
    remove_labels: list[str] | None = None,
    archive: bool = False,
    mark_read: bool | None = None,
) -> str:
    """Label, archive, or mark an email read/unread. Labels are ids or names from gmail_labels."""
    try:
        g = _svc("gmail", "v1")
        by_name = {
            l["name"].lower(): l["id"]
            for l in g.users().labels().list(userId="me").execute().get("labels", [])
        }
        lid = lambda x: by_name.get(x.lower(), x)  # noqa: E731
        add = [lid(x) for x in (add_labels or [])]
        rem = [lid(x) for x in (remove_labels or [])]
        if archive:
            rem.append("INBOX")
        if mark_read is True:
            rem.append("UNREAD")
        elif mark_read is False:
            add.append("UNREAD")
        g.users().messages().modify(
            userId="me", id=message_id, body={"addLabelIds": add, "removeLabelIds": rem}
        ).execute()
        return _ok({"ok": True, "id": message_id, "added": add, "removed": rem})
    except Exception as exc:
        return _err(exc)


@mcp.tool()
def gmail_trash(message_id: str) -> str:
    """Move an email to Trash (recoverable for 30 days). Never deletes forever."""
    try:
        _svc("gmail", "v1").users().messages().trash(
            userId="me", id=message_id
        ).execute()
        return _ok({"ok": True, "id": message_id, "note": "Moved to Trash."})
    except Exception as exc:
        return _err(exc)


@mcp.tool()
def gmail_drafts(max_results: int = 10) -> str:
    """List saved Gmail drafts (to, subject)."""
    try:
        g = _svc("gmail", "v1")
        res = (
            g.users()
            .drafts()
            .list(userId="me", maxResults=_clamp(max_results))
            .execute()
        )
        out = []
        for d in res.get("drafts", []):
            full = (
                g.users()
                .drafts()
                .get(userId="me", id=d["id"], format="metadata")
                .execute()
            )
            msg = full.get("message", {})
            out.append(
                {
                    "draft_id": d["id"],
                    "to": _header(msg, "To"),
                    "subject": _header(msg, "Subject"),
                }
            )
        return _ok({"ok": True, "drafts": out})
    except Exception as exc:
        return _err(exc)


# ─────────────────────────────────────────────── more Calendar tools ──


@mcp.tool()
def calendar_update_event(
    event_id: str,
    title: str = "",
    start: str = "",
    end: str = "",
    description: str = "",
    location: str = "",
) -> str:
    """Change an event. Only the fields you give are changed."""
    try:
        patch: dict = {}
        if title:
            patch["summary"] = title
        if start:
            patch["start"] = {"dateTime": start}
        if end:
            patch["end"] = {"dateTime": end}
        if description:
            patch["description"] = description
        if location:
            patch["location"] = location
        e = (
            _svc("calendar", "v3")
            .events()
            .patch(
                calendarId="primary", eventId=event_id, body=patch, sendUpdates="none"
            )
            .execute()
        )
        return _ok({"ok": True, "id": e.get("id"), "link": e.get("htmlLink")})
    except Exception as exc:
        return _err(exc)


@mcp.tool()
def calendar_delete_event(event_id: str) -> str:
    """Delete an event from the main calendar (tells nobody)."""
    try:
        _svc("calendar", "v3").events().delete(
            calendarId="primary", eventId=event_id, sendUpdates="none"
        ).execute()
        return _ok({"ok": True, "id": event_id})
    except Exception as exc:
        return _err(exc)


@mcp.tool()
def calendar_add_meet(title: str, start: str, end: str, description: str = "") -> str:
    """Add an event with a Google Meet video link. Returns the Meet link. Invites nobody."""
    try:
        import uuid

        body = {
            "summary": title,
            "description": description,
            "start": {"dateTime": start},
            "end": {"dateTime": end},
            "conferenceData": {
                "createRequest": {
                    "requestId": uuid.uuid4().hex,
                    "conferenceSolutionKey": {"type": "hangoutsMeet"},
                }
            },
        }
        e = (
            _svc("calendar", "v3")
            .events()
            .insert(
                calendarId="primary",
                body=body,
                conferenceDataVersion=1,
                sendUpdates="none",
            )
            .execute()
        )
        return _ok(
            {
                "ok": True,
                "id": e.get("id"),
                "meet_link": e.get("hangoutLink"),
                "link": e.get("htmlLink"),
            }
        )
    except Exception as exc:
        return _err(exc)


# ─────────────────────────────────────────────────── more Drive tools ──


@mcp.tool()
def drive_list_folder(folder_id: str = "root", max_results: int = 50) -> str:
    """List what's inside a Drive folder ('root' = My Drive)."""
    try:
        res = (
            _svc("drive", "v3")
            .files()
            .list(
                q=f"'{folder_id}' in parents and trashed = false",
                pageSize=_clamp(max_results, 1, 200),
                fields="files(id,name,mimeType,modifiedTime,webViewLink)",
                orderBy="folder,name",
            )
            .execute()
        )
        return _ok({"ok": True, "files": res.get("files", [])})
    except Exception as exc:
        return _err(exc)


@mcp.tool()
def drive_create_folder(name: str, parent_id: str = "root") -> str:
    """Make a new folder in Drive."""
    try:
        f = (
            _svc("drive", "v3")
            .files()
            .create(
                body={
                    "name": name,
                    "mimeType": "application/vnd.google-apps.folder",
                    "parents": [parent_id],
                },
                fields="id,webViewLink",
            )
            .execute()
        )
        return _ok({"ok": True, "id": f["id"], "link": f.get("webViewLink")})
    except Exception as exc:
        return _err(exc)


@mcp.tool()
def drive_upload(
    local_path: str, folder_id: str = "root", convert_to_google: bool = False
) -> str:
    """Upload a file from this computer to Drive. convert_to_google turns Word/Excel/
    PowerPoint/CSV files into Google Docs/Sheets/Slides."""
    try:
        import mimetypes

        from googleapiclient.http import MediaFileUpload

        path = Path(local_path).expanduser()
        if not path.is_file():
            return _ok({"ok": False, "error": f"No such file: {path}"})
        mime = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        body: dict = {"name": path.name, "parents": [folder_id]}
        if convert_to_google:
            target = {
                ".docx": "document",
                ".doc": "document",
                ".txt": "document",
                ".md": "document",
                ".xlsx": "spreadsheet",
                ".xls": "spreadsheet",
                ".csv": "spreadsheet",
                ".pptx": "presentation",
                ".ppt": "presentation",
            }.get(path.suffix.lower())
            if target:
                body["mimeType"] = f"application/vnd.google-apps.{target}"
                body["name"] = path.stem
        f = (
            _svc("drive", "v3")
            .files()
            .create(
                body=body,
                media_body=MediaFileUpload(str(path), mimetype=mime, resumable=True),
                fields="id,name,webViewLink",
            )
            .execute()
        )
        return _ok(
            {"ok": True, "id": f["id"], "name": f["name"], "link": f.get("webViewLink")}
        )
    except Exception as exc:
        return _err(exc)


@mcp.tool()
def drive_download(file_id: str, save_to: str = "~/Downloads") -> str:
    """Save a Drive file to this computer. Google Docs/Sheets/Slides are saved as
    Word/Excel/PowerPoint files. save_to is a folder or a full file path."""
    try:
        import io

        from googleapiclient.http import MediaIoBaseDownload

        d = _svc("drive", "v3")
        meta = d.files().get(fileId=file_id, fields="name,mimeType").execute()
        office = {
            "application/vnd.google-apps.document": (
                ".docx",
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            ),
            "application/vnd.google-apps.spreadsheet": (
                ".xlsx",
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            ),
            "application/vnd.google-apps.presentation": (
                ".pptx",
                "application/vnd.openxmlformats-officedocument.presentationml.presentation",
            ),
        }
        name = meta["name"]
        if meta["mimeType"] in office:
            ext, mime = office[meta["mimeType"]]
            req = d.files().export_media(fileId=file_id, mimeType=mime)
            name += ext
        else:
            req = d.files().get_media(fileId=file_id)
        dest = Path(save_to).expanduser()
        if dest.is_dir() or not dest.suffix:
            dest.mkdir(parents=True, exist_ok=True)
            dest = dest / name.replace("/", "_")
        buf = io.FileIO(str(dest), "wb")
        dl = MediaIoBaseDownload(buf, req)
        done = False
        while not done:
            _, done = dl.next_chunk()
        buf.close()
        return _ok({"ok": True, "saved": str(dest)})
    except Exception as exc:
        return _err(exc)


@mcp.tool()
def drive_move_or_rename(
    file_id: str, new_name: str = "", to_folder_id: str = ""
) -> str:
    """Rename a Drive file and/or move it into another folder."""
    try:
        d = _svc("drive", "v3")
        kwargs: dict = {"fileId": file_id, "fields": "id,name,parents,webViewLink"}
        if to_folder_id:
            old = (
                d.files()
                .get(fileId=file_id, fields="parents")
                .execute()
                .get("parents", [])
            )
            kwargs["addParents"] = to_folder_id
            kwargs["removeParents"] = ",".join(old)
        f = (
            d.files()
            .update(body={"name": new_name} if new_name else {}, **kwargs)
            .execute()
        )
        return _ok(
            {"ok": True, "id": f["id"], "name": f["name"], "link": f.get("webViewLink")}
        )
    except Exception as exc:
        return _err(exc)


@mcp.tool()
def drive_share(
    file_id: str, email: str, role: str = "reader", notify: bool = False
) -> str:
    """Share a Drive file with one person. role: reader, commenter or writer.
    Sends Google's share email only if notify is true."""
    try:
        if role not in ("reader", "commenter", "writer"):
            return _ok(
                {"ok": False, "error": "role must be reader, commenter or writer"}
            )
        _svc("drive", "v3").permissions().create(
            fileId=file_id,
            body={"type": "user", "role": role, "emailAddress": email},
            sendNotificationEmail=notify,
        ).execute()
        return _ok({"ok": True, "shared_with": email, "role": role})
    except Exception as exc:
        return _err(exc)


@mcp.tool()
def drive_trash(file_id: str) -> str:
    """Move a Drive file to Trash (recoverable for 30 days). Never deletes forever."""
    try:
        _svc("drive", "v3").files().update(
            fileId=file_id, body={"trashed": True}
        ).execute()
        return _ok({"ok": True, "id": file_id, "note": "Moved to Drive Trash."})
    except Exception as exc:
        return _err(exc)


# ───────────────────────────────────────────── more Docs / Sheets tools ──


@mcp.tool()
def docs_replace_text(
    doc_id: str, find: str, replace_with: str, match_case: bool = True
) -> str:
    """Find and replace text everywhere in a Google Doc."""
    try:
        res = (
            _svc("docs", "v1")
            .documents()
            .batchUpdate(
                documentId=doc_id,
                body={
                    "requests": [
                        {
                            "replaceAllText": {
                                "containsText": {"text": find, "matchCase": match_case},
                                "replaceText": replace_with,
                            }
                        }
                    ]
                },
            )
            .execute()
        )
        n = (
            res.get("replies", [{}])[0]
            .get("replaceAllText", {})
            .get("occurrencesChanged", 0)
        )
        return _ok({"ok": True, "changed": n})
    except Exception as exc:
        return _err(exc)


@mcp.tool()
def sheets_create(title: str, rows: list[list[str]] | None = None) -> str:
    """Create a new Google Sheet, optionally filled with rows (first row = headers)."""
    try:
        s = _svc("sheets", "v4")
        sheet = (
            s.spreadsheets()
            .create(
                body={"properties": {"title": title}},
                fields="spreadsheetId,spreadsheetUrl",
            )
            .execute()
        )
        if rows:
            s.spreadsheets().values().update(
                spreadsheetId=sheet["spreadsheetId"],
                range="A1",
                valueInputOption="USER_ENTERED",
                body={"values": rows},
            ).execute()
        return _ok(
            {"ok": True, "id": sheet["spreadsheetId"], "link": sheet["spreadsheetUrl"]}
        )
    except Exception as exc:
        return _err(exc)


@mcp.tool()
def sheets_write(sheet_id: str, cell_range: str, rows: list[list[str]]) -> str:
    """Write values into cells, replacing what's there, e.g. cell_range='Sheet1!B2'."""
    try:
        res = (
            _svc("sheets", "v4")
            .spreadsheets()
            .values()
            .update(
                spreadsheetId=sheet_id,
                range=cell_range,
                valueInputOption="USER_ENTERED",
                body={"values": rows},
            )
            .execute()
        )
        return _ok({"ok": True, "updated": res.get("updatedRange")})
    except Exception as exc:
        return _err(exc)


# ────────────────────────────────────────────────────────────── Slides ──


def _slides_text(pres: dict) -> list[dict]:
    out = []
    for i, slide in enumerate(pres.get("slides", []), 1):
        bits = []
        for el in slide.get("pageElements", []):
            for te in el.get("shape", {}).get("text", {}).get("textElements", []):
                t = te.get("textRun", {}).get("content", "")
                if t.strip():
                    bits.append(t.strip())
        out.append({"number": i, "id": slide.get("objectId"), "text": " | ".join(bits)})
    return out


@mcp.tool()
def slides_create(title: str) -> str:
    """Create a new Google Slides deck. Returns its id and link."""
    try:
        p = _svc("slides", "v1").presentations().create(body={"title": title}).execute()
        pid = p["presentationId"]
        return _ok(
            {
                "ok": True,
                "id": pid,
                "link": f"https://docs.google.com/presentation/d/{pid}/edit",
            }
        )
    except Exception as exc:
        return _err(exc)


@mcp.tool()
def slides_read(presentation_id: str) -> str:
    """Read every slide's text in a Google Slides deck."""
    try:
        p = (
            _svc("slides", "v1")
            .presentations()
            .get(presentationId=presentation_id)
            .execute()
        )
        return _ok({"ok": True, "title": p.get("title"), "slides": _slides_text(p)})
    except Exception as exc:
        return _err(exc)


@mcp.tool()
def slides_add_slide(presentation_id: str, title: str, body: str = "") -> str:
    """Add a slide at the end with a title and body text (bullets: one per line)."""
    try:
        import uuid

        sl = _svc("slides", "v1")
        sid, tid, bid = (
            f"s{uuid.uuid4().hex[:12]}",
            f"t{uuid.uuid4().hex[:12]}",
            f"b{uuid.uuid4().hex[:12]}",
        )
        sl.presentations().batchUpdate(
            presentationId=presentation_id,
            body={
                "requests": [
                    {
                        "createSlide": {
                            "objectId": sid,
                            "slideLayoutReference": {
                                "predefinedLayout": "TITLE_AND_BODY"
                            },
                            "placeholderIdMappings": [
                                {
                                    "layoutPlaceholder": {"type": "TITLE"},
                                    "objectId": tid,
                                },
                                {
                                    "layoutPlaceholder": {"type": "BODY"},
                                    "objectId": bid,
                                },
                            ],
                        }
                    }
                ]
            },
        ).execute()
        reqs = [{"insertText": {"objectId": tid, "text": title}}]
        if body:
            reqs.append({"insertText": {"objectId": bid, "text": body}})
        sl.presentations().batchUpdate(
            presentationId=presentation_id, body={"requests": reqs}
        ).execute()
        return _ok({"ok": True, "slide_id": sid})
    except Exception as exc:
        return _err(exc)


@mcp.tool()
def slides_replace_text(presentation_id: str, find: str, replace_with: str) -> str:
    """Find and replace text on every slide of a deck."""
    try:
        res = (
            _svc("slides", "v1")
            .presentations()
            .batchUpdate(
                presentationId=presentation_id,
                body={
                    "requests": [
                        {
                            "replaceAllText": {
                                "containsText": {"text": find, "matchCase": True},
                                "replaceText": replace_with,
                            }
                        }
                    ]
                },
            )
            .execute()
        )
        n = (
            res.get("replies", [{}])[0]
            .get("replaceAllText", {})
            .get("occurrencesChanged", 0)
        )
        return _ok({"ok": True, "changed": n})
    except Exception as exc:
        return _err(exc)


# ─────────────────────────────────────────────────────────────── Forms ──


@mcp.tool()
def forms_create(title: str, questions: list[str] | None = None) -> str:
    """Create a Google Form with short-answer questions. Returns the edit link and
    the link to send to people."""
    try:
        f = _svc("forms", "v1")
        form = f.forms().create(body={"info": {"title": title}}).execute()
        fid = form["formId"]
        if questions:
            reqs = [
                {
                    "createItem": {
                        "item": {
                            "title": q,
                            "questionItem": {"question": {"textQuestion": {}}},
                        },
                        "location": {"index": i},
                    }
                }
                for i, q in enumerate(questions)
            ]
            f.forms().batchUpdate(formId=fid, body={"requests": reqs}).execute()
        return _ok(
            {
                "ok": True,
                "id": fid,
                "edit_link": f"https://docs.google.com/forms/d/{fid}/edit",
                "send_link": form.get("responderUri"),
            }
        )
    except Exception as exc:
        return _err(exc)


@mcp.tool()
def forms_responses(form_id: str) -> str:
    """Read the answers people sent to a Google Form."""
    try:
        f = _svc("forms", "v1")
        form = f.forms().get(formId=form_id).execute()
        titles = {
            it.get("questionItem", {}).get("question", {}).get("questionId"): it.get(
                "title"
            )
            for it in form.get("items", [])
            if it.get("questionItem")
        }
        res = f.forms().responses().list(formId=form_id).execute()
        out = []
        for r in res.get("responses", []):
            answers = {}
            for qid, a in r.get("answers", {}).items():
                vals = [
                    x.get("value") for x in a.get("textAnswers", {}).get("answers", [])
                ]
                answers[titles.get(qid, qid)] = ", ".join(v for v in vals if v)
            out.append({"when": r.get("lastSubmittedTime"), "answers": answers})
        return _ok(
            {
                "ok": True,
                "title": form.get("info", {}).get("title"),
                "count": len(out),
                "responses": out,
            }
        )
    except Exception as exc:
        return _err(exc)


# ─────────────────────────────────────────────────────────────── Tasks ──


@mcp.tool()
def tasks_list(list_id: str = "@default", include_done: bool = False) -> str:
    """List Google Tasks (the to-do list in Gmail/Calendar). Shows your task lists too."""
    try:
        t = _svc("tasks", "v1")
        lists = [
            {"id": l["id"], "name": l["title"]}
            for l in t.tasklists().list().execute().get("items", [])
        ]
        items = (
            t.tasks()
            .list(tasklist=list_id, showCompleted=include_done, maxResults=100)
            .execute()
            .get("items", [])
        )
        tasks = [
            {
                "id": x["id"],
                "title": x.get("title"),
                "due": x.get("due"),
                "notes": x.get("notes", ""),
                "done": x.get("status") == "completed",
            }
            for x in items
        ]
        return _ok({"ok": True, "lists": lists, "tasks": tasks})
    except Exception as exc:
        return _err(exc)


@mcp.tool()
def tasks_add(
    title: str, notes: str = "", due_date: str = "", list_id: str = "@default"
) -> str:
    """Add a Google Task. due_date like '2026-12-31'."""
    try:
        body: dict = {"title": title, "notes": notes}
        if due_date:
            body["due"] = f"{due_date}T00:00:00.000Z"
        x = _svc("tasks", "v1").tasks().insert(tasklist=list_id, body=body).execute()
        return _ok({"ok": True, "id": x["id"]})
    except Exception as exc:
        return _err(exc)


@mcp.tool()
def tasks_complete(task_id: str, list_id: str = "@default") -> str:
    """Mark a Google Task done."""
    try:
        _svc("tasks", "v1").tasks().patch(
            tasklist=list_id, task=task_id, body={"status": "completed"}
        ).execute()
        return _ok({"ok": True, "id": task_id})
    except Exception as exc:
        return _err(exc)


# ────────────────────────────────────────────────── Contacts / Keep ──


@mcp.tool()
def contacts_add(name: str, email: str = "", phone: str = "", note: str = "") -> str:
    """Add a new Google contact."""
    try:
        body: dict = {"names": [{"unstructuredName": name}]}
        if email:
            body["emailAddresses"] = [{"value": email}]
        if phone:
            body["phoneNumbers"] = [{"value": phone}]
        if note:
            body["biographies"] = [{"value": note}]
        p = _svc("people", "v1").people().createContact(body=body).execute()
        return _ok({"ok": True, "id": p.get("resourceName")})
    except Exception as exc:
        return _err(exc)


@mcp.tool()
def keep_notes(max_results: int = 20) -> str:
    """List Google Keep notes. Google only opens Keep to business (Workspace)
    accounts; on a personal Gmail account this returns Google's refusal."""
    try:
        res = (
            _svc("keep", "v1")
            .notes()
            .list(pageSize=_clamp(max_results, 1, 100))
            .execute()
        )
        notes = []
        for n in res.get("notes", []):
            body = n.get("body", {})
            text = body.get("text", {}).get("text", "")
            if not text and body.get("list"):
                text = "\n".join(
                    ("[x] " if i.get("checked") else "[ ] ")
                    + i.get("text", {}).get("text", "")
                    for i in body["list"].get("listItems", [])
                )
            notes.append(
                {"id": n.get("name"), "title": n.get("title", ""), "text": _cap(text)}
            )
        return _ok({"ok": True, "notes": notes})
    except Exception as exc:
        return _err(exc)


# ─────────────────────────────────────────────────── sign-in / status ──

# Everything this connector can use. A new sign-in asks for all of it at once.
FULL_SCOPES = [
    "https://www.googleapis.com/auth/gmail.modify",
    "https://www.googleapis.com/auth/gmail.readonly",
    "https://www.googleapis.com/auth/gmail.send",
    "https://www.googleapis.com/auth/calendar",
    "https://www.googleapis.com/auth/drive",
    "https://www.googleapis.com/auth/documents",
    "https://www.googleapis.com/auth/spreadsheets",
    "https://www.googleapis.com/auth/presentations",
    "https://www.googleapis.com/auth/forms.body",
    "https://www.googleapis.com/auth/forms.responses.readonly",
    "https://www.googleapis.com/auth/tasks",
    "https://www.googleapis.com/auth/contacts",
]
_PENDING = Path.home() / ".master_ai_mcp" / "oauth" / "google-workspace.pending.json"


def _client_secret() -> Path:
    return _token_path().with_name("google_client_secret.json")


@mcp.tool()
def google_signin_link() -> str:
    """Start a Google sign-in that covers every service here. Returns a link: open it,
    click Allow, then copy the address of the page it lands on (it may say 'can't be
    reached', that's fine) and give it to google_signin_finish."""
    try:
        from google_auth_oauthlib.flow import Flow

        flow = Flow.from_client_secrets_file(
            str(_client_secret()),
            scopes=FULL_SCOPES,
            redirect_uri="http://localhost",
            autogenerate_code_verifier=True,
        )
        url, state = flow.authorization_url(
            access_type="offline", prompt="consent", include_granted_scopes="true"
        )
        _PENDING.parent.mkdir(parents=True, exist_ok=True)
        _PENDING.write_text(
            json.dumps({"state": state, "code_verifier": flow.code_verifier})
        )
        os.chmod(_PENDING, 0o600)
        return _ok(
            {
                "ok": True,
                "open_this": url,
                "then": "Click Allow, copy the address bar of the page it lands on, and pass it to google_signin_finish.",
            }
        )
    except Exception as exc:
        return _err(exc)


@mcp.tool()
def google_signin_finish(pasted_address: str) -> str:
    """Finish the sign-in with the address copied after clicking Allow."""
    try:
        from urllib.parse import parse_qs, urlparse

        from google_auth_oauthlib.flow import Flow

        if not _PENDING.exists():
            return _ok(
                {
                    "ok": False,
                    "error": "No sign-in in progress. Run google_signin_link first.",
                }
            )
        pend = json.loads(_PENDING.read_text())
        q = parse_qs(urlparse(pasted_address.strip()).query)
        code = (q.get("code") or [pasted_address.strip()])[0]
        if q.get("state") and q["state"][0] != pend["state"]:
            return _ok(
                {
                    "ok": False,
                    "error": "That address is from a different sign-in. Run google_signin_link again.",
                }
            )
        os.environ.setdefault("OAUTHLIB_RELAX_TOKEN_SCOPE", "1")
        flow = Flow.from_client_secrets_file(
            str(_client_secret()),
            scopes=FULL_SCOPES,
            redirect_uri="http://localhost",
            state=pend["state"],
            code_verifier=pend["code_verifier"],
        )
        flow.fetch_token(code=code)
        data = json.loads(flow.credentials.to_json())
        path = _token_path()
        old = json.loads(path.read_text()) if path.exists() else {}
        if old.get("account"):
            data["account"] = old["account"]
        if path.exists():
            backup = path.with_suffix(".json.before-full-signin")
            if not backup.exists():
                backup.write_text(path.read_text())
                os.chmod(backup, 0o600)
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(data, indent=2))
        os.chmod(tmp, 0o600)
        tmp.replace(path)
        _PENDING.unlink(missing_ok=True)
        got = data.get("scopes") or []
        return _ok(
            {
                "ok": True,
                "signed_in": True,
                "missing": [s.rsplit("/", 1)[-1] for s in FULL_SCOPES if s not in got],
            }
        )
    except Exception as exc:
        return _err(exc)


@mcp.tool()
def google_status() -> str:
    """Check which Google services work right now with the current sign-in."""
    checks = {
        "gmail": lambda: _svc("gmail", "v1").users().getProfile(userId="me").execute(),
        "calendar": lambda: (
            _svc("calendar", "v3").calendarList().list(maxResults=1).execute()
        ),
        "drive": lambda: _svc("drive", "v3").files().list(pageSize=1).execute(),
        "docs": lambda: (
            _svc("drive", "v3")
            .files()
            .list(pageSize=1, q="mimeType='application/vnd.google-apps.document'")
            .execute()
        ),
        "sheets": lambda: (
            _svc("drive", "v3")
            .files()
            .list(pageSize=1, q="mimeType='application/vnd.google-apps.spreadsheet'")
            .execute()
        ),
        "slides": lambda: (
            _svc("slides", "v1").presentations().get(presentationId="none").execute()
        ),
        "forms": lambda: _svc("forms", "v1").forms().get(formId="none").execute(),
        "tasks": lambda: _svc("tasks", "v1").tasklists().list(maxResults=1).execute(),
        "contacts": lambda: (
            _svc("people", "v1")
            .people()
            .connections()
            .list(resourceName="people/me", pageSize=1, personFields="names")
            .execute()
        ),
        "keep": lambda: _svc("keep", "v1").notes().list(pageSize=1).execute(),
    }
    out = {}
    for name, call in checks.items():
        try:
            call()
            out[name] = "works"
        except Exception as exc:
            msg = str(exc)
            code = getattr(getattr(exc, "resp", None), "status", None)
            if code == 404:  # the dummy id isn't found => the service itself answered
                out[name] = "works"
            elif "insufficient" in msg.lower() or "scope" in msg.lower():
                out[name] = "needs the new sign-in (google_signin_link)"
            elif "has not been used" in msg or "is disabled" in msg:
                out[name] = "turned off in the Google Cloud project: enable this API"
            else:
                out[name] = f"error {code}: {msg[:140]}"
    return _ok({"ok": True, "services": out})


if __name__ == "__main__":
    mcp.run()
