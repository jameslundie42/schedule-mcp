"""A single-owner OAuth 2.1 authorization server for the hosted (HTTP) mode.

claude.ai custom connectors authenticate to a remote MCP server with OAuth
only -- there is no static-bearer-token option -- so a server the claude.ai
morning routine can reach must issue its own tokens. The MCP SDK supplies the
protocol endpoints (metadata, dynamic client registration, /authorize, /token,
/revoke, PKCE); this module supplies the two things it leaves to us:

* **Storage.** Clients, refresh tokens and access tokens persist in one JSON
  file (mode 600 where the OS supports it) so a container restart does not
  silently break the cloud routine. Tokens are stored only as SHA-256 hashes.
* **Consent.** /authorize redirects to a login page that wants the owner's
  password *and* a TOTP code. One owner, no accounts, no sign-up.

Guards worth naming: dynamic registration accepts only redirect URIs on an
allow-list (claude.ai's callback by default), so a stranger cannot register a
client that sends codes elsewhere; failed logins lock the page for 15 minutes
after five tries; a TOTP code works once.

Refresh tokens rotate, with a grace window: for ``REFRESH_GRACE`` seconds
after a refresh, presenting the old refresh token again returns the *same*
new pair rather than ``invalid_grant``. Without it, a refresh whose response
is lost on the way back (a dropped connection, a timeout), or two requests
refreshing at once, leaves the client holding a dead token, and the
unattended morning routine fails until someone reconnects by hand. The pair
is held in memory only, never written to the state file, and is replayed only
while its refresh token is still live: once it is used or revoked, the old
token is dead too.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import html
import json
import os
import secrets
import struct
import threading
import time
from pathlib import Path
from typing import Optional

from mcp.server.auth.provider import (
    AccessToken,
    AuthorizationCode,
    AuthorizationParams,
    AuthorizeError,
    RefreshToken,
    RegistrationError,
    TokenError,
    construct_redirect_uri,
)
from mcp.shared.auth import OAuthClientInformationFull, OAuthToken

SCOPE = "schedule"
ACCESS_TTL = 3600
REFRESH_TTL = 90 * 86400
REFRESH_GRACE = 60
CODE_TTL = 300
PENDING_TTL = 600
LOCKOUT_FAILURES = 5
LOCKOUT_SECONDS = 900

DEFAULT_REDIRECTS = (
    "https://claude.ai/api/mcp/auth_callback",
    "https://claude.com/api/mcp/auth_callback",
)


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


# ---------------------------------------------------------------------------
# Password and TOTP
# ---------------------------------------------------------------------------


def hash_password(password: str, *, n: int = 2**15, r: int = 8, p: int = 1) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=n, r=r, p=p, dklen=32,
                            maxmem=128 * 1024 * 1024)
    # ":" separators, not "$": env-file loaders (Docker Compose among them)
    # expand "$name", which silently mangles a "$"-separated hash.
    return "scrypt:{}:{}:{}:{}:{}".format(
        n, r, p, base64.b64encode(salt).decode(), base64.b64encode(digest).decode())


def check_password(password: str, stored: str) -> bool:
    try:
        scheme, n, r, p, salt, digest = stored.split(":")
        if scheme != "scrypt":
            return False
        expected = base64.b64decode(digest)
        actual = hashlib.scrypt(password.encode(), salt=base64.b64decode(salt), n=int(n),
                                r=int(r), p=int(p), dklen=len(expected),
                                maxmem=128 * 1024 * 1024)
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(actual, expected)


def new_totp_secret() -> str:
    return base64.b32encode(secrets.token_bytes(20)).decode().rstrip("=")


def totp(secret: str, step: int) -> str:
    key = base64.b32decode(secret.upper() + "=" * (-len(secret) % 8))
    mac = hmac.new(key, struct.pack(">Q", step), hashlib.sha1).digest()
    offset = mac[-1] & 0x0F
    code = (struct.unpack(">I", mac[offset:offset + 4])[0] & 0x7FFFFFFF) % 1_000_000
    return f"{code:06d}"


def totp_step(code: str, secret: str, now: Optional[float] = None, window: int = 1) -> Optional[int]:
    """The time step ``code`` is valid for (current one ± ``window``), or None."""
    code = (code or "").strip().replace(" ", "")
    if len(code) != 6 or not code.isdigit():
        return None
    current = int((now or time.time()) // 30)
    for step in range(current - window, current + window + 1):
        if hmac.compare_digest(totp(secret, step), code):
            return step
    return None


# ---------------------------------------------------------------------------
# The provider
# ---------------------------------------------------------------------------


class OwnerOAuthProvider:
    def __init__(self, issuer: str, state_file: Path, password_hash: str, totp_secret: str,
                 allowed_redirects: tuple[str, ...] = DEFAULT_REDIRECTS) -> None:
        if not password_hash.startswith("scrypt:"):
            raise ValueError("OAUTH_OWNER_PASSWORD_HASH must come from `schedule-mcp oauth-setup`.")
        if len(totp_secret) < 16:
            raise ValueError("OAUTH_TOTP_SECRET must come from `schedule-mcp oauth-setup`.")
        self.issuer = issuer.rstrip("/")
        self.state_file = state_file
        self.password_hash = password_hash
        self.totp_secret = totp_secret
        self.allowed_redirects = tuple(allowed_redirects)
        self._lock = threading.Lock()
        self._codes: dict[str, AuthorizationCode] = {}
        self._pending: dict[str, tuple[float, str, AuthorizationParams]] = {}
        self._failures: list[float] = []
        self._last_step = -1
        # hash of a rotated refresh token -> (grace deadline, client_id, scopes, the pair it became)
        self._rotated: dict[str, tuple[float, str, list[str], OAuthToken]] = {}
        self._state = self._load()

    # -- persistence -------------------------------------------------------

    def _load(self) -> dict:
        try:
            data = json.loads(self.state_file.read_text(encoding="utf-8"))
        except FileNotFoundError:
            data = {}
        except (OSError, ValueError) as e:
            raise RuntimeError(f"OAuth state file {self.state_file} is unreadable: {e}") from e
        data.setdefault("clients", {})
        data.setdefault("access", {})
        data.setdefault("refresh", {})
        return data

    def _save(self) -> None:
        self.state_file.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.state_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(self._state, indent=1), encoding="utf-8")
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        os.replace(tmp, self.state_file)

    def _prune(self) -> None:
        now = time.time()
        for kind in ("access", "refresh"):
            self._state[kind] = {
                k: v for k, v in self._state[kind].items()
                if v.get("expires_at") is None or v["expires_at"] > now
            }
        self._codes = {k: v for k, v in self._codes.items() if v.expires_at > now}
        self._pending = {k: v for k, v in self._pending.items() if v[0] > now}
        self._rotated = {k: v for k, v in self._rotated.items() if v[0] > now}

    # -- clients -----------------------------------------------------------

    async def get_client(self, client_id: str) -> Optional[OAuthClientInformationFull]:
        raw = self._state["clients"].get(client_id)
        return OAuthClientInformationFull.model_validate(raw) if raw else None

    async def register_client(self, client_info: OAuthClientInformationFull) -> None:
        uris = [str(u) for u in client_info.redirect_uris or []]
        if not uris or any(u not in self.allowed_redirects for u in uris):
            raise RegistrationError(
                "invalid_redirect_uri",
                "This server only registers clients that redirect to: "
                + ", ".join(self.allowed_redirects))
        with self._lock:
            self._state["clients"][client_info.client_id] = client_info.model_dump(mode="json")
            self._save()

    # -- authorization -----------------------------------------------------

    async def authorize(self, client: OAuthClientInformationFull, params: AuthorizationParams) -> str:
        if str(params.redirect_uri) not in self.allowed_redirects:
            raise AuthorizeError("invalid_request", "redirect_uri is not allowed")
        request_id = secrets.token_urlsafe(24)
        with self._lock:
            self._prune()
            self._pending[request_id] = (time.time() + PENDING_TTL, client.client_id, params)
        return f"{self.issuer}/login?request={request_id}"

    def pending(self, request_id: str) -> Optional[tuple[str, AuthorizationParams]]:
        with self._lock:
            self._prune()
            entry = self._pending.get(request_id or "")
        return (entry[1], entry[2]) if entry else None

    def locked_out(self) -> bool:
        now = time.time()
        self._failures = [t for t in self._failures if t > now - LOCKOUT_SECONDS]
        return len(self._failures) >= LOCKOUT_FAILURES

    def complete_login(self, request_id: str, password: str, code: str) -> tuple[Optional[str], str]:
        """``(redirect_url, "")`` on success, ``(None, message)`` on failure."""
        with self._lock:
            if self.locked_out():
                return None, "Too many failed attempts. Try again in 15 minutes."
            entry = self._pending.get(request_id or "")
            if entry is None or entry[0] < time.time():
                return None, "This sign-in request expired. Start again from Claude."
            step = totp_step(code, self.totp_secret)
            ok_password = check_password(password, self.password_hash)
            if not ok_password or step is None or step <= self._last_step:
                self._failures.append(time.time())
                return None, "Password or code incorrect."
            self._last_step = step
            self._failures.clear()
            _, client_id, params = self._pending.pop(request_id)
            auth_code = secrets.token_urlsafe(32)
            self._codes[auth_code] = AuthorizationCode(
                code=auth_code,
                scopes=params.scopes or [SCOPE],
                expires_at=time.time() + CODE_TTL,
                client_id=client_id,
                code_challenge=params.code_challenge,
                redirect_uri=params.redirect_uri,
                redirect_uri_provided_explicitly=params.redirect_uri_provided_explicitly,
                resource=params.resource,
            )
        return construct_redirect_uri(str(params.redirect_uri), code=auth_code, state=params.state), ""

    def deny(self, request_id: str) -> Optional[str]:
        with self._lock:
            entry = self._pending.pop(request_id or "", None)
        if entry is None:
            return None
        params = entry[2]
        return construct_redirect_uri(str(params.redirect_uri), error="access_denied", state=params.state)

    async def load_authorization_code(self, client: OAuthClientInformationFull,
                                      authorization_code: str) -> Optional[AuthorizationCode]:
        code = self._codes.get(authorization_code)
        if code is None or code.client_id != client.client_id or code.expires_at < time.time():
            return None
        return code

    async def exchange_authorization_code(self, client: OAuthClientInformationFull,
                                          authorization_code: AuthorizationCode) -> OAuthToken:
        with self._lock:
            if self._codes.pop(authorization_code.code, None) is None:
                raise TokenError("invalid_grant", "authorization code already used")
            return self._issue(client.client_id, authorization_code.scopes, authorization_code.resource)

    # -- tokens ------------------------------------------------------------

    def _issue(self, client_id: str, scopes: list[str], resource: Optional[str]) -> OAuthToken:
        now = int(time.time())
        access, refresh = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        family = secrets.token_hex(8)
        self._state["access"][_hash(access)] = {
            "client_id": client_id, "scopes": scopes, "expires_at": now + ACCESS_TTL,
            "resource": resource, "family": family}
        self._state["refresh"][_hash(refresh)] = {
            "client_id": client_id, "scopes": scopes, "expires_at": now + REFRESH_TTL,
            "resource": resource, "family": family}
        self._prune()
        self._save()
        return OAuthToken(access_token=access, token_type="Bearer", expires_in=ACCESS_TTL,
                          refresh_token=refresh, scope=" ".join(scopes))

    async def load_refresh_token(self, client: OAuthClientInformationFull,
                                 refresh_token: str) -> Optional[RefreshToken]:
        h = _hash(refresh_token)
        raw = self._state["refresh"].get(h)
        if raw is None:
            replay = self._replayable(h, client.client_id)
            if replay is None:
                return None
            # The SDK checks this deadline before calling exchange_refresh_token.
            return RefreshToken(token=refresh_token, client_id=replay[1], scopes=replay[2],
                                expires_at=int(replay[0]))
        if raw["client_id"] != client.client_id or raw["expires_at"] < time.time():
            return None
        return RefreshToken(token=refresh_token, client_id=raw["client_id"],
                            scopes=raw["scopes"], expires_at=raw["expires_at"])

    async def exchange_refresh_token(self, client: OAuthClientInformationFull,
                                     refresh_token: RefreshToken, scopes: list[str]) -> OAuthToken:
        with self._lock:
            h = _hash(refresh_token.token)
            raw = self._state["refresh"].pop(h, None)
            if raw is None:
                replay = self._replayable(h, client.client_id)
                if replay is None:
                    raise TokenError("invalid_grant", "refresh token unknown or already used")
                return replay[3]
            self._drop_family(raw["family"])
            granted = [s for s in (scopes or raw["scopes"]) if s in raw["scopes"]] or raw["scopes"]
            token = self._issue(client.client_id, granted, raw.get("resource"))
            self._rotated[h] = (time.time() + REFRESH_GRACE, client.client_id, raw["scopes"], token)
            return token

    def _replayable(self, old_hash: str, client_id: str):
        """The pair a just-rotated refresh token became, if it may be handed out again:
        inside the grace window, to the same client, and only while that pair's own
        refresh token is still live (not yet used, not revoked)."""
        entry = self._rotated.get(old_hash)
        if (entry is None or entry[0] < time.time() or entry[1] != client_id
                or _hash(entry[3].refresh_token) not in self._state["refresh"]):
            return None
        return entry

    async def load_access_token(self, token: str) -> Optional[AccessToken]:
        raw = self._state["access"].get(_hash(token))
        if not raw or raw["expires_at"] < time.time():
            return None
        return AccessToken(token=token, client_id=raw["client_id"], scopes=raw["scopes"],
                           expires_at=raw["expires_at"], resource=raw.get("resource"))

    async def revoke_token(self, token) -> None:
        with self._lock:
            for kind in ("access", "refresh"):
                raw = self._state[kind].get(_hash(token.token))
                if raw:
                    self._drop_family(raw["family"])
            self._save()

    def _drop_family(self, family: str) -> None:
        for kind in ("access", "refresh"):
            self._state[kind] = {k: v for k, v in self._state[kind].items()
                                 if v.get("family") != family}

    def revoke_all(self) -> int:
        with self._lock:
            n = len(self._state["refresh"])
            self._state["access"], self._state["refresh"] = {}, {}
            self._rotated = {}
            self._save()
        return n


# ---------------------------------------------------------------------------
# The login page
# ---------------------------------------------------------------------------

_PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>schedule-mcp sign-in</title>
<style>
 :root {{ color-scheme: light dark; --bg:#f6f6f4; --fg:#1d1d1b; --card:#fff; --line:#d8d8d2; --accent:#2f5d50; --err:#a33; }}
 @media (prefers-color-scheme: dark) {{ :root {{ --bg:#161615; --fg:#e8e8e3; --card:#21211f; --line:#3a3a36; --accent:#7fb8a4; --err:#e88; }} }}
 body {{ background:var(--bg); color:var(--fg); font:16px/1.5 system-ui,sans-serif; margin:0; padding:16px; }}
 main {{ max-width:380px; margin:10vh auto; background:var(--card); border:1px solid var(--line); border-radius:10px; padding:24px; }}
 h1 {{ font-size:1.2rem; margin:0 0 4px; }} p {{ margin:0 0 16px; opacity:.85; }}
 label {{ display:block; font-size:.9rem; margin:12px 0 4px; }}
 input {{ width:100%; box-sizing:border-box; padding:10px; border:1px solid var(--line); border-radius:6px; background:transparent; color:inherit; font:inherit; }}
 .row {{ display:flex; gap:8px; margin-top:20px; }}
 button {{ flex:1; padding:10px; border-radius:6px; border:1px solid var(--accent); font:inherit; cursor:pointer; }}
 .go {{ background:var(--accent); color:var(--card); }} .no {{ background:transparent; color:var(--fg); }}
 .err {{ color:var(--err); margin-top:12px; }}
</style></head><body><main>
<h1>Allow access to your schedule?</h1>
<p><strong>{client}</strong> is asking to read and change your calendars, tasks and project notes through schedule-mcp.</p>
<form method="post" action="login">
 <input type="hidden" name="request" value="{request}">
 <label for="pw">Password</label><input id="pw" name="password" type="password" autocomplete="current-password" required autofocus>
 <label for="code">Authenticator code</label><input id="code" name="code" inputmode="numeric" autocomplete="one-time-code" pattern="[0-9 ]{{6,7}}" required>
 <div class="row"><button class="no" name="action" value="deny" formnovalidate>Deny</button><button class="go" name="action" value="allow">Allow</button></div>
 {error}
</form></main></body></html>"""


