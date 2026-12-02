import io
import os

from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload, MediaIoBaseDownload
from services.google_auth import get_credentials


class GoogleDriveService:

    def __init__(self):
        creds = get_credentials()
        self.service = build("drive", "v3", credentials=creds)

    @staticmethod
    def _resolve_local_path(file_path: str):
        if os.path.exists(file_path):
            return file_path
        candidates = [
            os.path.join(os.path.expanduser("~"), "Desktop", file_path),
            os.path.join(os.path.expanduser("~"), "Documents", file_path),
            os.path.join(os.path.expanduser("~"), "Downloads", file_path),
        ]
        for path in candidates:
            if os.path.exists(path):
                return path
        return None

    def upload_file(self, file_path: str):
        resolved = self._resolve_local_path(file_path)
        if not resolved:
            return f"Could not find local file '{file_path}' to upload."

        file_metadata = {"name": os.path.basename(resolved)}
        media = MediaFileUpload(resolved, resumable=True)

        self.service.files().create(
            body=file_metadata,
            media_body=media,
            fields="id"
        ).execute()

        return f"Uploaded '{os.path.basename(resolved)}' to Google Drive."

    def search_files(self, query: str, max_results: int = 10):
        try:
            safe_q = query.replace("'", "\\'")
            results = self.service.files().list(
                q=f"name contains '{safe_q}' and trashed = false",
                pageSize=int(max_results),
                fields="files(id, name, mimeType)",
            ).execute()
            files = results.get("files", [])
            if not files:
                return f"No Drive files matching '{query}'."
            return "Drive files:\n" + "\n".join(f"- {f['name']} (id: {f['id']})" for f in files)
        except Exception as e:
            return f"Failed to search Drive: {str(e)}"

    def download_file(self, file_name: str, destination_dir: str = ""):
        try:
            safe_name = file_name.replace("'", "\\'")
            results = self.service.files().list(
                q=f"name contains '{safe_name}' and trashed = false",
                pageSize=1,
                fields="files(id, name)",
            ).execute()
            files = results.get("files", [])
            if not files:
                return f"No Drive file matching '{file_name}' found."

            target = files[0]
            dest_dir = destination_dir or os.path.join(os.path.expanduser("~"), "Downloads")
            os.makedirs(dest_dir, exist_ok=True)
            dest_path = os.path.join(dest_dir, target["name"])

            request = self.service.files().get_media(fileId=target["id"])
            with io.FileIO(dest_path, "wb") as fh:
                downloader = MediaIoBaseDownload(fh, request)
                done = False
                while not done:
                    _, done = downloader.next_chunk()

            return f"Downloaded '{target['name']}' to {dest_path}."
        except Exception as e:
            return f"Failed to download from Drive: {str(e)}"
