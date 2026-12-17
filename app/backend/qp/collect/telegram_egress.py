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
SHARED = "🦄 独角兽"
INDEPENDENT = "QP-TG-Independent"
CALL_TIMEOUT = 6
FAILBACK_SECONDS = 300


def _expected_routes() -> dict[str, int]:
    routes = {PRIMARY: 17891}
    if os.getenv("QP_TELEGRAM_INDEPENDENT_ENABLED") == "1":
        routes[INDEPENDENT] = 17894
    routes.update({"QP-TG-JP": 17892, "QP-TG-SG": 17893})
    return routes


def _get(port: int, url: str = "https://api.telegram.org/") -> dict:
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
                url,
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


def _network_ok() -> bool:
    # Same URL and status as the shared fallback, only needed on an entry failure.
    return _get(ENTRY, "https://www.google.com/generate_204").get("status") == 204


def _shared_route() -> str:
    with closing(http.client.HTTPConnection(HOST, CONTROLLER, timeout=0.5)) as conn:
        conn.request("GET", "/proxies")
        with conn.getresponse() as response:
            if response.status != 200:
                raise ValueError("shared route unavailable")
            groups = json.loads(response.read(2_000_000))["proxies"]
    group = groups[SHARED]
    (hk,) = groups[PRIMARY]["all"]
    if (
        group["type"] != "Fallback"
        or group["fixed"] != ""
        or group["all"] != [hk, "jd-telegram"]
        or group["now"] not in group["all"]
        or hk in {"DIRECT", "REJECT", "jd-telegram"}
    ):
        raise ValueError("unexpected shared fallback")
    return PRIMARY if group["now"] == hk else INDEPENDENT


def _controller(method: str = "GET", target: str | None = None) -> tuple[str, str]:
    with closing(http.client.HTTPConnection(HOST, CONTROLLER, timeout=0.5)) as conn:
        body = None if target is None else json.dumps({"name": target})
        conn.request(method, SELECTOR, body=body, headers={"Content-Type": "application/json"})
        with conn.getresponse() as response:
            if method == "PUT" and response.status == 204:
                return "", ""
            if response.status != 200 or method != "GET":
                raise ValueError("selector unavailable")
            data = json.loads(response.read(8192))
            expected = list(_expected_routes())
            if isinstance(data, dict) and INDEPENDENT in expected and data.get("all") == [SHARED, *expected]:
                expected.insert(0, SHARED)
            if (
                not isinstance(data, dict)
                or data.get("type") != "Selector"
                or data.get("all") != expected
                or data.get("now") not in expected
            ):
                raise ValueError("unexpected route configuration")
            return data["now"], expected[0]


def _switch(target: str, default: str) -> None:
    _controller("PUT", target)
    if _controller() != (target, default):
        raise ValueError("selector change not confirmed")


def probe(previous: dict | None = None) -> dict:
    """Only an HTTPS response through the actual entry can establish recovery."""
    started = time.time()
    previous = previous or {}
    control_error = None
    try:
        selected, default = _controller()
    except (OSError, http.client.HTTPException, ValueError, TypeError) as exc:
        selected, default = None, PRIMARY
        control_error = type(exc).__name__
    expected = _expected_routes()
    with ThreadPoolExecutor(max_workers=len(expected) + 1) as pool:
        entry, *checks = pool.map(_measure, [ENTRY, *expected.values()])
    routes = [dict(name=name, **result) for name, result in zip(expected, checks, strict=True)]
    healthy = [r["name"] for r in routes if r["ok"]]
    carrier = PRIMARY
    if default == SHARED:
        try:
            carrier = _shared_route()
            if selected == SHARED and not entry["ok"]:
                # A native failover can finish while the four checks are running.
                # Do not pin the Bot to JD during a general relay failure.
                network_ok = _network_ok()
                entry = _get(ENTRY)
                current = _shared_route()
                carrier = current if entry["ok"] or (network_ok and current == carrier) else None
        except (OSError, http.client.HTTPException, ValueError, TypeError, KeyError) as exc:
            control_error = type(exc).__name__
            carrier = None
    since = None
    if carrier in healthy:
        if previous.get("consecutive") and (default == PRIMARY or carrier == previous.get("shared_route")):
            since = previous.get("primary_healthy_since")
        if not isinstance(since, (int, float)) or not 0 < since <= started:
            since = started
    targets = []
    if selected and carrier and not entry["ok"]:
        targets = [name for name in healthy if name != selected and (selected != SHARED or name != carrier)]
        if default == SHARED and selected != SHARED and carrier in healthy and carrier != selected:
            targets = [SHARED, *[name for name in targets if name != carrier]]
    elif selected and selected != default and since is not None and started - since >= FAILBACK_SECONDS:
        targets = [default]
    changed = None
    before = entry
    old = selected
    attempted = None
    for target in targets:
        attempted = None
        try:
            if _controller() != (selected, default):
                raise ValueError("selector changed externally")
            if selected == SHARED:
                current = _shared_route()
                if current != carrier:
                    carrier = current
                    entry = _get(ENTRY)
                    since = None
                    break
            attempted = target
            _switch(target, default)
            selected = target
            entry = _get(ENTRY)
            if entry["ok"]:
                changed = {"from": old, "to": target}
                since = None
                break
            control_error = "switch_verification_failed"
        except (OSError, http.client.HTTPException, ValueError, TypeError, KeyError) as exc:
            # A lost PUT response is ambiguous. Reconcile before any further write.
            control_error = type(exc).__name__
            try:
                selected, _ = _controller()
            except (OSError, http.client.HTTPException, ValueError, TypeError):
                selected = None
            entry = _get(ENTRY)
            since = None
            if attempted == selected == target and entry["ok"]:
                changed = {"from": old, "to": target}
            break
    if attempted and not entry["ok"] and selected == attempted and old:
        try:
            if _controller() == (selected, default):
                _switch(old, default)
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
        "shared_route": carrier if default == SHARED else None,
        "effective_route": carrier if selected == SHARED else selected,
        "healthy_routes": len(healthy),
        "independent_ok": INDEPENDENT in healthy if INDEPENDENT in expected else None,
        "degraded": bool(
            control_error
            or selected != default
            or carrier != PRIMARY
            or len(healthy) < len(expected)
            or not entry["ok"]
        ),
        "control_error": control_error,
        "switched": changed,
        "entry_before_switch": before if targets else None,
        "primary_healthy_since": since,
    }
