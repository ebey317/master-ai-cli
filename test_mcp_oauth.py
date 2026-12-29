"""Connector sign-in (mcp_oauth): a fake Canva-shaped server, no network,
a temp folder for tokens. Checks the link, the paste, renewal, and that a
token or code never leaks into what the person sees."""

import json
import os
import time
import urllib.parse

import pytest

import mcp_oauth as o

URL = "https://mcp.example.com/mcp"


class FakeServer:
    def __init__(self):
        self.calls = []
        self.issued = 0

    def __call__(self, method, url, headers, body):
        self.calls.append((method, url, headers, body))
        if url == URL:
            if "Authorization" in headers:
                return 200, {}, b"{}"
            return (
                401,
                {
                    "www-authenticate": 'Bearer resource_metadata="https://mcp.example.com/.well-known/oauth-protected-resource/mcp"'
                },
                b"",
            )
        if url.endswith("/oauth-protected-resource/mcp"):
            return (
                200,
                {},
                json.dumps(
                    {
                        "resource": "https://mcp.example.com",
                        "authorization_servers": ["https://mcp.example.com"],
                        "scopes_supported": ["design:content:read"],
                    }
                ).encode(),
            )
        if url.endswith("/.well-known/oauth-authorization-server"):
            return (
                200,
                {},
                json.dumps(
                    {
                        "authorization_endpoint": "https://mcp.example.com/authorize",
                        "token_endpoint": "https://mcp.example.com/token",
                        "registration_endpoint": "https://mcp.example.com/register",
                        "code_challenge_methods_supported": ["S256"],
                    }
                ).encode(),
            )
        if url.endswith("/register"):
            return 201, {}, json.dumps({"client_id": "app-123"}).encode()
        if url.endswith("/token"):
            form = dict(urllib.parse.parse_qsl(body.decode()))
            if (
                form["grant_type"] == "authorization_code"
                and form["code"] != "GOODCODE-123"
            ):
                return 400, {}, b'{"error":"invalid_grant"}'
            self.issued += 1
            tok = {"access_token": f"AT-{self.issued}", "expires_in": 3600}
            if form["grant_type"] == "authorization_code":
                tok["refresh_token"] = "RT-1"
            return 200, {}, json.dumps(tok).encode()
        return 404, {}, b""


@pytest.fixture(autouse=True)
def tmp_oauth(tmp_path, monkeypatch):
    monkeypatch.setattr(o, "OAUTH_DIR", tmp_path / "oauth")


def _signed_in(server):
    link = o.start("canva", URL, http=server)["link"]
    state = urllib.parse.parse_qs(urllib.parse.urlsplit(link).query)["state"][0]
    o.finish(
        "canva",
        f"http://localhost/callback?code=GOODCODE-123&state={state}",
        http=server,
    )
    return link


def test_the_link_is_a_safe_sign_in_for_the_right_app():
    s = FakeServer()
    link = o.start("canva", URL, http=s)["link"]
    q = urllib.parse.parse_qs(urllib.parse.urlsplit(link).query)
    assert link.startswith("https://mcp.example.com/authorize?")
    assert q["client_id"] == ["app-123"]
    assert q["code_challenge_method"] == ["S256"]
    assert q["redirect_uri"] == [o.REDIRECT_URI]
    assert q["scope"] == ["design:content:read"]


def test_pasting_the_whole_address_signs_in_and_files_are_private():
    s = FakeServer()
    _signed_in(s)
    st = o.status("canva")
    assert st["signed_in"] and st["renews_itself"]
    assert oct(os.stat(o.OAUTH_DIR / "canva.json").st_mode & 0o777) == "0o600"
    assert oct(os.stat(o.OAUTH_DIR).st_mode & 0o777) == "0o700"
    assert not (o.OAUTH_DIR / "canva.pending.json").exists()
    assert "access_token" not in json.dumps(st)


def test_an_address_from_an_older_link_is_refused():
    s = FakeServer()
    o.start("canva", URL, http=s)
    with pytest.raises(o.SignInError, match="older link"):
        o.finish(
            "canva", "http://localhost/callback?code=GOODCODE-123&state=WRONG", http=s
        )


def test_a_bad_code_says_why_without_repeating_it():
    s = FakeServer()
    o.start("canva", URL, http=s)
    with pytest.raises(o.SignInError) as e:
        o.finish("canva", "BADCODE-99999", http=s)
    assert "fresh link" in str(e.value) and "BADCODE" not in str(e.value)


def test_a_refused_sign_in_says_so():
    s = FakeServer()
    o.start("canva", URL, http=s)
    with pytest.raises(o.SignInError, match="refused"):
        o.finish("canva", "http://localhost/callback?error=access_denied", http=s)


def test_bearer_renews_a_token_about_to_run_out_and_keeps_the_refresh_token():
    s = FakeServer()
    _signed_in(s)
    assert o.bearer("canva", http=s) == "AT-1"
    data = json.loads((o.OAUTH_DIR / "canva.json").read_text())
    data["expires_at"] = time.time() + 10
    (o.OAUTH_DIR / "canva.json").write_text(json.dumps(data))
    assert o.bearer("canva", http=s) == "AT-2"
    assert (
        json.loads((o.OAUTH_DIR / "canva.json").read_text())["refresh_token"] == "RT-1"
    )


def test_not_signed_in_means_no_token():
    assert o.bearer("canva", http=FakeServer()) is None
    assert o.status("canva") == {"signed_in": False, "waiting": False}


def test_a_connector_that_needs_no_sign_in_says_so():
    def open_server(method, url, headers, body):
        return 200, {}, b"{}"

    assert o.start("deepwiki", "https://open.example.com/mcp", http=open_server) == {
        "ok": True,
        "needs_sign_in": False,
    }


def test_bad_names_never_become_file_paths():
    with pytest.raises(o.SignInError):
        o.start("../../etc", URL, http=FakeServer())


def test_the_client_sends_the_token_only_for_signed_in_connectors(monkeypatch):
    import sensei_mcp_client as c

    monkeypatch.setattr(o, "bearer", lambda name, http=None: "AT-9")
    signed = c._entry_headers({"oauth": True, "name": "canva", "headers": {"X": "1"}})
    plain = c._entry_headers({"name": "deepwiki", "headers": {}})
    assert signed == {"X": "1", "Authorization": "Bearer AT-9"}
    assert plain == {}
