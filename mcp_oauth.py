"""Sign-in for online MCP connectors (Canva first, any standard one after).

2026-12-29, Lijah: "yes build the library skill with canva". Sensei could
already reach online connectors (deepwiki works) but had no way to sign in
to one, and Canva's says 401 until you do. This is the standard MCP sign-in
(OAuth 2.1 with PKCE), the same shape as the Google card's:

  1. start(name, url)  -> finds where the connector signs in (its 401 names
                          its metadata), registers Sensei as an app there
                          (dynamic client registration), and returns a link.
  2. He opens the link, presses Allow, and lands on a page that can't load
     ("localhost refused to connect"). That's expected.
  3. finish(name, pasted) -> takes the whole address (or just the code),
                          checks it belongs to this sign-in, swaps it for a
                          token and saves it.
  4. bearer(name)      -> a working token for each call; renews itself with
                          the refresh token before it runs out.

Tokens live in ~/.master_ai_mcp/oauth/<name>.json, folder 0700, files 0600.
Nothing here prints or logs a token or a code.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import secrets
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from pathlib import Path

OAUTH_DIR = Path.home() / ".master_ai_mcp" / "oauth"
REDIRECT_URI = "http://localhost/callback"
CLIENT_NAME = "Master AI Sensei"
RENEW_EARLY_S = 120  # renew this long before the token runs out
TIMEOUT_S = 20

_NAME_RE = re.compile(r"^[A-Za-z0-9_-]{1,32}$")

# One seam for every network call, so tests never touch the internet.
# fn(method, url, headers, body_bytes) -> (status, headers_dict, body_bytes)
Http = Callable[[str, str, dict, bytes | None], tuple[int, dict, bytes]]


def _http(
    method: str, url: str, headers: dict, body: bytes | None
) -> tuple[int, dict, bytes]:
    req = urllib.request.Request(url, data=body, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT_S) as r:
            return r.status, {k.lower(): v for k, v in r.headers.items()}, r.read()
    except urllib.error.HTTPError as e:
        return (
            e.code,
            {k.lower(): v for k, v in (e.headers or {}).items()},
            e.read() or b"",
        )


class SignInError(Exception):
    """Something a person can act on, worded for them."""


def _check_name(name: str) -> str:
    if not _NAME_RE.match(name or ""):
        raise SignInError(f"bad connector name {name!r}")
    return name


def _path(name: str, kind: str = "token") -> Path:
    suffix = ".pending.json" if kind == "pending" else ".json"
    return OAUTH_DIR / f"{_check_name(name)}{suffix}"


def _write_private(path: Path, data: dict) -> None:
    OAUTH_DIR.mkdir(parents=True, exist_ok=True)
    os.chmod(OAUTH_DIR, 0o700)
    tmp = path.with_suffix(path.suffix + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(data, fh)
    os.replace(tmp, path)


def _read(path: Path) -> dict | None:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _json(status: int, body: bytes, what: str) -> dict:
    if status >= 400:
        raise SignInError(f"{what} said no (HTTP {status})")
    try:
        return json.loads(body.decode("utf-8") or "{}")
    except ValueError as exc:
        raise SignInError(f"{what} sent back something that isn't JSON") from exc


# ---------------------------------------------------------------- discovery
def discover(url: str, http: Http = _http) -> dict:
    """Where does this connector sign in? Follows the 401's resource_metadata
    pointer (MCP spec), falling back to the well-known address on its host."""
    probe = json.dumps(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "sensei", "version": "1"},
            },
        }
    ).encode()
    status, headers, _ = http(
        "POST",
        url,
        {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
        },
        probe,
    )
    if status < 400:
        return {"needs_sign_in": False}
    parts = urllib.parse.urlsplit(url)
    origin = f"{parts.scheme}://{parts.netloc}"
    m = re.search(r'resource_metadata="([^"]+)"', headers.get("www-authenticate", ""))
    meta_url = m.group(1) if m else f"{origin}/.well-known/oauth-protected-resource"
    if urllib.parse.urlsplit(meta_url).scheme != "https" and parts.scheme == "https":
        raise SignInError("the connector pointed its sign-in at a non-https address")
    resource = _json(
        *http("GET", meta_url, {"Accept": "application/json"}, None)[::2],
        what="the connector's sign-in info",
    )
    auth_servers = resource.get("authorization_servers") or [origin]
    issuer = auth_servers[0].rstrip("/")
    meta = _json(
        *http(
            "GET",
            f"{issuer}/.well-known/oauth-authorization-server",
            {"Accept": "application/json"},
            None,
        )[::2],
        what="the sign-in server",
    )
    for key in ("authorization_endpoint", "token_endpoint"):
        if not meta.get(key):
            raise SignInError(f"the sign-in server has no {key.split('_')[0]} address")
    if "S256" not in (meta.get("code_challenge_methods_supported") or ["S256"]):
        raise SignInError("the sign-in server doesn't support the safe (S256) sign-in")
    return {
        "needs_sign_in": True,
        "resource": resource.get("resource") or origin,
        "scopes": resource.get("scopes_supported") or [],
        "authorize": meta["authorization_endpoint"],
        "token": meta["token_endpoint"],
        "register": meta.get("registration_endpoint"),
    }


# ---------------------------------------------------------------- sign-in
def _pkce() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(64)
    digest = hashlib.sha256(verifier.encode()).digest()
    return verifier, base64.urlsafe_b64encode(digest).rstrip(b"=").decode()


def start(name: str, url: str, http: Http = _http) -> dict:
    """Make the sign-in link. Calling it again replaces the previous link,
    so only the newest link works — say so to the person."""
    _check_name(name)
    info = discover(url, http)
    if not info["needs_sign_in"]:
        return {"ok": True, "needs_sign_in": False}
    if not info.get("register"):
        raise SignInError(
            "this connector wants an app you register by hand; it can't sign in from here yet"
        )
    reg = _json(
        *http(
            "POST",
            info["register"],
            {"Content-Type": "application/json"},
            json.dumps(
                {
                    "client_name": CLIENT_NAME,
                    "redirect_uris": [REDIRECT_URI],
                    "grant_types": ["authorization_code", "refresh_token"],
                    "response_types": ["code"],
                    "token_endpoint_auth_method": "none",
                }
            ).encode(),
        )[::2],
        what="registering Sensei with the connector",
    )
    client_id = reg.get("client_id")
    if not client_id:
        raise SignInError("the connector registered Sensei but gave no app id")
    verifier, challenge = _pkce()
    state = secrets.token_urlsafe(24)
    query = {
        "response_type": "code",
        "client_id": client_id,
        "redirect_uri": REDIRECT_URI,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "state": state,
        "resource": info["resource"],
    }
    if info["scopes"]:
        query["scope"] = " ".join(info["scopes"])
    _write_private(
        _path(name, "pending"),
        {
            "url": url,
            "client_id": client_id,
            "client_secret": reg.get("client_secret"),
            "verifier": verifier,
            "state": state,
            "token_endpoint": info["token"],
            "resource": info["resource"],
            "created": time.time(),
        },
    )
    link = (
        info["authorize"]
        + ("&" if "?" in info["authorize"] else "?")
        + urllib.parse.urlencode(query)
    )
    return {"ok": True, "needs_sign_in": True, "link": link}


def _pull_code(pasted: str) -> tuple[str, str | None]:
    s = (pasted or "").strip()
    if "code=" in s or "error=" in s:  # pressing Deny sends error=, no code
        q = urllib.parse.parse_qs(urllib.parse.urlsplit(s).query or s.split("?", 1)[-1])
        if q.get("error"):
            raise SignInError(f"the sign-in was refused: {q['error'][0]}")
        code = (q.get("code") or [""])[0]
        states = q.get("state")
        return code, (states[0] if states else None)
    return s, None


def finish(name: str, pasted: str, http: Http = _http) -> dict:
    pending = _read(_path(name, "pending"))
    if not pending:
        raise SignInError("there's no sign-in waiting; ask for a fresh link")
    code, state = _pull_code(pasted)
    if not re.match(r"^[A-Za-z0-9._~/+=-]{8,2048}$", code or ""):
        raise SignInError(
            "that didn't look like a sign-in code; paste the whole address you landed on"
        )
    if state is not None and state != pending["state"]:
        raise SignInError(
            "that address is from an older link; use the newest link and try again"
        )
    form = {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": REDIRECT_URI,
        "client_id": pending["client_id"],
        "code_verifier": pending["verifier"],
        "resource": pending["resource"],
    }
    if pending.get("client_secret"):
        form["client_secret"] = pending["client_secret"]
    tok = _token_call(pending["token_endpoint"], form, http)
    _save_token(name, pending, tok)
    _path(name, "pending").unlink(missing_ok=True)
    return {"ok": True, "message": f"{name} is signed in"}


def _token_call(endpoint: str, form: dict, http: Http) -> dict:
    status, _, body = http(
        "POST",
        endpoint,
        {
            "Content-Type": "application/x-www-form-urlencoded",
            "Accept": "application/json",
        },
        urllib.parse.urlencode(form).encode(),
    )
    if status >= 400:
        try:
            err = json.loads(body.decode() or "{}").get("error", "")
        except ValueError:
            err = ""
        hint = {
            "invalid_grant": "the code expired or was already used; get a fresh link"
        }.get(err, "")
        raise SignInError(
            f"the sign-in server said no (HTTP {status}{', ' + err if err else ''})"
            + (f": {hint}" if hint else "")
        )
    tok = _json(status, body, "the sign-in server")
    if not tok.get("access_token"):
        raise SignInError("the sign-in server gave no token")
    return tok


def _save_token(name: str, base: dict, tok: dict, old: dict | None = None) -> dict:
    data = {
        "url": base["url"],
        "client_id": base["client_id"],
        "client_secret": base.get("client_secret"),
        "token_endpoint": base["token_endpoint"],
        "resource": base["resource"],
        "access_token": tok["access_token"],
        # A renewal may not send a new refresh token; keep the old one then.
        "refresh_token": tok.get("refresh_token") or (old or {}).get("refresh_token"),
        "expires_at": time.time() + float(tok.get("expires_in") or 3600),
        "saved": time.time(),
    }
    _write_private(_path(name), data)
    return data


def status(name: str) -> dict:
    """Signed in? Never returns the token itself."""
    tok = _read(_path(name))
    if not tok:
        return {"signed_in": False, "waiting": _path(name, "pending").exists()}
    left = tok["expires_at"] - time.time()
    return {
        "signed_in": True,
        "renews_itself": bool(tok.get("refresh_token")),
        "minutes_left": max(0, int(left // 60)),
    }


def bearer(name: str, http: Http = _http) -> str | None:
    """A working token, renewed first if it's about to run out. None when
    not signed in, or when renewal fails (sign in again)."""
    tok = _read(_path(name))
    if not tok:
        return None
    if tok["expires_at"] - time.time() > RENEW_EARLY_S:
        return tok["access_token"]
    if not tok.get("refresh_token"):
        return None
    form = {
        "grant_type": "refresh_token",
        "refresh_token": tok["refresh_token"],
        "client_id": tok["client_id"],
        "resource": tok["resource"],
    }
    if tok.get("client_secret"):
        form["client_secret"] = tok["client_secret"]
    try:
        new = _token_call(tok["token_endpoint"], form, http)
    except SignInError:
        return None
    return _save_token(name, tok, new, old=tok)["access_token"]


def sign_out(name: str) -> None:
    _path(name).unlink(missing_ok=True)
    _path(name, "pending").unlink(missing_ok=True)
