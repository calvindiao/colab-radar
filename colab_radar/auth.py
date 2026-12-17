"""Optional interactive desktop OAuth. Nothing in this module runs at import."""

from __future__ import annotations

import json
import logging
import os
import re
import secrets
import sys
from pathlib import Path

from .domain import Fault
from .store import data_root

SERVICE = "dev.colab-radar.oauth"
KEY = "desktop"
MANAGE = "https://www.googleapis.com/auth/colaboratory"
READ = MANAGE + ".readonly"
TOKEN_URL = "https://oauth2.googleapis.com/token"
AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"


def _vault():
    if sys.platform != "darwin":
        raise Fault("mac_required")
    try:
        from keyring.backends.macOS import Keyring

        return Keyring()
    except ImportError:
        raise Fault("google_extra_required") from None
    except Exception:
        raise Fault("keychain_unavailable") from None


def default_client() -> Path:
    return data_root() / "desktop-client.json"


def configured_client() -> Path:
    """Never implicitly trust a client supplied by a checkout or another user."""
    path = default_client()
    if path.is_symlink() or path.parent.is_symlink():
        raise Fault("unsafe_storage")
    if not path.exists():
        raise Fault("client_required")
    for entry, mask in ((path.parent, 0o022), (path, 0o077)):
        info = entry.stat()
        if info.st_uid != os.getuid() or info.st_mode & mask:
            raise Fault("unsafe_storage")
    if not path.is_file():
        raise Fault("invalid_client")
    return path


def _client(path: Path) -> dict:
    try:
        config = json.loads(path.expanduser().read_text(encoding="utf-8"))["installed"]
        client_id, secret = config["client_id"], config["client_secret"]
        if not re.fullmatch(r"[a-zA-Z0-9_-]+\.apps\.googleusercontent\.com", client_id):
            raise ValueError
        if not isinstance(secret, str) or not secret:
            raise ValueError
        # Never trust endpoints or redirect URLs supplied by a downloaded JSON file.
        return dict(client_id=client_id, client_secret=secret, auth_uri=AUTH_URL, token_uri=TOKEN_URL)
    except (ValueError, OSError, TypeError, KeyError):
        raise Fault("invalid_client") from None


def login(path: Path, manage: bool, quota_project: str | None) -> None:
    if quota_project and not re.fullmatch(r"[a-z][a-z0-9-]{4,28}[a-z0-9]", quota_project):
        raise Fault("invalid_project")
    client = _client(path)
    vault = _vault()
    scope = MANAGE if manage else READ
    try:
        from google_auth_oauthlib.flow import InstalledAppFlow
    except ImportError:
        raise Fault("google_extra_required") from None
    try:
        # The library generates OAuth state and a fresh S256 PKCE verifier.
        flow = InstalledAppFlow.from_client_config(
            {"installed": client}, scopes=[scope], autogenerate_code_verifier=True
        )
        flow.oauth2session.trust_env = False
        credentials = flow.run_local_server(
            host="127.0.0.1",
            port=0,
            authorization_prompt_message=None,
            success_message="Return to Colab Radar to check the result. You can close this tab.",
            timeout_seconds=180,
            access_type="offline",
            prompt="consent select_account",
        )
        granted = credentials.granted_scopes or credentials.scopes or []
        if set(granted) != {scope} or not credentials.refresh_token:
            raise Fault("scope_denied")
        record = {
            "binding": secrets.token_hex(16),
            "client_id": client["client_id"],
            "client_secret": client["client_secret"],
            "refresh_token": credentials.refresh_token,
            "scope": scope,
            "project": quota_project,
        }
    except Fault:
        raise
    except Exception:
        raise Fault("auth_failed") from None
    try:
        vault.set_password(SERVICE, KEY, json.dumps(record))
    except Exception:
        raise Fault("keychain_unavailable") from None


def logout() -> None:
    vault = _vault()
    try:
        if vault.get_password(SERVICE, KEY):
            vault.delete_password(SERVICE, KEY)
    except Exception:
        raise Fault("keychain_unavailable") from None


class GoogleSession:
    """The credentials never enter the task database, notification or event stream."""

    def __init__(self):
        vault = _vault()
        try:
            raw = vault.get_password(SERVICE, KEY)
        except Exception:
            raise Fault("keychain_unavailable") from None
        if not raw:
            raise Fault("login_required")
        try:
            data = json.loads(raw)
            if data["scope"] not in (READ, MANAGE) or not re.fullmatch("[a-f0-9]{32}", data["binding"]):
                raise ValueError
            self.manage = data["scope"] == MANAGE
            self.binding = data["binding"]
            self.project = data.get("project")
            from google.oauth2.credentials import Credentials

            self._credentials = Credentials(
                token=None,
                refresh_token=data["refresh_token"],
                token_uri=TOKEN_URL,
                client_id=data["client_id"],
                client_secret=data["client_secret"],
                scopes=[data["scope"]],
            )
        except ImportError:
            raise Fault("google_extra_required") from None
        except Exception:
            raise Fault("keychain_unavailable") from None

    def headers(self):
        if not self._credentials.valid:
            try:
                from google.auth.transport.requests import Request
                from requests import Session

                with Session() as session:
                    session.trust_env = False
                    self._credentials.refresh(Request(session=session))
            except Exception:
                raise Fault("reauth_required") from None
        result = {"Authorization": "Bearer " + self._credentials.token}
        if self.project:
            result["X-Goog-User-Project"] = self.project
        return result


def quiet_oauth_logs():
    # OAuth callback query strings and refresh failures can contain credentials.
    for name in ("google", "google_auth_oauthlib", "oauthlib", "requests_oauthlib", "urllib3"):
        logging.getLogger(name).setLevel(logging.CRITICAL + 1)
