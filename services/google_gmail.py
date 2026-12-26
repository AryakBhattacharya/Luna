import base64
from email.mime.text import MIMEText

from googleapiclient.discovery import build
from services.google_auth import get_credentials
from utils.cache_manager import get_cache, make_cache_key
from utils.logger import get_logger

_log = get_logger("google.gmail")
_GMAIL_CACHE_TTL = 90


class GoogleGmailService:

    def __init__(self):
        creds = get_credentials()
        self.service = build("gmail", "v1", credentials=creds)

    def list_emails(self, query: str = "is:unread", max_results: int = 5) -> str:
        cache = get_cache()
        cache_key = make_cache_key("list_emails", query, int(max_results))
        cached = cache.get("google_gmail", cache_key)
        if isinstance(cached, str):
            return cached
        try:
            res = self.service.users().messages().list(
                userId="me",
                q=query,
                maxResults=int(max_results),
            ).execute()
            messages = res.get("messages", [])
            if not messages:
                out = f"No emails found for '{query}'."
                cache.set("google_gmail", cache_key, out, ttl_seconds=_GMAIL_CACHE_TTL)
                return out

            lines = []
            for m in messages:
                msg = self.service.users().messages().get(
                    userId="me",
                    id=m["id"],
                    format="metadata",
                    metadataHeaders=["From", "Subject"],
                ).execute()
                headers = {h["name"]: h["value"] for h in msg.get("payload", {}).get("headers", [])}
                lines.append(f"- {headers.get('Subject', '(No Subject)')} — from {headers.get('From', 'Unknown')}")
            out = "Emails:\n" + "\n".join(lines)
            cache.set("google_gmail", cache_key, out, ttl_seconds=_GMAIL_CACHE_TTL)
            return out
        except Exception as e:
            _log.warning("Failed to list emails: %s", e)
            return f"Failed to list emails: {str(e)}"

    def send_email(self, to: str, subject: str, body: str) -> str:
        try:
            message = MIMEText(body)
            message["to"] = to
            message["subject"] = subject
            raw = base64.urlsafe_b64encode(message.as_bytes()).decode("utf-8")
            self.service.users().messages().send(
                userId="me",
                body={"raw": raw},
            ).execute()
            get_cache().invalidate("google_gmail")
            return f"Email sent to {to} with subject '{subject}'."
        except Exception as e:
            _log.warning("Failed to send email: %s", e)
            return f"Failed to send email: {str(e)}"

    def create_draft(self, to: str, subject: str, body: str) -> str:
        try:
            message = MIMEText(body)
            message["to"] = to
            message["subject"] = subject
            raw = base64.urlsafe_b64encode(message.as_bytes()).decode("utf-8")
            self.service.users().drafts().create(
                userId="me",
                body={"message": {"raw": raw}},
            ).execute()
            get_cache().invalidate("google_gmail")
            return f"Draft created for {to} with subject '{subject}'."
        except Exception as e:
            _log.warning("Failed to create draft: %s", e)
            return f"Failed to create draft: {str(e)}"
