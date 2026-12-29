#!/usr/bin/env bash
set -euo pipefail
umask 077

readonly UNIT="${1:?failed unit required}"
readonly STATE_ROOT="${LEDGER_ALERT_STATE_ROOT:-/var/lib/research-ledger-alert}"
readonly COOLDOWN="${LEDGER_ALERT_COOLDOWN_SECONDS:-3600}"

[[ "$UNIT" =~ ^[A-Za-z0-9_.@:-]+$ ]] || { printf 'invalid unit name\n' >&2; exit 2; }
[[ "$COOLDOWN" =~ ^[0-9]+$ ]] || { printf 'invalid cooldown\n' >&2; exit 2; }
install -d -m 0700 "$STATE_ROOT"
safe_unit="${UNIT//[^A-Za-z0-9_.-]/_}"
exec 9>"$STATE_ROOT/$safe_unit.lock"
flock -n 9 || exit 0
now="$(date +%s)"
last=0
[[ -f "$STATE_ROOT/$safe_unit.last" ]] && read -r last < "$STATE_ROOT/$safe_unit.last"
[[ "$last" =~ ^[0-9]+$ ]] || last=0
if (( now - last < COOLDOWN )); then
  exit 0
fi

message="Research Ledger 告警｜$(date '+%Y-%m-%d %H:%M:%S %Z')
单元：$UNIT
状态：失败或业务停摆检查未通过
主机：$(hostname)
请检查：journalctl -u $UNIT"

if [[ "${ALERT_DRY_RUN:-0}" == "1" ]]; then
  printf '%s\n' "$message"
  exit 0
fi
# Use the installed launcher so Hermes selects the interpreter for its current dependencies.
hermes_command=("${HERMES_BIN:-/home/ubuntu/.local/bin/hermes}")
if [[ -n "${HERMES_PYTHON:-}" ]]; then
  hermes_command=("$HERMES_PYTHON" -m hermes_cli.main)
fi
[[ -x "${hermes_command[0]}" ]] || { printf 'Hermes executable unavailable\n' >&2; exit 1; }
send_out="$STATE_ROOT/.$safe_unit.send.json"
trap 'rm -f -- "$send_out"' EXIT
send_status=0
printf '%s\n' "$message" | HERMES_DISABLE_LAZY_INSTALLS="${HERMES_DISABLE_LAZY_INSTALLS:-1}" \
  timeout 60 "${hermes_command[@]}" send --to telegram --file - --json >"$send_out" || send_status=$?

# Hermes exits zero for skipped sends too. A timeout can count only if the
# launcher already wrote a successful receipt with a positive Telegram ID.
if ! message_id="$(python3 -c 'import json, sys
try:
    receipt = json.load(sys.stdin)
except ValueError:
    sys.exit(1)
if (
    sys.argv[1] not in ("0", "124")
    or not isinstance(receipt, dict)
    or receipt.get("success") is not True
    or receipt.get("skipped")
    or "error" in receipt
):
    sys.exit(1)
value = str(receipt.get("message_id"))
valid = value.isascii() and value.isdecimal() and bool(value.lstrip("0"))
if sys.argv[1] == "124" and not valid:
    sys.exit(1)
print(value if valid else "unknown")' "$send_status" <"$send_out")"; then
  printf 'Hermes alert delivery unconfirmed (exit=%d)\n' "$send_status" >&2
  exit 1
fi
if (( send_status == 124 )); then
  printf 'Hermes timed out after Telegram confirmed delivery (exit=124)\n' >&2
fi

printf '%s message_id=%s\n' "$now" "$message_id" >> "$STATE_ROOT/$safe_unit.receipts" || true
printf 'research-ledger alert sent unit=%s message_id=%s\n' "$UNIT" "$message_id"
tmp="$STATE_ROOT/.$safe_unit.last.tmp"
printf '%s\n' "$now" > "$tmp"
chmod 0600 "$tmp"
mv -T "$tmp" "$STATE_ROOT/$safe_unit.last"
