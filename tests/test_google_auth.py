"""Cover the two things defects #7 and #8 were about.

#7  A dead refresh token surfaced as a raw ``invalid_grant: Bad Request`` inside
    a tool response. It is the one error a personal server is guaranteed to hit
    eventually, and it got the least useful message available.

#8  Re-auth ran ``flow.run_local_server(port=0)`` from inside the credential
    path, so a token expiring mid-session tried to open a browser from a stdio
    MCP server -- a prompt nobody is watching, on a transport with no way to
    report it.

Nothing here reaches Google. The refresh is faked, and the assertions are about
which code path runs and what it says when it fails.
"""

import json

import pytest
from google.auth.exceptions import RefreshError

from schedule_mcp.auth import google_auth
from googleapiclient.errors import HttpError

from schedule_mcp.auth.google_auth import (
    AUTH_COMMAND,
    GoogleAuthError,
    get_google_credentials,
    run_auth_command,
    run_auth_flow,
    signed_in_account,
)


@pytest.fixture
def token_file(tmp_path, monkeypatch):
    """Point GOOGLE_TOKEN_FILE at a scratch path, and write a token on demand."""
    path = tmp_path / "google_token.json"
    monkeypatch.setenv("GOOGLE_TOKEN_FILE", str(path))

    def _write(**overrides):
        body = {
            "token": "stored-access-token",
            "refresh_token": "stored-refresh-token",
            "client_id": "client-id.apps.googleusercontent.com",
            "client_secret": "client-secret",
            "scopes": google_auth.SCOPES,
        }
        body.update(overrides)
        path.write_text(json.dumps(body))
        return path

    _write.path = path
    return _write


@pytest.fixture
def no_browser(monkeypatch):
    """Make any attempt to run the consent flow an obvious, loud failure."""

    class Detonate:
        @staticmethod
        def from_client_secrets_file(*args, **kwargs):
            raise AssertionError(
                "the consent flow was reached from the credential path"
            )

    monkeypatch.setattr(google_auth, "InstalledAppFlow", Detonate)


# ---------------------------------------------------------------------------
# Defect #8 -- the consent flow is not reachable from a tool call
# ---------------------------------------------------------------------------

def test_a_missing_token_does_not_open_a_browser(token_file, no_browser):
    """FIXES DEFECT #8. v1 fell through to run_local_server here."""
    with pytest.raises(GoogleAuthError) as raised:
        get_google_credentials()

    assert AUTH_COMMAND in str(raised.value)


def test_a_token_with_no_refresh_token_does_not_open_a_browser(
    token_file, no_browser, monkeypatch
):
    """FIXES DEFECT #8. The other branch v1 fell through on."""
    token_file(refresh_token=None)
    monkeypatch.setattr(
        google_auth.Credentials, "valid", property(lambda self: False)
    )

    with pytest.raises(GoogleAuthError) as raised:
        get_google_credentials()

    assert AUTH_COMMAND in str(raised.value)


def test_an_unreadable_token_is_reported_not_replaced(token_file, no_browser):
    token_file.path.write_text("{ this is not json")

    with pytest.raises(GoogleAuthError) as raised:
        get_google_credentials()

    assert AUTH_COMMAND in str(raised.value)


# ---------------------------------------------------------------------------
# Defect #7 -- a dead refresh token says what to do about it
# ---------------------------------------------------------------------------

def test_a_refused_refresh_names_the_reauth_command(
    token_file, no_browser, monkeypatch
):
    """FIXES DEFECT #7.

    This is the exact failure the server has been sitting in since 2026-02-17:
    Google returns invalid_grant because the refresh token went unused for six
    months. v1 surfaced that string alone.
    """
    token_file()
    monkeypatch.setattr(
        google_auth.Credentials, "valid", property(lambda self: False)
    )
    monkeypatch.setattr(
        google_auth.Credentials, "expired", property(lambda self: True)
    )

    def refuse(self, request):
        raise RefreshError("invalid_grant: Bad Request")

    monkeypatch.setattr(google_auth.Credentials, "refresh", refuse)

    with pytest.raises(GoogleAuthError) as raised:
        get_google_credentials()

    message = str(raised.value)
    assert AUTH_COMMAND in message
    assert "six months" in message
    # The underlying cause is kept, not swallowed.
    assert isinstance(raised.value.__cause__, RefreshError)


def test_a_successful_refresh_is_written_back(token_file, no_browser, monkeypatch):
    path = token_file()
    monkeypatch.setattr(
        google_auth.Credentials, "valid", property(lambda self: False)
    )
    monkeypatch.setattr(
        google_auth.Credentials, "expired", property(lambda self: True)
    )
    monkeypatch.setattr(
        google_auth.Credentials,
        "refresh",
        lambda self, request: setattr(self, "token", "refreshed-access-token"),
    )

    creds = get_google_credentials()

    assert creds.token == "refreshed-access-token"
    assert json.loads(path.read_text())["token"] == "refreshed-access-token"


def test_a_valid_token_is_used_as_is(token_file, no_browser, monkeypatch):
    token_file()
    monkeypatch.setattr(
        google_auth.Credentials, "valid", property(lambda self: True)
    )

    def refuse(self, request):
        raise AssertionError("a valid token should not be refreshed")

    monkeypatch.setattr(google_auth.Credentials, "refresh", refuse)

    assert get_google_credentials().token == "stored-access-token"


# ---------------------------------------------------------------------------
# The auth command itself
# ---------------------------------------------------------------------------

