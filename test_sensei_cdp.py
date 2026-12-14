"""The Sensei browser tools work with no Chrome extension (2026-12-14).

Drives the real MCP tool handlers with SENSEI_BROWSER_BACKEND=cdp against a
local page, in a headless window. Before this backend existed every one of
these calls timed out waiting for the extension.
"""

import json
import os
import sys
import tempfile
from pathlib import Path

os.environ["SENSEI_BROWSER_BACKEND"] = "cdp"
os.environ["SENSEI_CDP_HEADLESS"] = "1"
os.environ["SENSEI_CDP_PROFILE"] = tempfile.mkdtemp(prefix="sensei_cdp_test_")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import pytest  # noqa: E402

import sensei_cdp  # noqa: E402
import sensei_mcp_server as mcp  # noqa: E402

PAGE = """<!doctype html><title>Apply</title>
<h1>Job application</h1>
<label for=n>Full name</label><input id=n>
<input placeholder="Email address" id=e>
<button onclick="document.getElementById('out').textContent='sent '+n.value; console.log('submitted')">Submit</button>
<p id=out></p><a href="#two">Next page</a>"""


def _text(res):
    return res["content"][0]["text"]


@pytest.fixture(scope="module")
def url():
    d = Path(tempfile.mkdtemp())
    (d / "apply.html").write_text(PAGE)
    yield (d / "apply.html").as_uri()
    sensei_cdp.close()


def test_open_read_fill_click_without_extension(url):
    assert '"backend": "cdp"' in _text(mcp.tool_browse({"url": url}))
    assert "Job application" in _text(mcp.tool_read({}))
    # Found the way a person names them: by label, by placeholder, by button text.
    assert '"ok": true' in _text(mcp.tool_fill({"where": "Full name", "text": "Lijah"}))
    assert '"ok": true' in _text(mcp.tool_fill({"where": "Email address", "text": "x@y.z"}))
    assert '"ok": true' in _text(mcp.tool_click({"what": "Submit"}))
    assert _text(mcp.tool_js_eval({"code": "document.getElementById('out').textContent"})) == "sent Lijah"


def test_console_and_screenshot(url):
    mcp.tool_browse({"url": url})
    mcp.tool_fill({"where": "Full name", "text": "A"})
    mcp.tool_click({"what": "Submit"})
    assert "submitted" in _text(mcp.tool_console_logs({"pattern": "submit"}))
    shot = _text(mcp.tool_screenshot({}))
    assert shot.startswith("screenshot saved: ")
    png = Path(shot.split(": ", 1)[1])
    assert png.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"


def test_tabs_open_switch_close(url):
    mcp.tool_tab_create({"url": url})
    tabs = json.loads(_text(mcp.tool_tab_list({})))["result"]["tabs"]
    assert len(tabs) >= 2
    first = tabs[0]["id"]
    assert '"ok": true' in _text(mcp.tool_tab_switch({"tab_id": str(first)}))
    last = tabs[-1]["id"]
    assert '"ok": true' in _text(mcp.tool_tab_close({"tab_id": str(last)}))
    left = json.loads(_text(mcp.tool_tab_list({})))["result"]["tabs"]
    assert last not in [t["id"] for t in left]


def test_missing_element_is_reported_not_crashed(url):
    mcp.tool_browse({"url": url})
    out = _text(mcp.tool_click({"what": "Button that does not exist"}))
    assert '"ok": false' in out and "nothing on the page matches" in out


def test_chrome_pages_stay_off_limits(url):
    assert "off-limits" in _text(mcp.tool_browse({"url": "chrome://settings"}))
