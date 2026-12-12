"""Run with the same system Python and PyYAML as the installed service."""

import contextlib
import fcntl
import io
import json
import os
import runpy
import ssl
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

SCRIPT = Path(__file__).resolve().parents[1] / "bin" / "qp-telegram-subscription-refresh"
refresh = runpy.run_path(str(SCRIPT))
HOST = refresh["HOST"]
TARGET = refresh["PATH"] + "?token=sample-private-token&np=1&target=clashmeta"
URL = "https://" + HOST + TARGET
NODE = {
    "name": "🇭🇰 香港家宽 04丨1x HK",
    "type": "ss",
    "server": "relay.invalid",
    "port": 443,
    "cipher": "aes-256-gcm",
    "password": "sample-private-password",
    "udp": True,
    "plugin": "obfs",
    "plugin-opts": {"host": "cover.invalid", "mode": "http"},
}


def profile_bytes(**fields):
    return json.dumps(fields, ensure_ascii=False).encode()


class Response(io.BytesIO):
    def __init__(self, body=b"", status=200, **headers):
        super().__init__(body)
        self.status = status
        self.getheader = headers.get


class SubscriptionRefreshTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.secret = Path(tmp.name) / "credential"
        self.secret.write_text(URL + "\n")
        self.secret.chmod(0o640)
        self.candidate = Path(tmp.name) / "candidate.yaml"
        self.candidate.write_bytes(b"old")
        os.utime(self.candidate, (1, 1))

    def call(self, response=None, check_age=False):
        output = io.StringIO()
        conn = Mock()
        if isinstance(response, Exception):
            conn.getresponse.side_effect = response
        else:
            conn.getresponse.return_value = response
        with (
            patch("http.client.HTTPSConnection", return_value=conn) as make,
            contextlib.redirect_stdout(output),
            contextlib.redirect_stderr(output),
        ):
            code = refresh["run"](check_age, self.secret, self.candidate)
        self.assertNotIn("sample-private", output.getvalue())
        return code, output.getvalue(), make, conn

    def assert_preserved(self):
        self.assertEqual(self.candidate.read_bytes(), b"old")
        self.assertEqual(self.candidate.stat().st_mtime, 1)
        self.assertFalse(list(self.candidate.parent.glob(".candidate-*")))

    def test_only_node_data_in_private_atomic_candidate(self):
        hosts = {"relay.invalid": "entry.invalid", "entry.invalid": "end.invalid", "other.invalid": "127.0.0.1"}
        doc = profile_bytes(proxies=[NODE], hosts=hosts, listeners=[{"port": 3333}], rules=["MATCH,DIRECT"],
                            dns={"listen": "127.0.0.1:7874", "proxy-server-nameserver": ["udp://127.0.0.1:7874"]})
        code, out, make, conn = self.call(Response(doc))
        self.assertEqual(code, 0, out)
        self.assertIn("http_status=200 nodes=1 host_aliases=2 dns=local profile_dns=discarded", out)
        self.assertEqual(json.loads(self.candidate.read_bytes()),
                         {"proxies": [NODE], "hosts": {"relay.invalid": "entry.invalid", "entry.invalid": "end.invalid"}})
        self.assertEqual(self.candidate.stat().st_mode & 0o777, 0o600)
        args, kwargs = make.call_args
        self.assertEqual(args, ("127.0.0.1", 7890))
        self.assertEqual(kwargs["context"].verify_mode, ssl.CERT_REQUIRED)
        self.assertTrue(kwargs["context"].check_hostname)
        conn.set_tunnel.assert_called_once_with(HOST, 443)
        self.assertEqual(conn.request.call_args.args, ("GET", TARGET))
        self.assertTrue(conn.close.called)

    def test_redirect_http_errors_and_invalid_response_preserve_cache(self):
        for response, error in [
            (Response(status=302, Location="https://other.invalid"), "http_302"),
            (Response(status=307, Location=URL), "http_307"),
            (Response(status=401), "http_401"),
            (Response(status=503), "http_503"),
            (ssl.SSLCertVerificationError("sample-private-token"), "SSLCertVerificationError"),
            (Response(b"proxies: []"), "node_list"),
            (Response(b"invalid: [sample-private-token"), "ParserError"),
            (Response(b"proxies: &x [*x]"), "yaml_alias"),
            (Response(b"proxies: []\nproxies: []"), "duplicate_key"),
            (Response(b"code: error", **{"Content-Length": "1000"}), "response_size"),
            (Response(b"x" * (refresh["MAX_BYTES"] + 1)), "response_size"),
            (Response(**{"Content-Length": "99999999"}), "response_size"),
        ]:
            with self.subTest(error=error):
                code, out, make, conn = self.call(response)
                self.assertEqual(code, 1)
                self.assertIn(error, out)
                self.assertIn("candidate_age_seconds=", out)
                make.assert_called_once()
                self.assertEqual(conn.request.call_count, 1)
                self.assert_preserved()

    def test_invalid_or_unsafe_node_preserves_cache(self):
        for changes in [
            {"dialer-proxy": "DIRECT"},
            {"plugin-opts": {"mode": "http", "host": "cover.invalid", "command": "unexpected"}},
            {"port": True},
            {"port": 0},
            {"server": "host.invalid/path"},
            {"password": ""},
            {"type": "file"},
        ]:
            with self.subTest(keys=changes.keys()):
                body = profile_bytes(proxies=[dict(NODE, **changes)])
                self.assertEqual(self.call(Response(body))[0], 1)
                self.assert_preserved()
        body = profile_bytes(proxies=[NODE, NODE])
        self.assertIn("duplicate_node", self.call(Response(body))[1])
        self.assert_preserved()

    def test_inapplicable_or_unsafe_endpoint_alias_keeps_prior_candidate(self):
        for hosts, error in [
            ({"relay.invalid": ["alias.invalid"]}, "node_host"),
            ({"relay.invalid": "alias.invalid", "alias.invalid": "relay.invalid"}, "host_alias_cycle"),
            ({"relay.invalid": "127.0.0.1"}, "node_local_endpoint"),
            ({"relay.invalid": "0x7f.0.0.0x1"}, "node_domain"),
            ({"relay.invalid": "https://other.invalid"}, "node_domain"),
            ({"+.invalid": "alias.invalid"}, "unsupported_node_host_pattern"),
            ({"*.invalid": "alias.invalid"}, "unsupported_node_host_pattern"),
        ]:
            with self.subTest(error=error):
                code, out, _, _ = self.call(Response(profile_bytes(proxies=[NODE], hosts=hosts)))
                self.assertEqual(code, 1)
                self.assertIn(error, out)
                self.assert_preserved()

    def test_concurrent_fetch_and_failed_replace_preserve_cache(self):
        lock = os.open(self.candidate.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            code, out, make, _ = self.call()
            self.assertEqual(code, 1)
            self.assertIn("BlockingIOError", out)
            make.assert_not_called()
        finally:
            os.close(lock)
        with patch("os.replace", side_effect=OSError("sample-private-password")):
            self.assertEqual(self.call(Response(profile_bytes(proxies=[NODE])))[0], 1)
        self.assert_preserved()

    def test_credential_validation_precedes_network(self):
        for url in [
            URL.replace("https:", "http:"),
            URL.replace(HOST, HOST + ".invalid"),
            URL.replace(HOST, HOST + "@other.invalid"),
            URL.replace(HOST, "login@" + HOST),
            URL.replace(HOST, HOST + ":444"),
            URL.replace("bolster", "other"),
            URL.replace("np=1", "token=another"),
            URL.replace("target=clashmeta", "target=other"),
            URL + "#fragment",
            URL + "\nInjected",
        ]:
            self.secret.write_text(url)
            code, _, make, _ = self.call()
            self.assertEqual(code, 1)
            make.assert_not_called()
        self.secret.write_text(URL)
        self.secret.chmod(0o644)
        self.assertIn("credential_permissions", self.call()[1])
        self.assert_preserved()

    def test_check_age_requires_recent_success_and_is_offline(self):
        for timestamp, expected in [(time.time() - refresh["MAX_AGE"] - 1, 1), (time.time(), 0)]:
            os.utime(self.candidate, (timestamp, timestamp))
            code, _, make, _ = self.call(check_age=True)
            self.assertEqual(code, expected)
            make.assert_not_called()
        self.candidate.unlink()
        code, out, make, _ = self.call(check_age=True)
        self.assertEqual(code, 1)
        self.assertIn("missing", out)
        make.assert_not_called()


if __name__ == "__main__":
    unittest.main()
