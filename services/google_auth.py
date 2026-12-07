import json
import os
import pickle
from google_auth_oauthlib.flow import InstalledAppFlow
from google.auth.transport.requests import Request

SCOPES = [
    "https://www.googleapis.com/auth/calendar",
    "https://www.googleapis.com/auth/drive.file",
    "https://www.googleapis.com/auth/gmail.modify",
    "https://www.googleapis.com/auth/tasks",
]

from utils.paths import app_data_path

TOKEN_PATH = str(app_data_path("services/token.pickle"))
CREDENTIALS_PATH = str(app_data_path("services/credentials.json"))
ACCOUNT_CACHE_PATH = str(app_data_path("services/google_account.json"))
_cached_creds = None


class GoogleAuthError(RuntimeError):
    """Raised when Google Workspace credentials are missing, expired, or not signed in."""


def _load_account_cache() -> dict:
    if os.path.exists(ACCOUNT_CACHE_PATH):
        try:
            with open(ACCOUNT_CACHE_PATH, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return {}


def _save_account_cache(info: dict):
    try:
        os.makedirs(os.path.dirname(ACCOUNT_CACHE_PATH), exist_ok=True)
        with open(ACCOUNT_CACHE_PATH, "w", encoding="utf-8") as f:
            json.dump(info, f, indent=2)
    except Exception:
        pass


def _fetch_account_info(creds) -> dict:
    info = _load_account_cache()
    if info.get("email") and info.get("name"):
        return info

    email = info.get("email", "")
    name = info.get("name", "")

    try:
        from googleapiclient.discovery import build

        if not name or not email:
            try:
                drive = build("drive", "v3", credentials=creds)
                about = drive.about().get(fields="user(displayName,emailAddress)").execute()
                user_info = about.get("user", {})
                name = user_info.get("displayName") or name
                email = user_info.get("emailAddress") or email
            except Exception:
                pass

        if not email:
            try:
                gmail = build("gmail", "v1", credentials=creds)
                profile = gmail.users().getProfile(userId="me").execute()
                email = profile.get("emailAddress", "") or email
            except Exception:
                pass
    except Exception:
        pass

    if email and not name:
        name = email.split("@")[0]

    given_name = name.split()[0] if name else ""
    if email or name:
        info = {"email": email, "name": name, "given_name": given_name}
        _save_account_cache(info)
    return info


def _load_token_file():
    if not os.path.exists(TOKEN_PATH):
        return None
    try:
        with open(TOKEN_PATH, "rb") as token:
            return pickle.load(token)
    except Exception:
        return None


def _save_token_file(creds):
    os.makedirs(os.path.dirname(TOKEN_PATH), exist_ok=True)
    with open(TOKEN_PATH, "wb") as token:
        pickle.dump(creds, token)


def get_credentials(interactive: bool = False):
    """
    Return valid Google OAuth2 credentials.
    When interactive=False (default for tool/background calls), raises GoogleAuthError
    with a clear, actionable message instead of blocking on a browser OAuth flow.
    """
    global _cached_creds
    if _cached_creds is not None and _cached_creds.valid:
        return _cached_creds

    creds = _load_token_file()

    if creds and creds.valid:
        _cached_creds = creds
        return creds

    if creds and creds.expired and creds.refresh_token:
        try:
            creds.refresh(Request())
            _save_token_file(creds)
            _cached_creds = creds
            return creds
        except Exception as e:
            _cached_creds = None
            if not interactive:
                raise GoogleAuthError(
                    f"Google session expired or was revoked ({e}). "
                    "Please open Settings -> Google Account and click 'Reconnect'."
                ) from e

    if not interactive:
        if not os.path.exists(CREDENTIALS_PATH):
            raise GoogleAuthError(
                f"Google OAuth client secrets file is missing ({CREDENTIALS_PATH}). "
                "Add credentials.json and sign in via Settings -> Google Account."
            )
        raise GoogleAuthError(
            "Google Workspace is not connected. "
            "Open Settings -> Google Account and click 'Sign in with Google'."
        )

    if not os.path.exists(CREDENTIALS_PATH):
        raise GoogleAuthError(
            f"Missing {CREDENTIALS_PATH}. Download your OAuth 2.0 Desktop Client JSON "
            "from Google Cloud Console and save it as services/credentials.json."
        )

    try:
        flow = InstalledAppFlow.from_client_secrets_file(CREDENTIALS_PATH, SCOPES)
        creds = flow.run_local_server(port=0, timeout_seconds=120)
        _save_token_file(creds)
        _cached_creds = creds
        _fetch_account_info(creds)
        return creds
    except Exception as e:
        raise GoogleAuthError(f"Google sign-in failed: {e}") from e


def is_connected() -> bool:
    """Non-interactive check for whether a valid or refreshable Google session exists."""
    try:
        get_credentials(interactive=False)
        return True
    except GoogleAuthError:
        return False
    except Exception:
        return False


def get_auth_status() -> dict:
    """Return structured status for the Settings UI and diagnostics."""
    creds_present = os.path.exists(CREDENTIALS_PATH)
    try:
        creds = get_credentials(interactive=False)
        info = _fetch_account_info(creds)
        return {
            "connected": True,
            "email": info.get("email", ""),
            "name": info.get("name", "Connected"),
            "given_name": info.get("given_name", ""),
            "credentials_present": creds_present,
            "error": "",
        }
    except GoogleAuthError as e:
        return {
            "connected": False,
            "email": "",
            "name": "",
            "credentials_present": creds_present,
            "error": str(e),
        }
    except Exception as e:
        return {
            "connected": False,
            "email": "",
            "name": "",
            "credentials_present": creds_present,
            "error": str(e),
        }


def sign_in_interactive() -> dict:
    """Run the browser OAuth flow and return updated auth status."""
    try:
        get_credentials(interactive=True)
        return get_auth_status()
    except GoogleAuthError as e:
        return {
            "connected": False,
            "email": "",
            "name": "",
            "credentials_present": os.path.exists(CREDENTIALS_PATH),
            "error": str(e),
        }


def sign_out() -> dict:
    """Clear cached credentials, token.pickle, and cached account info."""
    global _cached_creds
    _cached_creds = None
    for path in (TOKEN_PATH, ACCOUNT_CACHE_PATH):
        if os.path.exists(path):
            try:
                os.remove(path)
            except Exception:
                pass
    return {
        "connected": False,
        "email": "",
        "name": "",
        "credentials_present": os.path.exists(CREDENTIALS_PATH),
        "error": "Signed out.",
    }


def sync_google_profile_to_memory(memory_store, status: dict = None, overwrite: bool = False) -> dict:
    """
    Populate user profile fields (name, email, and nickname if unset) from a
    connected Google account. Returns the updated profile dict.
    """
    if memory_store is None:
        return {}
    status = status or get_auth_status()
    if not status.get("connected"):
        return memory_store.get_profile()

    current = memory_store.get_profile()
    updates = {}

    g_name = (status.get("name") or "").strip()
    g_email = (status.get("email") or "").strip()
    g_given = (status.get("given_name") or (g_name.split()[0] if g_name else "")).strip()

    if g_name and (overwrite or not current.get("name")):
        updates["name"] = g_name
    if g_email and (overwrite or not current.get("email")):
        updates["email"] = g_email
    if g_given and not current.get("nickname"):
        updates["nickname"] = g_given

    if updates:
        memory_store.update_profile(updates)
    return memory_store.get_profile()
