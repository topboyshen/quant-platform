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


def test_jd_backup_matches_ssh_forward_and_is_first_alternate(config, tmp_path):
    deploy = SCRIPT.parents[1]
    private = config.with_name("telegram-independent.yaml")
    private.write_bytes((deploy / "telegram-independent.yaml.example").read_bytes())
    private.chmod(0o640)
    out = tmp_path / "jd.yaml"
    assert run(config, "--out", out).returncode == 0
    text = out.read_text()
    line = next(line for line in text.splitlines() if line.startswith("proxies: "))
    backup = json.loads(line.removeprefix("proxies: "))[-1]
    assert backup == {"name": INDEPENDENT, "type": "http", "server": "127.0.0.1", "port": 38188, "udp": False}
    assert json.dumps([HK, INDEPENDENT, JP, SG], ensure_ascii=False) in text
    assert f"AND,((IN-PORT,17894),(DOMAIN,api.telegram.org)),{INDEPENDENT}" in text
    assert "IN-PORT,17894,REJECT" in text
    unit = (deploy / "systemd" / "qp-telegram-jd.service").read_text()
    policy = (deploy / "ssh" / "qp-telegram-jd.conf").read_text()
    assert f"-L {backup['server']}:{backup['port']}:127.0.0.1:7890" in unit
    assert "StrictHostKeyChecking=yes" in unit and "Restart=always" in unit
    assert "PermitOpen 127.0.0.1:7890" in policy and "MaxSessions 0" in policy


@pytest.fixture()
def shared(config):
    write_node(config, type="http", udp=False)
    config.write_text(
        """mixed-port: 7890
listeners:
  - {name: original, port: 7891}
proxy-providers:
  subscription-1x: {type: file, path: ./home04-relay.yaml}
  qp-global-jd: {type: file, path: ./telegram-independent.yaml}
  qp-telegram-home04: {type: file, path: ./home04-relay.yaml}
proxy-groups:
- {name: 📲 Telegram, type: fallback, use: [qp-telegram-home04]}
- {name: 🦄 独角兽, type: fallback, use: [subscription-1x, qp-global-jd]}
rules:
    - MATCH,DIRECT
"""
    )
    return config


def test_shared_default_keeps_all_fixed_probes_and_dialers(shared, tmp_path):
    candidate = tmp_path / "candidate"
    assert run(shared, "--out", candidate).returncode == 0
    text = candidate.read_text()
    selector = next(line for line in text.splitlines() if line.startswith('- {"name": "QP-Telegram"'))
    assert json.loads(selector[2:])["proxies"] == ["🦄 独角兽", HK, INDEPENDENT, JP, SG]
    assert text.count(f'"dialer-proxy": "{HK}"') == 2
    assert text.count("IN-PORT,") == 8
    for port, name in enumerate([HK, JP, SG, INDEPENDENT], start=17891):
        assert f"AND,((IN-PORT,{port}),(DOMAIN,api.telegram.org)),{name}" in text
        assert f"IN-PORT,{port},REJECT" in text
    assert "DOMAIN,api.telegram.org,QP-Telegram" in text
    assert "four restricted" in run(candidate).stdout


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("subscription-1x, qp-global-jd", "qp-global-jd, subscription-1x"),
        ("🦄 独角兽, type: fallback", "🦄 独角兽, type: select"),
        ("🦄 独角兽,", "🦄 独角兽, proxies: [DIRECT],"),
        ("🦄 独角兽,", "🦄 独角兽, include-all-providers: true,"),
        ("🦄 独角兽,", "🦄 独角兽, filter: HK,"),
        ("[qp-telegram-home04]", "[qp-telegram-home04, qp-global-jd]"),
        ("./telegram-independent.yaml", "./other.yaml"),
        ("./home04-relay.yaml", "./other.yaml"),
    ],
)
def test_shared_rejects_unexpected_members_or_providers(shared, tmp_path, old, new):
    shared.write_text(shared.read_text().replace(old, new))
    out = tmp_path / "candidate"
    result = run(shared, "--out", out)
    assert result.returncode != 0 and not out.exists()
    assert "fixture-secret" not in result.stderr + result.stdout


def test_shared_requires_the_independent_node(shared, tmp_path):
    private = write_node(shared, type="http", port=38189, udp=False)
    assert run(shared, "--out", tmp_path / "candidate").returncode != 0
    private.unlink()
    assert run(shared, "--out", tmp_path / "candidate").returncode != 0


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


