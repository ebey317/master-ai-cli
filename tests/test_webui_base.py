"""stt_server._webui_base: the Common AI panel address comes from where the
web app is really configured, never a hard-coded IP (2026-12-29)."""

import stt_server as s


def test_explicit_url_wins(tmp_path):
    assert (
        s._webui_base({"TAHUTI_WEBUI_URL": "http://x:1/"}, str(tmp_path / "none"))
        == "http://x:1"
    )


def test_host_and_port_from_the_environment(tmp_path):
    env = {"HERMES_WEBUI_HOST": "100.64.0.9", "HERMES_WEBUI_PORT": "18143"}
    assert s._webui_base(env, str(tmp_path / "none")) == "http://100.64.0.9:18143"


def test_read_from_the_web_apps_own_service_file(tmp_path):
    unit = tmp_path / "master-ai-webui.service"
    unit.write_text(
        "[Service]\nEnvironment=HERMES_WEBUI_PORT=18143\n"
        "Environment=HERMES_WEBUI_HOST=100.64.0.10\n"
    )
    assert s._webui_base({}, str(unit)) == "http://100.64.0.10:18143"


def test_listening_everywhere_means_local(tmp_path):
    env = {"HERMES_WEBUI_HOST": "0.0.0.0", "HERMES_WEBUI_PORT": "9000"}
    assert s._webui_base(env, str(tmp_path / "none")) == "http://127.0.0.1:9000"


def test_a_fresh_install_gets_the_local_default(tmp_path):
    assert s._webui_base({}, str(tmp_path / "none")) == "http://127.0.0.1:8787"
