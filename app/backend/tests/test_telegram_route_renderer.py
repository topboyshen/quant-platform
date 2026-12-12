"""Run the deployed route generator on local synthetic providers."""

import json
import subprocess
from pathlib import Path

import pytest

pytestmark = pytest.mark.assets
SCRIPT = Path(__file__).resolve().parents[2] / "deploy" / "bin" / "qp-telegram-routes"
HK, JP, SG, INDEPENDENT = "📲 Telegram", "QP-TG-JP", "QP-TG-SG", "QP-TG-Independent"


def run(config, *extra):
    return subprocess.run(
        [str(SCRIPT), "--config", str(config), "--provider", str(config.with_name("subscription.yaml")), *extra],
        capture_output=True,
        text=True,
        check=False,
    )


@pytest.fixture()
def config(tmp_path):
    base = tmp_path / "config.yaml"
    base.write_text(
        "mixed-port: 7890\nlisteners:\n  - {name: original, port: 7891}\nproxy-groups:\n- name: 📲 Telegram\n"
        "  type: select\n  use: [home04]\nrules:\n    - MATCH,DIRECT\n"
    )
    nodes = [
        {"type": "ss", "name": f"{label} 01丨1x {alias}", "password": "fixture-secret"}
        for label, alias in [("🇯🇵 日本", "JP"), ("🇸🇬 新加坡", "SG")]
    ]
    (tmp_path / "subscription.yaml").write_text(json.dumps({"proxies": nodes}, ensure_ascii=False))
    (tmp_path / "home04-relay.yaml").write_text(json.dumps({"proxies": [{"server": "127.0.0.1", "port": 38187}]}))
    return base


def write_node(config, **overrides):
    path = config.with_name("telegram-independent.yaml")
    node = {"type": "socks5", "name": "second-tunnel", "server": "127.0.0.1", "port": 38188, **overrides}
    path.write_text(json.dumps({"proxies": [node]}))
    path.chmod(0o640)
    return path


def test_existing_and_independent_overlays(config, tmp_path):
    old = tmp_path / "old.yaml"
    assert run(config, "--out", old).returncode == 0
    assert "three restricted" in run(old).stdout
    assert INDEPENDENT not in old.read_text()
    new = tmp_path / "new.yaml"
    private = write_node(config)
    assert run(old, "--out", new).returncode == 0
    assert new.stat().st_mode & 0o777 == 0o600
    text = new.read_text()
    proxies = next(line for line in text.splitlines() if line.startswith("proxies: "))
    nodes = json.loads(proxies.removeprefix("proxies: "))
    assert nodes[-1] == {"type": "socks5", "name": INDEPENDENT, "server": "127.0.0.1", "port": 38188}
    assert [node["dialer-proxy"] for node in nodes[:-1]] == [HK, HK]
    assert json.dumps([HK, INDEPENDENT, JP, SG], ensure_ascii=False) in text
    for port, name in enumerate([HK, JP, SG, INDEPENDENT], start=17891):
        assert f"AND,((IN-PORT,{port}),(DOMAIN,api.telegram.org)),{name}" in text
        assert f"IN-PORT,{port},REJECT" in text
    assert "four restricted" in run(new).stdout
    private.unlink()
    assert run(new).returncode != 0


@pytest.mark.parametrize(
    "overrides",
    [
        {"server": "[::ffff:127.0.0.1]", "port": 38187},
        {"server": "LOCALHOST.", "port": 7890},
        {"port": 7891},
        {"port": 17894},
        {"dialer-proxy": HK},
        {"skip-cert-verify": True},
    ],
)
def test_refuses_shared_or_unsafe_provider(config, tmp_path, overrides):
    write_node(config, **overrides)
    out = tmp_path / "new.yaml"
    result = run(config, "--out", out)
    assert result.returncode != 0 and not out.exists()
    assert "fixture-secret" not in result.stderr + result.stdout


def test_refuses_world_readable_provider(config, tmp_path):
    write_node(config).chmod(0o644)
    assert run(config, "--out", tmp_path / "candidate").returncode != 0


@pytest.mark.parametrize("kind", ["socks5", "http"])
@pytest.mark.parametrize("tls", [False, "true", True])
def test_remote_credentials_require_tls(config, tmp_path, kind, tls):
    write_node(config, type=kind, server="relay.invalid", password="fixture-secret", tls=tls)
    result = run(config, "--out", tmp_path / "candidate")
    assert (result.returncode == 0) == (tls is True)
    assert "fixture-secret" not in result.stderr + result.stdout


@pytest.mark.parametrize("mode", ["tls", "http"])
def test_direct_ss_obfs_options_survive_render_and_verify(config, tmp_path, mode):
    opts = {"mode": mode, "host": "relay.example.invalid"}
    private = write_node(
        config,
        type="ss",
        server="192.0.2.17",
        cipher="aes-256-gcm",
        password="fixture-secret",
        plugin="obfs",
        **{"plugin-opts": opts},
    )
    out = tmp_path / "candidate"
    assert run(config, "--out", out).returncode == 0
    line = next(line for line in out.read_text().splitlines() if line.startswith("proxies: "))
    node = json.loads(line.removeprefix("proxies: "))[-1]
    assert node == {**json.loads(private.read_text())["proxies"][0], "name": INDEPENDENT}
    assert run(out).returncode == 0


@pytest.mark.parametrize(
    "plugin_fields",
    [
        {"plugin": "external-tool", "plugin-opts": {"mode": "tls"}},
        {"plugin-opts": {"mode": "http"}},
        {"plugin": "obfs", "plugin-opts": {"mode": "other"}},
        {"plugin": "obfs", "plugin-opts": {"mode": "http", "host": "example.invalid\r\nInvalid"}},
        {"plugin": "obfs", "plugin-opts": {"mode": "tls", "dialer-proxy": HK}},
        {"plugin": "obfs", "plugin-opts": {"mode": "tls"}, "dialer-proxy": HK},
    ],
)
def test_refuses_invalid_obfs_or_chained_ss(config, tmp_path, plugin_fields):
    write_node(config, type="ss", cipher="aes-256-gcm", password="fixture-secret", **plugin_fields)
    out = tmp_path / "candidate"
    result = run(config, "--out", out)
    assert result.returncode != 0 and not out.exists()
    assert "fixture-secret" not in result.stderr + result.stdout