DMIT_NODES = [
    {"name": "DMIT-LAX-REALITY", "type": "vless", "server": "192.0.2.10", "port": 443, "uuid": "fixture-uuid"},
    {"name": "DMIT-LAX-Hy2", "type": "hysteria2", "server": "192.0.2.10", "port": 443, "password": "fixture-secret"},
]
DMIT_GROUP = (
    "- {name: 🦄 独角兽, type: fallback, use: [subscription-1x, qp-global-jd]}",
    "- {name: 🦄 独角兽, type: fallback, use: [subscription-1x, qp-global-jd], "
    "proxies: [DMIT-LAX-REALITY, DMIT-LAX-Hy2]}",
)


def write_extra(config, nodes=None):
    path = config.with_name("dmit-relay.yaml")
    data = DMIT_NODES if nodes is None else nodes
    path.write_text(json.dumps({"proxies": data}))
    path.chmod(0o640)
    return path


@pytest.fixture()
def shared_dmit(shared):
    write_extra(shared)
    shared.write_text(shared.read_text().replace(*DMIT_GROUP))
    return shared


def test_extra_relays_append_to_proxies_without_changing_fixed_probes(shared_dmit, tmp_path):
    candidate = tmp_path / "candidate"
    result = run(shared_dmit, "--out", candidate)
    assert result.returncode == 0, result.stderr
    text = candidate.read_text()
    nodes = json.loads(
        next(line for line in text.splitlines() if line.startswith("proxies: ")).removeprefix("proxies: ")
    )
    assert [node["name"] for node in nodes] == ["QP-TG-JP", "QP-TG-SG", INDEPENDENT, *[n["name"] for n in DMIT_NODES]]
    assert nodes[-2:] == DMIT_NODES
    selector = json.loads(next(line for line in text.splitlines() if line.startswith('- {"name": "QP-Telegram"'))[2:])
    assert selector["proxies"] == ["🦄 独角兽", HK, INDEPENDENT, JP, SG]
    assert text.count("IN-PORT,") == 8
    assert "four restricted" in run(candidate).stdout


def test_extra_relay_path_can_be_explicit(shared_dmit, tmp_path):
    source = shared_dmit.with_name("dmit-relay.yaml")
    explicit = tmp_path / "private-dmit.yaml"
    source.rename(explicit)
    out = tmp_path / "candidate"
    result = run(shared_dmit, "--dmit", str(explicit), "--out", str(out))
    assert result.returncode == 0, result.stderr
    assert out.exists()


@pytest.mark.parametrize(
    "nodes",
    [
        [{"name": "DMIT-LAX-REALITY", "type": "vless", "server": "127.0.0.1", "port": 443}],
        [{"name": "DIRECT", "type": "vless", "server": "192.0.2.10", "port": 443}],
        [
            {"name": "DMIT-LAX-REALITY", "type": "vless", "server": "192.0.2.10", "port": 443},
            {"name": "DMIT-LAX-REALITY", "type": "vless", "server": "192.0.2.11", "port": 443},
        ],
        [{"name": "DMIT-LAX-REALITY", "type": "vless", "server": "192.0.2.10", "port": 443, "dialer-proxy": HK}],
        [{"name": "DMIT-LAX-REALITY", "type": "vless", "server": "192.0.2.10", "port": 70000}],
        [],
    ],
)
def test_refuses_invalid_extra_relays(shared_dmit, tmp_path, nodes):
    write_extra(shared_dmit, nodes)
    out = tmp_path / "candidate"
    result = run(shared_dmit, "--out", out)
    assert result.returncode != 0 and not out.exists()
    assert "fixture-secret" not in result.stderr + result.stdout


def test_extra_relay_file_must_be_private(shared_dmit, tmp_path):
    shared_dmit.with_name("dmit-relay.yaml").chmod(0o644)
    out = tmp_path / "candidate"
    assert run(shared_dmit, "--out", out).returncode != 0 and not out.exists()


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("proxies: [DMIT-LAX-REALITY, DMIT-LAX-Hy2]", "proxies: [DMIT-LAX-Hy2, DMIT-LAX-REALITY]"),
        ("proxies: [DMIT-LAX-REALITY, DMIT-LAX-Hy2]", "proxies: [DMIT-LAX-REALITY]"),
        (
            "proxies: [DMIT-LAX-REALITY, DMIT-LAX-Hy2]",
            "proxies: [DMIT-LAX-REALITY, DMIT-LAX-Hy2], filter: HK",
        ),
    ],
)
def test_shared_rejects_mismatched_extra_relays(shared_dmit, tmp_path, old, new):
    shared_dmit.write_text(shared_dmit.read_text().replace(old, new))
    out = tmp_path / "candidate"
    assert run(shared_dmit, "--out", out).returncode != 0 and not out.exists()


def test_extra_relay_file_requires_matching_shared_members(shared, tmp_path):
    write_extra(shared)
    out = tmp_path / "candidate"
    assert run(shared, "--out", out).returncode != 0 and not out.exists()
