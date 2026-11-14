"""Pin the hosted mode's single-owner OAuth server.

What matters here is what it refuses: a foreign redirect URI, a wrong password
or code, a replayed code, a reused authorization code or refresh token, and a
sixth guess.
"""

import asyncio
import json
import time

import pytest
from mcp.server.auth.provider import AuthorizationParams, RegistrationError, TokenError
from mcp.shared.auth import OAuthClientInformationFull

from schedule_mcp import oauth
from schedule_mcp.oauth import OwnerOAuthProvider, hash_password, new_totp_secret, totp

CALLBACK = "https://claude.ai/api/mcp/auth_callback"
PASSWORD = "correct horse battery"


@pytest.fixture
def secret():
    return new_totp_secret()


@pytest.fixture
def provider(tmp_path, secret):
    return OwnerOAuthProvider("https://mcp.example.org", tmp_path / "state.json",
                              hash_password(PASSWORD, n=2**10), secret)


def client(redirect=CALLBACK):
    return OAuthClientInformationFull(client_id="claude", client_name="Claude",
                                      redirect_uris=[redirect], client_secret="s",
                                      token_endpoint_auth_method="client_secret_post")


def params():
    return AuthorizationParams(state="st", scopes=["schedule"], code_challenge="c" * 43,
                               redirect_uri=CALLBACK, redirect_uri_provided_explicitly=True,
                               resource="https://mcp.example.org/mcp")


