import io
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import webbrowser

from .settings import Config
from .sources import Snapshot, atomic_write, read_snapshot


class Drive:
    def __init__(self, config: Config, *, interactive: bool = False, pick_folders: bool = False):
        if pick_folders and (not interactive or config.scope != "https://www.googleapis.com/auth/drive.file"):
            raise ValueError("Folder selection requires interactive auth with only drive.file scope")
        try:
            from google.auth.exceptions import RefreshError
            from google.auth.transport.requests import Request
            from google.oauth2.credentials import Credentials
            from google_auth_httplib2 import AuthorizedHttp
            from google_auth_oauthlib.flow import InstalledAppFlow
            from googleapiclient.discovery import build
            from googleapiclient.http import build_http
        except ImportError:
            raise RuntimeError("Install self_study_agent/requirements.txt before using Drive") from None
        self.config = config
        credentials = None
        if config.token.exists() and not interactive:
            try:
                credentials = Credentials.from_authorized_user_file(str(config.token))
            except (ValueError, KeyError):
                raise RuntimeError("Invalid saved OAuth token; run auth again") from None
            if not credentials.has_scopes([config.scope]):
                raise RuntimeError("OAuth scope changed; run auth again")
        if interactive:
            try:
                client = json.loads(config.credentials.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                raise RuntimeError("Save the downloaded Desktop OAuth client JSON at drive.credentials") from None
            if "installed" not in client:
                raise RuntimeError("This CLI requires a Desktop app OAuth client")
            flow = InstalledAppFlow.from_client_config(client, scopes=[config.scope])
            picker = ({"trigger_onepick": "true", "allow_folder_selection": "true",
                       "allow_multiple": "true", "mimetypes": "application/vnd.google-apps.folder"}
                      if pick_folders else {})
            try:
                webbrowser.get()
                open_browser = True
            except webbrowser.Error:
                open_browser = False
            credentials = flow.run_local_server(port=0, open_browser=open_browser,
                                                access_type="offline", prompt="consent", **picker)
        elif credentials and not credentials.valid and credentials.refresh_token:
            try:
                credentials.refresh(Request())
            except RefreshError:
                raise RuntimeError("OAuth refresh failed; run auth again (Testing tokens expire after 7 days)") from None
        if not credentials or not credentials.valid:
            raise RuntimeError("No valid OAuth token; run auth interactively on this PC")
        atomic_write(config.token, credentials.to_json().encode())
        http = build_http()
        http.timeout = 60
        self.service = build("drive", "v3", http=AuthorizedHttp(credentials, http=http),
                             cache_discovery=False)

    def folder(self, *, writable: bool = False) -> dict:
        folder_id = self.config.folder_id
        if not re.fullmatch(r"[A-Za-z0-9_-]+", folder_id):
            raise ValueError("Set drive.folder_id to the target folder ID")
        folder = self.service.files().get(fileId=folder_id, supportsAllDrives=True,
                                          fields="id,name,parents,mimeType,trashed,capabilities(canAddChildren)").execute(num_retries=3)
        if folder.get("trashed") or folder["mimeType"] != "application/vnd.google-apps.folder":
            raise ValueError("drive.folder_id must name an accessible, non-trashed folder")
        if writable and not folder.get("capabilities", {}).get("canAddChildren"):
            raise ValueError("The authenticated account cannot upload into this folder")
        return folder

    def create_folder(self, name: str) -> str:
        return self.service.files().create(
            body={"name": name, "mimeType": "application/vnd.google-apps.folder"}, fields="id"
        ).execute(num_retries=0)["id"]

    def push(self) -> dict:
        from googleapiclient.errors import HttpError
        from googleapiclient.http import MediaFileUpload

        self.folder(writable=True)
        report = {"uploaded": 0, "already_uploaded": 0, "errors": []}
        self.config.state.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(self.config.state / "transfers.sqlite3") as db:
            db.execute("CREATE TABLE IF NOT EXISTS uploads (folder TEXT, snapshot TEXT, remote_id TEXT, done INTEGER, PRIMARY KEY(folder,snapshot))")
            for path in sorted((self.config.state / "outbox").rglob("*.json")):
                try:
                    snapshot = read_snapshot(path, self.config.max_bytes)
                    key = (self.config.folder_id, snapshot.id)
                    saved = db.execute("SELECT remote_id,done FROM uploads WHERE folder=? AND snapshot=?", key).fetchone()
                    if saved and saved[1]:
                        report["already_uploaded"] += 1
                        continue
                    if saved:
                        remote_id = saved[0]
                    else:
                        remote_id = self.service.files().generateIds(count=1, space="drive", type="files").execute(num_retries=3)["ids"][0]
                        db.execute("INSERT INTO uploads VALUES (?,?,?,0)", (*key, remote_id))
                        db.commit()  # Persist the remote ID before a possibly ambiguous upload.
                    try:
                        self.service.files().create(
                            body={"id": remote_id, "name": snapshot.id + ".json",
                                  "parents": [self.config.folder_id],
                                  "properties": {"ai_log_schema": "1", "snapshot": snapshot.id}},
                            media_body=MediaFileUpload(str(path), mimetype="application/json",
                                                       chunksize=8 * 1024 * 1024, resumable=True),
                            fields="id", supportsAllDrives=True,
                        ).execute(num_retries=3)
                    except HttpError as error:
                        if error.resp.status != 409:
                            raise
                        existing = self.service.files().get(fileId=remote_id,
                            fields="properties,parents,trashed,md5Checksum", supportsAllDrives=True).execute(num_retries=3)
                        if (existing.get("trashed") or self.config.folder_id not in existing.get("parents", [])
                                or existing.get("properties", {}).get("snapshot") != snapshot.id
                                or existing.get("md5Checksum") != hashlib.md5(path.read_bytes(), usedforsecurity=False).hexdigest()):
                            raise ValueError("Existing remote ID does not match the pending snapshot") from None
                    db.execute("UPDATE uploads SET done=1 WHERE folder=? AND snapshot=?", key)
                    db.commit()
                    report["uploaded"] += 1
                except Exception as error:
                    report["errors"].append(f"{path.stem}: {type(error).__name__}")
        return report

    def pull(self, *, snapshot_id: str | None = None) -> dict:
        from googleapiclient.http import MediaIoBaseDownload

        if snapshot_id is not None and not re.fullmatch(r"[0-9a-f]{64}", snapshot_id):
            raise ValueError("Invalid requested snapshot ID")
        self.folder()
        report = {"downloaded": 0, "already_downloaded": 0, "errors": []}
        max_wire = self.config.max_bytes * 4 // 3 + 16384
        archive = self.config.state / "archive"
        known = {p.stem for p in archive.rglob("*.json")}
        page_token = None
        query = f"'{self.config.folder_id}' in parents and trashed = false and properties has {{ key='ai_log_schema' and value='1' }}"
        if snapshot_id is not None:
            query += f" and properties has {{ key='snapshot' and value='{snapshot_id}' }}"
        while True:
            page = self.service.files().list(
                q=query,
                spaces="drive", fields="nextPageToken,files(id,name,size,properties)",
                pageSize=1000, pageToken=page_token, supportsAllDrives=True, includeItemsFromAllDrives=True,
            ).execute(num_retries=3)
            for entry in page.get("files", []):
                try:
                    expected = entry.get("properties", {}).get("snapshot", "")
                    if not re.fullmatch(r"[0-9a-f]{64}", expected):
                        raise ValueError("Invalid snapshot property")
                    if expected in known:
                        report["already_downloaded"] += 1
                        continue
                    if int(entry.get("size", max_wire + 1)) > max_wire:
                        raise ValueError("Remote snapshot exceeds max_file_mb")
                    content = io.BytesIO()
                    downloader = MediaIoBaseDownload(content, self.service.files().get_media(
                        fileId=entry["id"], supportsAllDrives=True), chunksize=1024 * 1024)
                    done = False
                    while not done:
                        _, done = downloader.next_chunk(num_retries=3)
                        if content.tell() > max_wire:
                            raise ValueError("Remote snapshot exceeds size limit while downloading")
                    snapshot = Snapshot.decode(content.getvalue(), self.config.max_bytes)
                    if snapshot.id != expected:
                        raise ValueError("Downloaded snapshot does not match Drive metadata")
                    snapshot.save(archive)
                    known.add(snapshot.id)
                    report["downloaded"] += 1
                except Exception as error:
                    report["errors"].append(f"Drive file {entry['id']}: {type(error).__name__}")
            page_token = page.get("nextPageToken")
            if not page_token:
                break
        return report


def local_exchange(config: Config, directory: Path, *, upload: bool) -> dict:
    """Exercise the same immutable wire format without Google or credentials."""
    source, destination = ((config.state / "outbox", directory) if upload
                           else (directory, config.state / "archive"))
    report = {"copied": 0, "unchanged": 0, "errors": []}
    for path in sorted(source.rglob("*.json")):
        try:
            snapshot = read_snapshot(path, config.max_bytes)
            target = destination / snapshot.device / snapshot.kind / (snapshot.id + ".json")
            existed = target.exists()
            snapshot.save(destination)
            report["unchanged" if existed else "copied"] += 1
        except Exception as error:
            report["errors"].append(f"{path.name}: {type(error).__name__}")
    return report