def test_the_auth_flow_reports_a_missing_client_secrets_file(tmp_path, monkeypatch):
    monkeypatch.setenv(
        "GOOGLE_CREDENTIALS_FILE", str(tmp_path / "google_credentials.json")
    )

    with pytest.raises(GoogleAuthError) as raised:
        run_auth_flow()

    assert "Google Cloud Console" in str(raised.value)


def test_the_auth_flow_saves_the_token_it_obtains(tmp_path, monkeypatch):
    secrets = tmp_path / "google_credentials.json"
    secrets.write_text("{}")
    token = tmp_path / "nested" / "google_token.json"
    monkeypatch.setenv("GOOGLE_CREDENTIALS_FILE", str(secrets))
    monkeypatch.setenv("GOOGLE_TOKEN_FILE", str(token))

    class FakeCreds:
        @staticmethod
        def to_json():
            return '{"token": "fresh"}'

    class FakeFlow:
        @staticmethod
        def from_client_secrets_file(path, scopes):
            assert scopes == google_auth.SCOPES
            return FakeFlow()

        @staticmethod
        def run_local_server(port):
            assert port == 0
            return FakeCreds()

    monkeypatch.setattr(google_auth, "InstalledAppFlow", FakeFlow)

    written = run_auth_flow()

    assert written == token.resolve()
    assert json.loads(token.read_text())["token"] == "fresh"


def test_the_auth_command_returns_nonzero_when_it_cannot_sign_in(
    tmp_path, monkeypatch, capsys
):
    monkeypatch.setenv(
        "GOOGLE_CREDENTIALS_FILE", str(tmp_path / "google_credentials.json")
    )

    assert run_auth_command() == 1
    assert "schedule-mcp auth:" in capsys.readouterr().err


# ---------------------------------------------------------------------------
# Which account did I just sign in as?
# ---------------------------------------------------------------------------
#
# There is one token file, so authenticating a second Google account replaces
# the first rather than joining it. Nothing warns about that, and the symptom
# is a week overview that quietly belongs to the wrong person -- so the command
# reports who it signed in as, and says when it replaced something.


class FakeCalendars:
    """Stand-in for the slice of the Calendar API ``signed_in_account`` uses."""

    def __init__(self, result):
        self._result = result

    def calendars(self):
        return self

    def get(self, calendarId):
        assert calendarId == "primary"
        return self

    def execute(self):
        if isinstance(self._result, Exception):
            raise self._result
        return self._result


def _service_returning(monkeypatch, result):
    monkeypatch.setattr(
        google_auth, "get_calendar_service", lambda label=None: FakeCalendars(result)
    )


def test_the_account_is_read_from_the_primary_calendar_id(monkeypatch):
    """The primary calendar's ID is the account's email, so no extra scope."""
    _service_returning(monkeypatch, {"id": "someone@example.com", "summary": "x"})

    assert signed_in_account() == "someone@example.com"


def test_an_unreadable_account_is_none_rather_than_an_exception(monkeypatch):
    """Auth already succeeded by this point; failing to name the account must
    not turn a saved token into a failed command."""
    _service_returning(monkeypatch, GoogleAuthError("no token"))

    assert signed_in_account() is None


def test_an_api_error_reading_the_account_is_also_none(monkeypatch):
    class Response:
        status = 403
        reason = "Calendar API has not been used"

    _service_returning(monkeypatch, HttpError(Response(), b"denied"))

    assert signed_in_account() is None


def test_the_auth_command_names_the_account(tmp_path, monkeypatch, capsys):
    _install_fake_flow(tmp_path, monkeypatch)
    _service_returning(monkeypatch, {"id": "someone@example.com"})

    assert run_auth_command() == 0
    assert "Signed in as someone@example.com" in capsys.readouterr().out


def test_the_auth_command_says_when_it_replaced_a_token(
    tmp_path, monkeypatch, capsys
):
    token = _install_fake_flow(tmp_path, monkeypatch)
    token.write_text('{"token": "the one being replaced"}')
    _service_returning(monkeypatch, {"id": "someone@example.com"})

    run_auth_command()

    assert "replacing the token" in capsys.readouterr().out


def test_a_first_sign_in_does_not_claim_to_have_replaced_anything(
    tmp_path, monkeypatch, capsys
):
    _install_fake_flow(tmp_path, monkeypatch)
    _service_returning(monkeypatch, {"id": "someone@example.com"})

    run_auth_command()

    assert "replacing" not in capsys.readouterr().out


def test_an_unnameable_account_still_succeeds_but_says_why_it_matters(
    tmp_path, monkeypatch, capsys
):
    _install_fake_flow(tmp_path, monkeypatch)
    _service_returning(monkeypatch, GoogleAuthError("no token"))

    assert run_auth_command() == 0
    captured = capsys.readouterr()
    assert "account name unavailable" in captured.out
    assert "Calendar API is disabled" in captured.err


def _install_fake_flow(tmp_path, monkeypatch):
    """Point the flow at scratch paths and stub out the browser. Returns the
    token path."""
    secrets = tmp_path / "google_credentials.json"
    secrets.write_text("{}")
    token = tmp_path / "google_token.json"
    monkeypatch.setenv("GOOGLE_CREDENTIALS_FILE", str(secrets))
    monkeypatch.setenv("GOOGLE_TOKEN_FILE", str(token))

    class FakeCreds:
        @staticmethod
        def to_json():
            return '{"token": "fresh"}'

    class FakeFlow:
        @staticmethod
        def from_client_secrets_file(path, scopes):
            return FakeFlow()

        @staticmethod
        def run_local_server(port):
            return FakeCreds()

    monkeypatch.setattr(google_auth, "InstalledAppFlow", FakeFlow)
    return token
