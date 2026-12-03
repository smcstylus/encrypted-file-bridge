# SMCstylus CRD Bridge – optional Google Drive gateway of the server.
#
# @author    Mihai Calin Simion <simion.mihai.calin@gmail.com> | https://smcstylus.com
# @copyright Copyright (c) 2026 Mihai Calin Simion
# @license   GPL-3.0-or-later, see the LICENSE file
# @link      https://github.com/smcstylus/encrypted-file-bridge
from __future__ import annotations

import json
import os
import shutil
import tempfile
from pathlib import Path

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError
from googleapiclient.http import MediaFileUpload


SCOPE = "https://www.googleapis.com/auth/drive.file"
ROOT_NAME = "SMCstylus CRD Bridge"


class DriveError(RuntimeError):
    pass


def _identifier(value: str) -> str:
    if not isinstance(value, str) or len(value) != 32 or any(character not in "0123456789abcdef" for character in value):
        raise DriveError("Invalid device identity for Drive operation")
    return value


class DriveGateway:
    """A server-local Google Drive folder using its owner's OAuth credentials."""

    def __init__(self, data_dir: Path) -> None:
        self.directory = Path(data_dir) / "google-drive"
        self.client_path = self.directory / "oauth-client.json"
        self.token_path = self.directory / "token.json"
        self.state_path = self.directory / "state.json"

    @property
    def configured(self) -> bool:
        return self.client_path.is_file()

    @property
    def connected(self) -> bool:
        return self.token_path.is_file()

    def status(self) -> dict:
        return {"configured": self.configured, "connected": self.connected}

    def configure(self, source: str | Path) -> None:
        source = Path(source)
        try:
            if not source.is_file() or source.stat().st_size > 128 * 1024:
                raise ValueError
            payload = json.loads(source.read_text(encoding="utf-8"))
            client = payload["installed"]
            if not isinstance(client, dict) or not all(isinstance(client.get(key), str) and client[key] for key in ("client_id", "client_secret", "auth_uri", "token_uri")):
                raise ValueError
        except (OSError, UnicodeError, ValueError, TypeError, KeyError):
            raise DriveError("Choose the OAuth Desktop JSON downloaded from Google Cloud.") from None
        self.directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        self._copy_private(source, self.client_path)
        self.token_path.unlink(missing_ok=True)
        self.state_path.unlink(missing_ok=True)

    def authorize(self) -> None:
        if not self.configured:
            raise DriveError("Import an OAuth Desktop JSON first.")
        try:
            flow = InstalledAppFlow.from_client_secrets_file(str(self.client_path), [SCOPE])
            credentials = flow.run_local_server(host="127.0.0.1", port=0, open_browser=True)
            self._write_private_json(self.token_path, json.loads(credentials.to_json()))
            self._root(self._service())
        except (OSError, ValueError, HttpError) as error:
            raise DriveError("Google Drive sign-in did not complete. Check the browser approval and OAuth Desktop JSON, then retry.") from error

    def disconnect(self) -> None:
        self.token_path.unlink(missing_ok=True)
        self.state_path.unlink(missing_ok=True)

    def search(self, query: str = "") -> list[dict]:
        if not isinstance(query, str) or len(query) > 128 or any(ord(character) < 32 for character in query):
            raise DriveError("Drive search must fit 128 printable characters.")
        root_id = self._root(self._service())
        escaped = query.replace("\\", "\\\\").replace("'", "\\'")
        clauses = ["trashed = false", f"appProperties has {{ key='smc_root' and value='{root_id}' }}"]
        if escaped:
            clauses.append(f"name contains '{escaped}'")
        result = self._service().files().list(
            q=" and ".join(clauses), pageSize=200,
            fields="files(id,name,mimeType,size,appProperties,modifiedTime)", orderBy="folder,name",
        ).execute()
        return [self._record(item) for item in result.get("files", [])]

    def upload(self, source: str | Path, owner_id: str) -> dict:
        owner_id = _identifier(owner_id)
        source = Path(source)
        if source.is_symlink() or not (source.is_file() or source.is_dir()):
            raise DriveError("Drive upload accepts a regular file or directory.")
        root_id = self._root(self._service())
        try:
            return self._upload(source, root_id, root_id, owner_id)
        except (OSError, HttpError) as error:
            raise DriveError("Drive upload failed. Check the connection, available Drive space and file permissions.") from error

    def create_folder(self, name: str, owner_id: str) -> dict:
        owner_id = _identifier(owner_id)
        if not isinstance(name, str) or not (1 <= len(name.strip()) <= 128) or any(character in name for character in "/\\") or any(ord(character) < 32 for character in name):
            raise DriveError("Folder name must contain 1–128 printable characters without slashes.")
        root_id = self._root(self._service())
        try:
            created = self._service().files().create(body={
                "name": name.strip(), "mimeType": "application/vnd.google-apps.folder", "parents": [root_id],
                "appProperties": {"smc_root": root_id, "smc_owner": owner_id},
            }, fields="id,name,mimeType,appProperties,modifiedTime").execute()
            return self._record(created)
        except HttpError as error:
            raise DriveError("Could not create the Drive folder.") from error

    def delete(self, file_id: str, requester_id: str, *, server: bool = False) -> None:
        requester_id = _identifier(requester_id)
        if not isinstance(file_id, str) or not file_id or len(file_id) > 256:
            raise DriveError("Invalid Drive item")
        service = self._service()
        root_id = self._root(service)
        try:
            item = service.files().get(fileId=file_id, fields="id,appProperties").execute()
            properties = item.get("appProperties", {})
            if properties.get("smc_root") != root_id:
                raise DriveError("That item is outside this bridge's Drive folder.")
            if not server and properties.get("smc_owner") != requester_id:
                raise DriveError("Clients may delete only their own Drive uploads.")
            service.files().delete(fileId=file_id).execute()
        except HttpError as error:
            raise DriveError("Could not delete that Drive item.") from error

    def _service(self):
        if not self.connected:
            raise DriveError("Connect Google Drive on this server first.")
        try:
            credentials = Credentials.from_authorized_user_file(str(self.token_path), [SCOPE])
            if not credentials.valid:
                if not credentials.refresh_token:
                    raise DriveError("Google Drive sign-in expired. Connect it again.")
                credentials.refresh(Request())
                self._write_private_json(self.token_path, json.loads(credentials.to_json()))
            return build("drive", "v3", credentials=credentials, cache_discovery=False)
        except DriveError:
            raise
        except (OSError, ValueError) as error:
            raise DriveError("Google Drive sign-in is invalid. Connect it again.") from error

    def _root(self, service) -> str:
        state = self._read_state()
        root_id = state.get("root_id")
        if isinstance(root_id, str):
            try:
                item = service.files().get(fileId=root_id, fields="id,trashed").execute()
                if not item.get("trashed"):
                    return root_id
            except HttpError:
                pass
        result = service.files().create(body={"name": ROOT_NAME, "mimeType": "application/vnd.google-apps.folder"}, fields="id").execute()
        root_id = result["id"]
        self._write_private_json(self.state_path, {"root_id": root_id})
        return root_id

    def _upload(self, source: Path, parent_id: str, root_id: str, owner_id: str) -> dict:
        service = self._service()
        properties = {"smc_root": root_id, "smc_owner": owner_id}
        if source.is_dir():
            created = service.files().create(body={"name": source.name, "mimeType": "application/vnd.google-apps.folder", "parents": [parent_id], "appProperties": properties}, fields="id,name,mimeType,appProperties,modifiedTime").execute()
            for child in source.iterdir():
                if child.is_symlink():
                    raise DriveError("Drive uploads cannot include symbolic links.")
                self._upload(child, created["id"], root_id, owner_id)
            return self._record(created)
        media = MediaFileUpload(str(source), resumable=True)
        request = service.files().create(body={"name": source.name, "parents": [parent_id], "appProperties": properties}, media_body=media, fields="id,name,mimeType,size,appProperties,modifiedTime")
        response = None
        while response is None:
            _progress, response = request.next_chunk()
        return self._record(response)

    @staticmethod
    def _record(item: dict) -> dict:
        properties = item.get("appProperties", {})
        return {"id": item["id"], "name": item.get("name", "Unnamed"), "folder": item.get("mimeType") == "application/vnd.google-apps.folder", "size": int(item.get("size", 0) or 0), "owner": properties.get("smc_owner", ""), "modified": item.get("modifiedTime", "")}

    def _read_state(self) -> dict:
        try:
            payload = json.loads(self.state_path.read_text(encoding="utf-8"))
            return payload if isinstance(payload, dict) else {}
        except (OSError, UnicodeError, ValueError):
            return {}

    @staticmethod
    def _copy_private(source: Path, destination: Path) -> None:
        destination.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        descriptor, temporary_name = tempfile.mkstemp(prefix=f".{destination.name}.", dir=destination.parent)
        try:
            with os.fdopen(descriptor, "wb") as output, source.open("rb") as input_file:
                if os.name == "posix":
                    os.fchmod(output.fileno(), 0o600)
                shutil.copyfileobj(input_file, output)
                output.flush()
                os.fsync(output.fileno())
            os.replace(temporary_name, destination)
        finally:
            Path(temporary_name).unlink(missing_ok=True)

    @staticmethod
    def _write_private_json(destination: Path, payload: dict) -> None:
        destination.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        descriptor, temporary_name = tempfile.mkstemp(prefix=f".{destination.name}.", dir=destination.parent)
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as output:
                if os.name == "posix":
                    os.fchmod(output.fileno(), 0o600)
                json.dump(payload, output)
                output.flush()
                os.fsync(output.fileno())
            os.replace(temporary_name, destination)
        finally:
            Path(temporary_name).unlink(missing_ok=True)
