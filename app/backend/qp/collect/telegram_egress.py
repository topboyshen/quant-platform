"""Measure the actual Telegram HTTP proxy and its candidate routes, without any Bot API credential."""

from __future__ import annotations

import http.client
import json
import os
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing

# Only this selector is writable. The controller and test listeners are loopback-only.
HOST = "127.0.0.1"
CONTROLLER = 9090
ENTRY = 7890
SELECTOR = "/proxies/QP-Telegram"
PRIMARY = "📲 Telegram"
INDEPENDENT = "QP-TG-Independent"
CALL_TIMEOUT = 6
FAILBACK_SECONDS = 300


def _expected_routes() -> dict[str, int]:
    routes = {PRIMARY: 17891}
    if os.getenv("QP_TELEGRAM_INDEPENDENT_ENABLED") == "1":
        routes[INDEPENDENT] = 17894
    routes.update({"QP-TG-JP": 17892, "QP-TG-SG": 17893})
    return routes


def _get(port: int) -> dict:
    # curl's total deadline covers CONNECT, TLS and slow headers together. No
    # redirects, ambient proxy exclusions, curlrc, response bodies or secrets.
    started = time.monotonic()
    try:
        proc = subprocess.run(
            [
                "/usr/bin/curl",
                "--disable",
                "--silent",
                "--noproxy",
                "",
                "--proxy",
                f"http://{HOST}:{port}",
                "--max-time",
                str(CALL_TIMEOUT),
                "--output",
                "/dev/null",
                "--write-out",
                "%{http_code}",
                "https://api.telegram.org/",
            ],
            capture_output=True,
            text=True,
            timeout=CALL_TIMEOUT + 1,
        )
        if proc.returncode:
            result = {"ok": False, "error": f"curl_{proc.returncode}"}
        else:
            status = int(proc.stdout)
            result = {"ok": 200 <= status < 400, "status": status}
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        result = {"ok": False, "error": type(exc).__name__}
    return {**result, "ms": round(1000 * (time.monotonic() - started))}


def _measure(port: int) -> dict:
    first = _get(port)
    if first["ok"] or first.get("error") == "curl_60":
        return first
    time.sleep(1)
    last = _get(port)
    return {**last, "attempts": 2, "first_error": first.get("error", first.get("status")), "first_ms": first["ms"]}


def _controller(method: str = "GET", target: str | None = None) -> str:
    with closing(http.client.HTTPConnection(HOST, CONTROLLER, timeout=0.5)) as conn:
        body = None if target is None else json.dumps({"name": target})
        conn.request(method, SELECTOR, body=body, headers={"Content-Type": "application/json"})
        with conn.getresponse() as response:
            if method == "PUT" and response.status == 204:
                return ""
            if response.status != 200 or method != "GET":
                raise ValueError("selector unavailable")
            data = json.loads(response.read(8192))
            expected = _expected_routes()
            if (
                not isinstance(data, dict)
                or data.get("type") != "Selector"
                or data.get("all") != list(expected)
                or data.get("now") not in expected
            ):
                raise ValueError("unexpected route configuration")
            return data["now"]


def _switch(target: str) -> None:
    _controller("PUT", target)
    if _controller() != target:
        raise ValueError("selector change not confirmed")


def probe(previous: dict | None = None) -> dict:
    """Only an HTTPS response through the actual entry can establish recovery."""
    started = time.time()
    previous = previous or {}
    control_error = None
    try:
        selected = _controller()
    except (OSError, http.client.HTTPException, ValueError, TypeError) as exc:
        selected = None
        control_error = type(exc).__name__
    expected = _expected_routes()
    with ThreadPoolExecutor(max_workers=len(expected) + 1) as pool:
        entry, *checks = pool.map(_measure, [ENTRY, *expected.values()])
    routes = [dict(name=name, **result) for name, result in zip(expected, checks, strict=True)]
    healthy = [r["name"] for r in routes if r["ok"]]
    since = None
    if PRIMARY in healthy:
        since = previous.get("primary_healthy_since") if previous.get("consecutive") else None
        if not isinstance(since, (int, float)) or not 0 < since <= started:
            since = started
    targets = []
    if selected and not entry["ok"]:
        targets = [name for name in healthy if name != selected]
    elif selected and selected != PRIMARY and since is not None and started - since >= FAILBACK_SECONDS:
        targets = [PRIMARY]
    changed = None
    before = entry
    old = selected
    attempted = None
    for target in targets:
        attempted = None
        try:
            if _controller() != selected:
                raise ValueError("selector changed externally")
            attempted = target
            _switch(target)
            selected = target
            entry = _get(ENTRY)
            if entry["ok"]:
                changed = {"from": old, "to": target}
                since = None
                break
            control_error = "switch_verification_failed"
        except (OSError, http.client.HTTPException, ValueError, TypeError) as exc:
            # A lost PUT response is ambiguous. Reconcile before any further write.
            control_error = type(exc).__name__
            try:
                selected = _controller()
            except (OSError, http.client.HTTPException, ValueError, TypeError):
                selected = None
            entry = _get(ENTRY)
            since = None
            if attempted == selected == target and entry["ok"]:
                changed = {"from": old, "to": target}
            break
    if attempted and not entry["ok"] and selected == attempted and old:
        try:
            if _controller() == selected:
                _switch(old)
                selected = old
            else:
                selected = None
        except (OSError, http.client.HTTPException, ValueError, TypeError) as exc:
            selected = None
            control_error = type(exc).__name__
        entry = _get(ENTRY)
        since = None
    return {
        **entry,
        "routes": routes,
        "selected": selected,
        "healthy_routes": len(healthy),
        "independent_ok": INDEPENDENT in healthy if INDEPENDENT in expected else None,
        "degraded": bool(control_error or selected != PRIMARY or len(healthy) < len(expected) or not entry["ok"]),
        "control_error": control_error,
        "switched": changed,
        "entry_before_switch": before if targets else None,
        "primary_healthy_since": since,
    }