def login_page(client_name: str, request_id: str, error: str = "") -> str:
    return _PAGE.format(
        client=html.escape(client_name),
        request=html.escape(request_id),
        error=f'<p class="err">{html.escape(error)}</p>' if error else "",
    )


def register_login_routes(mcp, provider: OwnerOAuthProvider) -> None:
    from starlette.requests import Request
    from starlette.responses import HTMLResponse, RedirectResponse

    headers = {"Cache-Control": "no-store", "X-Frame-Options": "DENY",
               "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; form-action 'self' https://claude.ai https://claude.com"}

    async def client_label(client_id: str) -> str:
        client = await provider.get_client(client_id)
        return (client.client_name if client and client.client_name else "An MCP client")

    @mcp.custom_route("/login", methods=["GET"])
    async def login_get(request: Request):
        rid = request.query_params.get("request", "")
        pending = provider.pending(rid)
        if pending is None:
            return HTMLResponse("This sign-in request expired. Start again from Claude.",
                                status_code=400, headers=headers)
        return HTMLResponse(login_page(await client_label(pending[0]), rid), headers=headers)

    @mcp.custom_route("/login", methods=["POST"])
    async def login_post(request: Request):
        form = await request.form()
        rid = str(form.get("request", ""))
        if form.get("action") == "deny":
            target = provider.deny(rid)
            if target:
                return RedirectResponse(target, status_code=302, headers=headers)
            return HTMLResponse("Request expired.", status_code=400, headers=headers)
        target, error = provider.complete_login(rid, str(form.get("password", "")),
                                                str(form.get("code", "")))
        if target:
            return RedirectResponse(target, status_code=302, headers=headers)
        pending = provider.pending(rid)
        if pending is None:
            return HTMLResponse(error, status_code=400, headers=headers)
        return HTMLResponse(login_page(await client_label(pending[0]), rid, error),
                            status_code=401, headers=headers)
