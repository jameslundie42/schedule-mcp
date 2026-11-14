"""Google OAuth2 authentication for Calendar API access.

Two entry points, deliberately separated:

``get_google_credentials`` runs inside tool calls. It loads a saved token and
refreshes it, and it never opens a browser. When it cannot produce working
credentials it raises ``GoogleAuthError`` with text naming the command that
fixes it.

``run_auth_flow`` runs the interactive consent flow, and is reachable only from
``schedule-mcp auth``. The server speaks MCP over stdio; a browser window
opened from inside a tool call is a prompt nobody is watching, on a transport
with no way to say so.
"""

import os
import sys
from pathlib import Path
from typing import Optional

from google.auth.exceptions import RefreshError
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

# Scopes required for Google Calendar read/write
SCOPES = ["https://www.googleapis.com/auth/calendar"]

# Named in every error this module raises, because it is always the fix.
AUTH_COMMAND = "schedule-mcp auth"


def auth_command(label: Optional[str] = None) -> str:
    """The command that signs ``label`` in; the bare form for the default account."""
    if label is None or label == default_account_label():
        return AUTH_COMMAND
    return f"{AUTH_COMMAND} {label}"


class GoogleAuthError(RuntimeError):
    """Google credentials are missing, unusable, or can no longer be refreshed.

    The message is written to be read by whoever hit it, through whatever tool
    response it surfaces in, and always names ``AUTH_COMMAND``.
    """


def _resolve_path(path_str: str) -> Path:
    """Expand ~ and resolve the path."""
    return Path(path_str).expanduser().resolve()


def _is_default(label: Optional[str]) -> bool:
    return label is None or label == default_account_label()


def default_account_label() -> str:
    """The first configured Google account. It keeps the unsuffixed variables."""
    accounts = [a.strip() for a in os.environ.get("GOOGLE_ACCOUNTS", "google").split(",")
                if a.strip()]
    return accounts[0] if accounts else "google"


def _suffix(label: str) -> str:
    return "".join(ch if ch.isalnum() else "_" for ch in label).upper()


def token_path(label: Optional[str] = None) -> Path:
    """The token file for one Google account.

    The first account in ``GOOGLE_ACCOUNTS`` reads ``GOOGLE_TOKEN_FILE``, as a
    single-account install always has. Any other reads
    ``GOOGLE_TOKEN_FILE_<LABEL>``, defaulting to a file named after the label,
    so adding an account never overwrites the first one's token.
    """
    if _is_default(label):
        return _resolve_path(
            os.environ.get("GOOGLE_TOKEN_FILE", "~/.schedule_mcp/google_token.json")
        )
    return _resolve_path(
        os.environ.get(
            f"GOOGLE_TOKEN_FILE_{_suffix(label)}",
            f"~/.schedule_mcp/google_token_{label}.json",
        )
    )


def credentials_path() -> Path:
    return _resolve_path(
        os.environ.get(
            "GOOGLE_CREDENTIALS_FILE", "~/.schedule_mcp/google_credentials.json"
        )
    )


def _save(creds: Credentials, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(creds.to_json())


def get_google_credentials(label: Optional[str] = None) -> Credentials:
    """
    Load the saved Google OAuth2 credentials, refreshing them if they expired.

    Never opens a browser and never runs the consent flow: this is called from
    tool bodies, where neither can be answered. Sign in with ``schedule-mcp
    auth`` instead.

    Returns:
        Valid Google OAuth2 Credentials object.

    Raises:
        GoogleAuthError: If no usable token exists or the refresh was refused.
    """
    path = token_path(label)
    command = auth_command(label)

    if not path.exists():
        raise GoogleAuthError(
            f"No Google token found at {path}. "
            f"Run `{command}` to sign in; it opens a browser once and saves "
            f"the token there."
        )

    try:
        creds = Credentials.from_authorized_user_file(str(path), SCOPES)
    except ValueError as e:
        raise GoogleAuthError(
            f"The Google token at {path} could not be read ({e}). "
            f"Run `{command}` to replace it."
        ) from e

    if creds.valid:
        return creds

    if not (creds.expired and creds.refresh_token):
        raise GoogleAuthError(
            f"The Google token at {path} is not valid and carries no refresh "
            f"token, so it cannot be renewed. Run `{command}` to sign in again."
        )

    try:
        creds.refresh(Request())
    except RefreshError as e:
        raise GoogleAuthError(
            f"Google refused to refresh the saved token ({e}). A refresh token "
            f"that has gone unused for six months is invalidated, and revoking "
            f"the app's access does the same immediately. "
            f"Run `{command}` to sign in again."
        ) from e

    _save(creds, path)
    return creds


def run_auth_flow(label: Optional[str] = None) -> Path:
    """
    Run the interactive OAuth consent flow and save the resulting token.

    Opens a browser window, so this belongs to the CLI and must never be
    reached from a tool call.

    Returns:
        The path the token was written to.

    Raises:
        GoogleAuthError: If the OAuth client secrets file is missing.
    """
    secrets = credentials_path()
    if not secrets.exists():
        raise GoogleAuthError(
            f"Google credentials file not found at {secrets}. "
            "Download it from Google Cloud Console, under APIs & Services > "
            "Credentials, as an OAuth 2.0 Client ID of type Desktop app, and "
            "save it there (or point GOOGLE_CREDENTIALS_FILE somewhere else)."
        )

    flow = InstalledAppFlow.from_client_secrets_file(str(secrets), SCOPES)
    creds = flow.run_local_server(port=0)

    path = token_path(label)
    _save(creds, path)
    return path


def signed_in_account(label: Optional[str] = None) -> Optional[str]:
    """The account the saved token belongs to, or None if it cannot be read.

    The primary calendar's ID *is* the account's email address, so this needs
    no scope beyond the calendar one already granted — no re-consent, no
    second credential path. It also round-trips the token through the file it
    was just written to, so a save that did not stick shows up here.
    """
    try:
        return (
            get_calendar_service(label)
            .calendars()
            .get(calendarId="primary")
            .execute()
            .get("id")
        )
    except (GoogleAuthError, HttpError, OSError):
        return None


def run_auth_command(label: Optional[str] = None) -> int:
    """Back ``schedule-mcp auth``. Returns the process exit code."""
    # There is one token file, so signing in as a second account replaces the
    # first rather than joining it. Say so, rather than letting the swap be
    # something you notice later from a half-empty week.
    replacing = token_path(label).exists()

    try:
        path = run_auth_flow(label)
    except GoogleAuthError as e:
        print(f"schedule-mcp auth: {e}", file=sys.stderr)
        return 1

    account = signed_in_account(label)
    who = f"as {account}" if account else "(account name unavailable)"

    if replacing:
        print(f"Signed in {who}, replacing the token that was at {path}.")
    else:
        print(f"Signed in {who}. Token saved to {path}.")

    if account is None:
        print(
            "The token was saved, but reading the account back failed. That "
            "usually means the Calendar API is disabled for this Google Cloud "
            "project, which would fail every tool call too — worth checking "
            "before you rely on it.",
            file=sys.stderr,
        )
    return 0


def get_calendar_service(label: Optional[str] = None):
    """
    Build and return an authenticated Google Calendar API service object.

    Returns:
        Google Calendar API Resource object ready for API calls.
    """
    creds = get_google_credentials(label)
    return build("calendar", "v3", credentials=creds)