def now_code(secret):
    return totp(secret, int(time.time() // 30))


def start(provider):
    asyncio.run(provider.register_client(client()))
    url = asyncio.run(provider.authorize(client(), params()))
    assert url.startswith("https://mcp.example.org/login?request=")
    return url.split("request=", 1)[1]


def test_registration_refuses_a_foreign_redirect(provider):
    with pytest.raises(RegistrationError):
        asyncio.run(provider.register_client(client("https://evil.example/cb")))


def test_the_password_check_round_trips():
    stored = hash_password("pw-123456789", n=2**10)
    assert "$" not in stored  # survives env-file interpolation

    assert oauth.check_password("pw-123456789", stored)
    assert not oauth.check_password("pw-123456780", stored)
    assert not oauth.check_password("x", "not-a-hash")


def test_a_wrong_password_or_code_does_not_issue_a_code(provider, secret):
    rid = start(provider)

    assert provider.complete_login(rid, "wrong", now_code(secret))[0] is None
    assert provider.complete_login(rid, PASSWORD, "000000" if now_code(secret) != "000000" else "111111")[0] is None


def test_the_full_flow_issues_tokens_and_rotates_the_refresh(provider, secret):
    rid = start(provider)
    target, err = provider.complete_login(rid, PASSWORD, now_code(secret))
    assert err == "" and target.startswith(CALLBACK + "?code=") and "state=st" in target
    code = target.split("code=", 1)[1].split("&", 1)[0]

    loaded = asyncio.run(provider.load_authorization_code(client(), code))
    token = asyncio.run(provider.exchange_authorization_code(client(), loaded))
    assert asyncio.run(provider.load_access_token(token.access_token)).scopes == ["schedule"]

    with pytest.raises(TokenError):  # an authorization code works once
        asyncio.run(provider.exchange_authorization_code(client(), loaded))

    refresh = asyncio.run(provider.load_refresh_token(client(), token.refresh_token))
    new = asyncio.run(provider.exchange_refresh_token(client(), refresh, []))
    assert asyncio.run(provider.load_access_token(new.access_token)) is not None
    assert asyncio.run(provider.load_access_token(token.access_token)) is None
    assert asyncio.run(provider.load_refresh_token(client(), token.refresh_token)) is None


def test_tokens_survive_a_restart_and_are_stored_hashed(provider, secret, tmp_path):
    rid = start(provider)
    target, _ = provider.complete_login(rid, PASSWORD, now_code(secret))
    code = target.split("code=", 1)[1].split("&", 1)[0]
    token = asyncio.run(provider.exchange_authorization_code(
        client(), asyncio.run(provider.load_authorization_code(client(), code))))

    raw = (tmp_path / "state.json").read_text()
    assert token.access_token not in raw and token.refresh_token not in raw

    again = OwnerOAuthProvider("https://mcp.example.org", tmp_path / "state.json",
                               provider.password_hash, secret)
    assert asyncio.run(again.load_access_token(token.access_token)) is not None
    assert asyncio.run(again.get_client("claude")).client_name == "Claude"


def test_a_totp_code_cannot_be_replayed(provider, secret):
    code = now_code(secret)
    rid = start(provider)
    assert provider.complete_login(rid, PASSWORD, code)[0] is not None

    rid2 = asyncio.run(provider.authorize(client(), params())).split("request=", 1)[1]
    assert provider.complete_login(rid2, PASSWORD, code)[0] is None


def test_five_failures_lock_the_page(provider, secret):
    rid = start(provider)
    for _ in range(5):
        provider.complete_login(rid, "wrong", "123456")

    target, err = provider.complete_login(rid, PASSWORD, now_code(secret))

    assert target is None and "15 minutes" in err


def test_deny_sends_access_denied_back(provider):
    rid = start(provider)

    assert "error=access_denied" in provider.deny(rid)
    assert provider.pending(rid) is None


def test_revoking_drops_the_whole_token_family(provider, secret):
    rid = start(provider)
    target, _ = provider.complete_login(rid, PASSWORD, now_code(secret))
    code = target.split("code=", 1)[1].split("&", 1)[0]
    token = asyncio.run(provider.exchange_authorization_code(
        client(), asyncio.run(provider.load_authorization_code(client(), code))))

    asyncio.run(provider.revoke_token(asyncio.run(provider.load_access_token(token.access_token))))

    assert asyncio.run(provider.load_refresh_token(client(), token.refresh_token)) is None


def test_the_login_page_escapes_the_client_name():
    page = oauth.login_page('<script>x</script>', "rid")

    assert "<script>x" not in page and "&lt;script&gt;" in page


def test_totp_matches_the_rfc_6238_vector():
    # RFC 6238 appendix B, SHA1, T = 59s, secret "12345678901234567890".
    import base64
    secret = base64.b32encode(b"12345678901234567890").decode()

    assert totp(secret, 59 // 30) == "287082"


def test_the_http_app_serves_oauth_metadata_and_guards_mcp(monkeypatch, tmp_path, secret):
    """End to end through Starlette: metadata is public, /mcp wants a token."""
    from starlette.testclient import TestClient

    monkeypatch.setenv("PUBLIC_URL", "https://mcp.example.org")
    monkeypatch.setenv("OAUTH_STATE_FILE", str(tmp_path / "s.json"))
    monkeypatch.setenv("OAUTH_OWNER_PASSWORD_HASH", hash_password(PASSWORD, n=2**10))
    monkeypatch.setenv("OAUTH_TOTP_SECRET", secret)
    from schedule_mcp.server import create_server

    app = create_server(http=True).streamable_http_app()
    with TestClient(app, base_url="https://mcp.example.org") as http:
        meta = http.get("/.well-known/oauth-authorization-server").json()
        assert meta["issuer"].rstrip("/") == "https://mcp.example.org"
        assert "registration_endpoint" in meta
        prm = http.get("/.well-known/oauth-protected-resource/mcp")
        assert prm.status_code == 200 and json.loads(prm.text)["resource"].startswith("https://mcp.example.org/mcp")
        denied = http.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
                           headers={"Accept": "application/json, text/event-stream"})
        assert denied.status_code == 401
        assert "resource_metadata" in denied.headers.get("www-authenticate", "")
        bad = http.post("/register", json={"redirect_uris": ["https://evil.example/cb"],
                                           "client_name": "x"})
        assert bad.status_code == 400
