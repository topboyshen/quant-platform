#!/usr/bin/env bash
# Run with bash test_update_qlib_data.sh. All fixtures live in a temporary
# directory. The updater sees mock transport commands and a clean environment.

set -eu
export COPYFILE_DISABLE=1

ROOT_DIR="$(cd "$(dirname "$0")" && pwd)"
SCRIPT="$ROOT_DIR/update_qlib_data.sh"
TEST_ROOT="$(mktemp -d "${TMPDIR:-/tmp}/qlib-update-test.XXXXXX")"
MOCK_DIR="$TEST_ROOT/mocks"
PASS=0
FAIL=0
SKIP=0

cleanup_suite() {
  if [ "${QLIB_TEST_KEEP_ROOT:-0}" = "1" ]; then
    printf 'TEST_ROOT_RETAINED=%s\n' "$TEST_ROOT" >&2
    return
  fi
  rm -rf -- "$TEST_ROOT"
}
trap cleanup_suite EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
trap 'exit 129' HUP

mkdir -p "$MOCK_DIR"

cat > "$MOCK_DIR/flock" <<'MOCK'
#!/usr/bin/env bash
if [ "${MOCK_LOCKED:-0}" = "1" ]; then
  exit 1
fi
exit 0
MOCK

cat > "$MOCK_DIR/exchange" <<'MOCK'
#!/usr/bin/env bash
set -eu
left="$1"
right="$2"
[ "${MOCK_EXCHANGE_FAIL:-0}" != "1" ] || exit 42
tmp="${left}.test-exchange.$$"
mv -- "$left" "$tmp"
mv -- "$right" "$left"
mv -- "$tmp" "$right"
exit 0
MOCK

cat > "$MOCK_DIR/curl" <<'MOCK'
#!/usr/bin/env bash
set -u

out=""
url=""
has_proxy=0
proxy_value=""
noproxy_value="unset"
has_continue=0
fail_without_body=0
previous=""
for arg in "$@"; do
  if [ "$previous" = "output" ]; then
    out="$arg"
    previous=""
    continue
  fi
  if [ "$previous" = "proxy" ]; then
    proxy_value="$arg"
    previous=""
    continue
  fi
  if [ "$previous" = "noproxy" ]; then
    noproxy_value="$arg"
    previous=""
    continue
  fi
  case "$arg" in
    --output|-o) previous="output" ;;
    --proxy) has_proxy=1; previous="proxy" ;;
    --noproxy) previous="noproxy" ;;
    --continue-at) has_continue=1 ;;
    --fail) fail_without_body=1 ;;
    http://*|https://*) url="$arg" ;;
    -X|--request|--data|-d)
      printf 'forbidden mutating curl option: %s\n' "$arg" >&2
      exit 90
      ;;
  esac
done

printf 'url=%s proxy=%s proxy_value=%s noproxy=<%s> continue=%s args=%s\n' "$url" "$has_proxy" "$proxy_value" "$noproxy_value" "$has_continue" "$*" >> "$MOCK_CURL_LOG"
[ -n "$out" ] || { echo "mock curl: missing output" >&2; exit 91; }

case "$url" in
  https://api.github.com/*)
    if [ "${MOCK_API_DIRECT_FAIL:-0}" = "1" ] && [ "$has_proxy" -eq 0 ]; then
      exit 7
    fi
    cp "$MOCK_RELEASE_JSON" "$out"
    ;;
  https://github.com/*/qlib_bin.tar.gz)
    if [ "${MOCK_VERIFY_TRANSPORT:-0}" = "1" ]; then
      if [ "$has_proxy" -eq 0 ]; then
        [ "$noproxy_value" = '*' ] || exit 94
      else
        [ "$proxy_value" = 'socks5h://127.0.0.1:7891' ] && [ "$noproxy_value" = '' ] || exit 95
      fi
      [ "$has_continue" -eq 1 ] && [ "$fail_without_body" -eq 1 ] || exit 96
    fi
    case "${MOCK_DOWNLOAD_MODE:-success}" in
      success|corrupt)
        cp "$MOCK_ARCHIVE" "$out"
        ;;
      zero)
        exit 7
        ;;
      truncated)
        size=$(wc -c < "$MOCK_ARCHIVE" | tr -d '[:space:]')
        keep=$((size - 1))
        dd if="$MOCK_ARCHIVE" of="$out" bs=1 count="$keep" 2>/dev/null
        ;;
      partial_fail)
        size=$(wc -c < "$MOCK_ARCHIVE" | tr -d '[:space:]')
        limit=$((size / 2))
        current=$(wc -c < "$out" 2>/dev/null | tr -d '[:space:]' || printf 0)
        if [ "$current" -lt "$limit" ]; then
          dd if="$MOCK_ARCHIVE" bs=1 skip="$current" count="$((limit - current))" 2>/dev/null >> "$out"
        fi
        exit 28
        ;;
      resume_success)
        size=$(wc -c < "$MOCK_ARCHIVE" | tr -d '[:space:]')
        current=$(wc -c < "$out" 2>/dev/null | tr -d '[:space:]' || printf 0)
        [ "$current" -le "$size" ] || exit 33
        dd if="$MOCK_ARCHIVE" bs=1 skip="$current" 2>/dev/null >> "$out"
        ;;
      direct_partial_proxy_resume|proxy_progress|proxy_stall_direct_resume)
        size=$(wc -c < "$MOCK_ARCHIVE" | tr -d '[:space:]')
        current=$(wc -c < "$out" 2>/dev/null | tr -d '[:space:]' || printf 0)
        mode="${MOCK_DOWNLOAD_MODE}"
        if [ "$mode" = proxy_stall_direct_resume ] && [ "$has_proxy" -eq 1 ]; then
          exit 7
        fi
        if [ "$mode" = proxy_progress ] && [ "$has_proxy" -eq 0 ]; then
          exit 35
        fi
        if [ "$mode" = proxy_progress ]; then
          chunk=$(((size + 1) / 2))
          remaining=$((size - current))
          [ "$chunk" -le "$remaining" ] || chunk="$remaining"
          dd if="$MOCK_ARCHIVE" bs=1 skip="$current" count="$chunk" 2>/dev/null >> "$out"
          exit 28
        fi
        if [ "$has_proxy" -eq 0 ] && [ "$current" -eq 0 ]; then
          dd if="$MOCK_ARCHIVE" bs=1 count="$((size / 3))" 2>/dev/null >> "$out"
          exit 28
        fi
        dd if="$MOCK_ARCHIVE" bs=1 skip="$current" 2>/dev/null >> "$out"
        ;;
      range_refused)
        exit 33
        ;;
      http_error)
        # Curl --fail prevents a 4xx/5xx response body poisoning the partial.
        [ "$fail_without_body" -eq 1 ] || printf 'HTTP error response body' >> "$out"
        exit 22
        ;;
      *)
        echo "mock curl: unknown download mode" >&2
        exit 92
        ;;
    esac
    ;;
  *)
    printf 'mock curl blocked unknown URL: %s\n' "$url" >&2
    exit 93
    ;;
esac
MOCK

chmod +x "$MOCK_DIR/flock" "$MOCK_DIR/exchange" "$MOCK_DIR/curl"

note_pass() {
  PASS=$((PASS + 1))
  printf 'ok %02d - %s\n' "$((PASS + SKIP))" "$1"
}

note_fail() {
  FAIL=$((FAIL + 1))
  printf 'not ok - %s\n' "$1" >&2
}

note_skip() {
  SKIP=$((SKIP + 1))
  printf 'ok %02d - %s # SKIP %s\n' "$((PASS + SKIP))" "$1" "$2"
}

assert_eq() {
  expected="$1"
  actual="$2"
  message="$3"
  if [ "$expected" = "$actual" ]; then
    return 0
  fi
  printf 'assert_eq failed: %s expected=%s actual=%s\n' "$message" "$expected" "$actual" >&2
  return 1
}

assert_file_contains() {
  file="$1"
  pattern="$2"
  grep -F "$pattern" "$file" >/dev/null 2>&1
}

make_active() {
  case_dir="$1"
  day="${2:-2024-01-02}"
  mkdir -p "$case_dir/qlib/data/cn_data/calendars" \
           "$case_dir/qlib/data/cn_data/features/OLD" \
           "$case_dir/qlib/data/cn_data/instruments" \
           "$case_dir/qlib/logs"
  printf '%s\n' "$day" > "$case_dir/qlib/data/cn_data/calendars/day.txt"
  printf 'old-feature\n' > "$case_dir/qlib/data/cn_data/features/OLD/close.day"
  printf 'OLD\t2020-01-01\t2099-12-31\n' > "$case_dir/qlib/data/cn_data/instruments/all.txt"
  printf 'old-marker\n' > "$case_dir/qlib/data/cn_data/MARKER"
  printf '2024-01-02\n' > "$case_dir/qlib/data/.tag"
}

make_archive() {
  case_dir="$1"
  day="${2:-2024-01-03}"
  fixture="$case_dir/fixture/bundle"
  mkdir -p "$fixture/calendars" "$fixture/features/NEW" "$fixture/instruments"
  printf '%s\n' "$day" > "$fixture/calendars/day.txt"
  printf 'new-feature\n' > "$fixture/features/NEW/close.day"
  printf 'NEW\t2020-01-01\t2099-12-31\n' > "$fixture/instruments/all.txt"
  printf 'new-marker\n' > "$fixture/MARKER"
  tar -czf "$case_dir/archive.tar.gz" -C "$case_dir/fixture" bundle
}

make_unsafe_path_archive() {
  case_dir="$1"
  python3 - "$case_dir/archive.tar.gz" <<'PY'
import io
import tarfile
import sys

with tarfile.open(sys.argv[1], "w:gz") as archive:
    root = tarfile.TarInfo("bundle")
    root.type = tarfile.DIRTYPE
    archive.addfile(root)
    payload = b"escape\n"
    member = tarfile.TarInfo("bundle/../../escape.txt")
    member.size = len(payload)
    archive.addfile(member, io.BytesIO(payload))
PY
}

make_symlink_archive() {
  case_dir="$1"
  python3 - "$case_dir/archive.tar.gz" <<'PY'
import tarfile
import sys

with tarfile.open(sys.argv[1], "w:gz") as archive:
    root = tarfile.TarInfo("bundle")
    root.type = tarfile.DIRTYPE
    archive.addfile(root)
    link = tarfile.TarInfo("bundle/features")
    link.type = tarfile.SYMTYPE
    link.linkname = "/tmp"
    archive.addfile(link)
PY
}

write_release_json() {
  case_dir="$1"
  tag="${2:-2024-01-03}"
  digest_override="${3:-}"
  archive="$case_dir/archive.tar.gz"
  size=$(wc -c < "$archive" | tr -d '[:space:]')
  digest=$("${QLIB_TEST_SHA256_BIN:-sha256sum}" "$archive" | awk '{print tolower($1)}')
  [ -z "$digest_override" ] || digest="$digest_override"
  python3 - "$case_dir/release.json" "$tag" "$size" "$digest" <<'PY'
import json
import sys

path, tag, size, digest = sys.argv[1:]
payload = {
    "tag_name": tag,
    "assets": [{
        "name": "qlib_bin.tar.gz",
        "size": int(size),
        "digest": f"sha256:{digest}",
        "browser_download_url": (
            "https://github.com/example/offline-fixture/releases/download/"
            f"{tag}/qlib_bin.tar.gz"
        ),
    }],
}
with open(path, "w", encoding="utf-8") as fh:
    json.dump(payload, fh)
PY
}

new_case() {
  name="$1"
  case_dir="$TEST_ROOT/$name"
  mkdir -p "$case_dir"
  make_active "$case_dir"
  make_archive "$case_dir"
  write_release_json "$case_dir"
  : > "$case_dir/curl.log"
  printf '%s\n' "$case_dir"
}

run_updater() {
  case_dir="$1"
  shift
  # Never inherit operator settings such as QLIB_LOCK_FILE or QLIB_LOG.
  env -i \
    HOME="$case_dir" PATH="$MOCK_DIR:$PATH" TMPDIR="$case_dir" \
    QLIB_REPO="example/offline-fixture" \
    QLIB_HOME="$case_dir/qlib" \
    QLIB_DATA_DIR="$case_dir/qlib/data" \
    QLIB_LOG="$case_dir/qlib/logs/update_data.log" \
    QLIB_CURL_BIN="$MOCK_DIR/curl" \
    QLIB_FLOCK_BIN="$MOCK_DIR/flock" \
    QLIB_EXCHANGE_BIN="$MOCK_DIR/exchange" \
    QLIB_SHA256_BIN="${QLIB_TEST_SHA256_BIN:-sha256sum}" \
    QLIB_RETRY_ATTEMPTS=3 \
    QLIB_RETRY_DELAY=0 \
    QLIB_CONNECT_TIMEOUT=1 \
    QLIB_API_MAX_TIME=1 \
    QLIB_DOWNLOAD_MAX_TIME=1 \
    MOCK_RELEASE_JSON="$case_dir/release.json" \
    MOCK_ARCHIVE="$case_dir/archive.tar.gz" \
    MOCK_CURL_LOG="$case_dir/curl.log" \
    "$@" \
    bash "$SCRIPT"
}

assert_old_unchanged() {
  case_dir="$1"
  assert_eq "old-marker" "$(cat "$case_dir/qlib/data/cn_data/MARKER")" "old marker" &&
  assert_eq "2024-01-02" "$(tr -d '\r\n' < "$case_dir/qlib/data/.tag")" "old tag" &&
  [ ! -e "$case_dir/qlib/data/.cn_data.rollback" ]
}

test_success() {
  case_dir=$(new_case success)
  run_updater "$case_dir" || return 1
  assert_eq "new-marker" "$(cat "$case_dir/qlib/data/cn_data/MARKER")" "new marker" || return 1
  assert_eq "2024-01-03" "$(tr -d '\r\n' < "$case_dir/qlib/data/.tag")" "new tag" || return 1
  assert_eq "2024-01-03" "$(tr -d '\r\n' < "$case_dir/qlib/data/cn_data/.qlib-release")" "embedded tag" || return 1
  [ ! -e "$case_dir/qlib/data/.cn_data.rollback" ] || return 1
  assert_file_contains "$case_dir/qlib/logs/update_data.log" "result=updated" || return 1
  if grep -E ':9090|--request|-X|--data' "$case_dir/curl.log" >/dev/null 2>&1; then
    echo "selector mutation appeared in curl calls" >&2
    return 1
  fi
}

test_direct_api_fallback() {
  case_dir=$(new_case api_fallback)
  run_updater "$case_dir" MOCK_API_DIRECT_FAIL=1 || return 1
  assert_eq "new-marker" "$(cat "$case_dir/qlib/data/cn_data/MARKER")" "fallback new marker" || return 1
  assert_file_contains "$case_dir/qlib/logs/update_data.log" "release_api=direct result=failed" || return 1
  assert_file_contains "$case_dir/qlib/logs/update_data.log" "release_api=proxy result=ok" || return 1
  assert_file_contains "$case_dir/curl.log" "proxy_value=socks5h://127.0.0.1:7891 noproxy=<>" || return 1
}

test_direct_partial_falls_back_without_environment_contamination() {
  case_dir=$(new_case explicit_transport_fallback)
  run_updater "$case_dir" MOCK_DOWNLOAD_MODE=direct_partial_proxy_resume MOCK_VERIFY_TRANSPORT=1 \
    HTTP_PROXY=http://forbidden.invalid HTTPS_PROXY=http://forbidden.invalid \
    ALL_PROXY=socks5h://forbidden.invalid NO_PROXY='*' no_proxy='*' || return 1
  assert_eq "new-marker" "$(cat "$case_dir/qlib/data/cn_data/MARKER")" "proxy resumed complete data" || return 1
  assert_file_contains "$case_dir/qlib/logs/update_data.log" "event=download_transport_fallback from=direct to=proxy" || return 1
  assert_file_contains "$case_dir/qlib/logs/update_data.log" "attempt=2 transport=proxy curl_rc=0" || return 1
  count=$(grep -c 'event=download_attempt' "$case_dir/qlib/logs/update_data.log")
  assert_eq 2 "$count" "shared attempts finish on fallback" || return 1
}

test_proxy_progress_keeps_working_route() {
  case_dir=$(new_case proxy_progress)
  run_updater "$case_dir" MOCK_DOWNLOAD_MODE=proxy_progress MOCK_VERIFY_TRANSPORT=1 || return 1
  assert_eq "new-marker" "$(cat "$case_dir/qlib/data/cn_data/MARKER")" "progressing proxy committed" || return 1
  assert_file_contains "$case_dir/qlib/logs/update_data.log" "attempt=3 transport=proxy" || return 1
  ! assert_file_contains "$case_dir/qlib/logs/update_data.log" "from=proxy to=direct"
}

test_proxy_stall_returns_to_direct() {
  case_dir=$(new_case proxy_stall)
  run_updater "$case_dir" MOCK_DOWNLOAD_MODE=proxy_stall_direct_resume MOCK_VERIFY_TRANSPORT=1 || return 1
  assert_eq "new-marker" "$(cat "$case_dir/qlib/data/cn_data/MARKER")" "resumed direct after proxy stall" || return 1
  assert_file_contains "$case_dir/qlib/logs/update_data.log" "attempt=3 transport=direct curl_rc=0" || return 1
  assert_file_contains "$case_dir/qlib/logs/update_data.log" "from=proxy to=direct" || return 1
}

test_failed_routes_preserve_partial_and_share_budget() {
  case_dir=$(new_case preserve_partial)
  if run_updater "$case_dir" MOCK_DOWNLOAD_MODE=partial_fail; then return 1; fi
  partial="$case_dir/qlib/data/.qlib-download-cache/qlib_bin.tar.gz.part"
  metadata="$case_dir/qlib/data/.qlib-download-cache/release.meta"
  partial_before=$("${QLIB_TEST_SHA256_BIN:-sha256sum}" "$partial")
  metadata_before=$("${QLIB_TEST_SHA256_BIN:-sha256sum}" "$metadata")
  for failure in range_refused http_error zero; do
    : > "$case_dir/qlib/logs/update_data.log"
    if run_updater "$case_dir" MOCK_DOWNLOAD_MODE="$failure" MOCK_VERIFY_TRANSPORT=1; then return 1; fi
    assert_old_unchanged "$case_dir" || return 1
    assert_eq "$partial_before" "$("${QLIB_TEST_SHA256_BIN:-sha256sum}" "$partial")" "partial retained for $failure" || return 1
    assert_eq "$metadata_before" "$("${QLIB_TEST_SHA256_BIN:-sha256sum}" "$metadata")" "trusted metadata retained for $failure" || return 1
    count=$(grep -c 'event=download_attempt' "$case_dir/qlib/logs/update_data.log")
    assert_eq 3 "$count" "global retry budget for $failure" || return 1
  done
}

test_zero_byte_failure() {
  case_dir=$(new_case zero_byte)
  if run_updater "$case_dir" MOCK_DOWNLOAD_MODE=zero; then
    echo "zero-byte download unexpectedly succeeded" >&2
    return 1
  fi
  assert_old_unchanged "$case_dir" || return 1
  assert_file_contains "$case_dir/qlib/logs/update_data.log" "download_incomplete actual=0" || return 1
  count=$(grep -c 'event=download_attempt' "$case_dir/qlib/logs/update_data.log")
  assert_eq "3" "$count" "bounded retry count" || return 1
}

test_exact_size_failure() {
  case_dir=$(new_case wrong_size)
  if run_updater "$case_dir" MOCK_DOWNLOAD_MODE=truncated; then
    echo "truncated download unexpectedly succeeded" >&2
    return 1
  fi
  assert_old_unchanged "$case_dir" || return 1
  assert_file_contains "$case_dir/qlib/logs/update_data.log" "download_incomplete" || return 1
}

test_cross_run_resume_survives_new_latest() {
  case_dir=$(new_case cross_run_resume)
  cp "$case_dir/archive.tar.gz" "$case_dir/archive-2024-01-03.tar.gz"

  if run_updater "$case_dir" MOCK_DOWNLOAD_MODE=partial_fail; then
    echo "partial first-night download unexpectedly succeeded" >&2
    return 1
  fi
  assert_old_unchanged "$case_dir" || return 1
  cached="$case_dir/qlib/data/.qlib-download-cache/qlib_bin.tar.gz.part"
  cached_meta="$case_dir/qlib/data/.qlib-download-cache/release.meta"
  [ -s "$cached" ] && [ -s "$cached_meta" ] || {
    echo "partial download or metadata did not survive first run" >&2
    return 1
  }
  partial_size=$(wc -c < "$cached" | tr -d '[:space:]')

  rm -rf "$case_dir/fixture" "$case_dir/archive.tar.gz"
  make_archive "$case_dir" 2024-01-04
  write_release_json "$case_dir" 2024-01-04

  run_updater "$case_dir" \
    MOCK_DOWNLOAD_MODE=resume_success \
    MOCK_ARCHIVE="$case_dir/archive-2024-01-03.tar.gz" || return 1
  assert_eq "2024-01-03" "$(tr -d '\r\n' < "$case_dir/qlib/data/.tag")" "cached release committed first" || return 1
  assert_file_contains "$case_dir/qlib/logs/update_data.log" "latest_tag=2024-01-04 selected_tag=2024-01-03 current_tag=2024-01-02 cache=resume" || return 1
  assert_file_contains "$case_dir/qlib/logs/update_data.log" "bytes_before=$partial_size" || return 1
  [ ! -e "$cached" ] && [ ! -e "$cached_meta" ] || {
    echo "validated cache was not consumed after commit" >&2
    return 1
  }

  run_updater "$case_dir" || return 1
  assert_eq "2024-01-04" "$(tr -d '\r\n' < "$case_dir/qlib/data/.tag")" "next run catches latest" || return 1
}

test_digest_failure() {
  case_dir=$(new_case wrong_digest)
  write_release_json "$case_dir" 2024-01-03 aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa
  if run_updater "$case_dir"; then
    echo "wrong digest unexpectedly succeeded" >&2
    return 1
  fi
  assert_old_unchanged "$case_dir" || return 1
  assert_file_contains "$case_dir/qlib/logs/update_data.log" "digest_mismatch" || return 1
}

test_corrupt_gzip_failure() {
  case_dir=$(new_case corrupt_gzip)
  printf 'not-a-gzip-archive\n' > "$case_dir/archive.tar.gz"
  write_release_json "$case_dir"
  if run_updater "$case_dir"; then
    echo "corrupt gzip unexpectedly succeeded" >&2
    return 1
  fi
  assert_old_unchanged "$case_dir" || return 1
  assert_file_contains "$case_dir/qlib/logs/update_data.log" "gzip_validation_failed" || return 1
}

test_unsafe_tar_path_failure() {
  case_dir=$(new_case unsafe_tar_path)
  make_unsafe_path_archive "$case_dir"
  write_release_json "$case_dir"
  if run_updater "$case_dir"; then
    echo "unsafe tar path unexpectedly succeeded" >&2
    return 1
  fi
  assert_old_unchanged "$case_dir" || return 1
  assert_file_contains "$case_dir/qlib/logs/update_data.log" "archive_member_validation_failed" || return 1
  [ ! -e "$case_dir/qlib/data/escape.txt" ] || return 1
}

test_symlink_tar_failure() {
  case_dir=$(new_case symlink_tar)
  make_symlink_archive "$case_dir"
  write_release_json "$case_dir"
  if run_updater "$case_dir"; then
    echo "symlink tar unexpectedly succeeded" >&2
    return 1
  fi
  assert_old_unchanged "$case_dir" || return 1
  assert_file_contains "$case_dir/qlib/logs/update_data.log" "archive_member_validation_failed" || return 1
}

test_missing_structure_failure() {
  case_dir=$(new_case missing_structure)
  rm -rf "$case_dir/fixture/bundle/instruments"
  tar -czf "$case_dir/archive.tar.gz" -C "$case_dir/fixture" bundle
  write_release_json "$case_dir"
  if run_updater "$case_dir"; then
    echo "missing structure unexpectedly succeeded" >&2
    return 1
  fi
  assert_old_unchanged "$case_dir" || return 1
  assert_file_contains "$case_dir/qlib/logs/update_data.log" "required_dir_missing path=instruments" || return 1
}

test_calendar_regression() {
  case_dir=$(new_case calendar_regression)
  rm -rf "$case_dir/fixture" "$case_dir/archive.tar.gz"
  make_archive "$case_dir" 2024-01-01
  write_release_json "$case_dir"
  if run_updater "$case_dir"; then
    echo "calendar regression unexpectedly succeeded" >&2
    return 1
  fi
  assert_old_unchanged "$case_dir" || return 1
  assert_file_contains "$case_dir/qlib/logs/update_data.log" "calendar_validation_failed" || return 1
}

test_current_tag_inconsistency_failure() {
  case_dir=$(new_case current_tag_inconsistent)
  printf '2024-01-01\n' > "$case_dir/qlib/data/cn_data/.qlib-release"
  if run_updater "$case_dir"; then
    echo "inconsistent active and legacy tags unexpectedly succeeded" >&2
    return 1
  fi
  assert_old_unchanged "$case_dir" || return 1
  assert_file_contains "$case_dir/qlib/logs/update_data.log" "current_tag_inconsistent" || return 1
}

test_calendar_after_release_failure() {
  case_dir=$(new_case calendar_after_release)
  rm -rf "$case_dir/fixture" "$case_dir/archive.tar.gz"
  make_archive "$case_dir" 2024-01-04
  write_release_json "$case_dir" 2024-01-03
  if run_updater "$case_dir"; then
    echo "calendar after release unexpectedly succeeded" >&2
    return 1
  fi
  assert_old_unchanged "$case_dir" || return 1
  assert_file_contains "$case_dir/qlib/logs/update_data.log" "calendar_validation_failed" || return 1
}

test_failure_before_exchange() {
  case_dir=$(new_case failure_before_exchange)
  if run_updater "$case_dir" QLIB_TEST_MODE=1 QLIB_TEST_FAILPOINT=before_swap; then
    echo "injected pre-exchange failure unexpectedly succeeded" >&2
    return 1
  fi
  assert_old_unchanged "$case_dir" || return 1
  assert_file_contains "$case_dir/qlib/logs/update_data.log" "recovery=discarded_staging" || return 1
}

test_exchange_helper_failure() {
  case_dir=$(new_case exchange_helper_failure)
  if run_updater "$case_dir" MOCK_EXCHANGE_FAIL=1; then
    echo "failed exchange helper unexpectedly succeeded" >&2
    return 1
  fi
  assert_old_unchanged "$case_dir" || return 1
  assert_file_contains "$case_dir/qlib/logs/update_data.log" "atomic_exchange_failed" || return 1
}

test_failure_after_atomic_exchange() {
  case_dir=$(new_case failure_after_exchange)
  if run_updater "$case_dir" QLIB_TEST_MODE=1 QLIB_TEST_FAILPOINT=after_exchange; then
    echo "injected post-exchange failure unexpectedly succeeded" >&2
    return 1
  fi
  assert_old_unchanged "$case_dir" || return 1
  assert_file_contains "$case_dir/qlib/logs/update_data.log" "recovery=restored_old reason=tag_not_committed" || return 1
}

test_tag_commit_failure() {
  case_dir=$(new_case tag_commit_failure)
  if run_updater "$case_dir" QLIB_TEST_MODE=1 QLIB_TEST_FAILPOINT=before_tag_commit; then
    echo "injected tag commit failure unexpectedly succeeded" >&2
    return 1
  fi
  assert_old_unchanged "$case_dir" || return 1
  assert_file_contains "$case_dir/qlib/logs/update_data.log" "injected_failpoint=before_tag_commit" || return 1
  assert_file_contains "$case_dir/qlib/logs/update_data.log" "recovery=restored_old reason=tag_not_committed" || return 1
}

test_lock_refusal() {
  case_dir=$(new_case locked)
  if run_updater "$case_dir" MOCK_LOCKED=1; then
    echo "locked run unexpectedly succeeded" >&2
    return 1
  else
    rc=$?
  fi
  assert_eq "75" "$rc" "lock exit code" || return 1
  assert_old_unchanged "$case_dir" || return 1
  assert_file_contains "$case_dir/qlib/logs/update_data.log" "result=locked action=skip" || return 1
  [ ! -s "$case_dir/curl.log" ] || return 1
}

test_real_flock_contention() (
  real_flock=$(command -v flock 2>/dev/null || true)
  [ -n "$real_flock" ] || return 77
  case_dir=$(new_case real_flock)
  # Hold the lock for precisely the lifetime of this subshell.
  exec 8>"$case_dir/qlib/data/.update.lock" || return 1
  "$real_flock" -n 8 || return 1
  if run_updater "$case_dir" QLIB_FLOCK_BIN="$real_flock" 8>&-; then
    rc=0
  else
    rc=$?
  fi
  assert_eq "75" "$rc" "real flock exit code" || return 1
  assert_old_unchanged "$case_dir" || return 1
  [ ! -s "$case_dir/curl.log" ] || return 1
)

test_real_linux_atomic_exchange() {
  [ "$(uname -s)" = "Linux" ] || return 77
  case_dir=$(new_case real_atomic_exchange)
  run_updater "$case_dir" QLIB_EXCHANGE_BIN= || return 1
  assert_eq "new-marker" "$(cat "$case_dir/qlib/data/cn_data/MARKER")" "real exchange new marker" || return 1
  assert_eq "2024-01-03" "$(tr -d '\r\n' < "$case_dir/qlib/data/.tag")" "real exchange new tag" || return 1
  [ ! -e "$case_dir/qlib/data/.cn_data.rollback" ] || return 1
}

test_term_after_exchange_restores_and_cleans() {
  case_dir=$(new_case term_after_exchange)
  pid_file="$case_dir/updater.pid"
  run_updater "$case_dir" QLIB_TEST_MODE=1 QLIB_TEST_PAUSEPOINT=after_exchange QLIB_TEST_PID_FILE="$pid_file" &
  wrapper_pid=$!
  attempts=0
  while ! grep -F 'injected_pausepoint=after_exchange' "$case_dir/qlib/logs/update_data.log" >/dev/null 2>&1; do
    if ! kill -0 "$wrapper_pid" 2>/dev/null; then
      wait "$wrapper_pid" 2>/dev/null || true
      echo "updater exited before pausepoint" >&2
      return 1
    fi
    attempts=$((attempts + 1))
    if [ "$attempts" -ge 100 ]; then
      [ -s "$pid_file" ] && kill -TERM "$(cat "$pid_file")" 2>/dev/null || true
      wait "$wrapper_pid" 2>/dev/null || true
      echo "pausepoint was not reached" >&2
      return 1
    fi
    sleep 0.05
  done
  [ -s "$pid_file" ] || { echo "updater PID file missing" >&2; return 1; }
  updater_pid=$(cat "$pid_file")
  kill -TERM "$updater_pid"
  if wait "$wrapper_pid"; then
    rc=0
  else
    rc=$?
  fi
  assert_eq "143" "$rc" "TERM exit code" || return 1
  assert_old_unchanged "$case_dir" || return 1
  if find "$case_dir/qlib/data" -maxdepth 1 -name '.qlib-update.*' -print -quit | grep -q .; then
    echo "temporary work directory survived TERM" >&2
    return 1
  fi
  assert_file_contains "$case_dir/qlib/logs/update_data.log" "recovery=restored_old reason=tag_not_committed" || return 1
}

test_interrupted_swap_recovery() {
  case_dir=$(new_case interrupted_recovery)
  mv "$case_dir/qlib/data/cn_data" "$case_dir/qlib/data/.cn_data.rollback"
  mkdir -p "$case_dir/qlib/data/cn_data/calendars" \
           "$case_dir/qlib/data/cn_data/features/NEW" \
           "$case_dir/qlib/data/cn_data/instruments"
  printf '2024-01-03\n' > "$case_dir/qlib/data/cn_data/calendars/day.txt"
  printf 'new\n' > "$case_dir/qlib/data/cn_data/features/NEW/close.day"
  printf 'NEW\n' > "$case_dir/qlib/data/cn_data/instruments/all.txt"
  printf 'uncommitted-new\n' > "$case_dir/qlib/data/cn_data/MARKER"
  printf '2024-01-03\n' > "$case_dir/qlib/data/cn_data/.qlib-release"

  if run_updater "$case_dir" MOCK_DOWNLOAD_MODE=zero; then
    echo "recovery test download unexpectedly succeeded" >&2
    return 1
  fi
  assert_old_unchanged "$case_dir" || return 1
  assert_file_contains "$case_dir/qlib/logs/update_data.log" "recovery=restored_old reason=tag_not_committed" || return 1
}

run_test() {
  local name="$1" fn="$2"
  if "$fn"; then
    note_pass "$name"
  elif [ "$?" -eq 77 ]; then
    note_skip "$name" "required platform command unavailable"
  else
    note_fail "$name"
  fi
}

run_test "valid exact-size/digest update commits" test_success
run_test "direct API failure falls back through transport proxy" test_direct_api_fallback
run_test "partial direct switches to explicit SOCKS despite inherited proxy env" test_direct_partial_falls_back_without_environment_contamination
run_test "proxy retaining progress keeps its route within shared budget" test_proxy_progress_keeps_working_route
run_test "stalled proxy switches back to direct and resumes" test_proxy_stall_returns_to_direct
run_test "Range refusal HTTP errors and dead routes retain cache with one retry budget" test_failed_routes_preserve_partial_and_share_budget
run_test "0-byte curl failure is bounded and fail-before-swap" test_zero_byte_failure
run_test "truncated asset fails exact-size validation" test_exact_size_failure
run_test "partial asset resumes across runs before chasing newer release" test_cross_run_resume_survives_new_latest
run_test "digest mismatch fails before extraction/swap" test_digest_failure
run_test "corrupt gzip fails after trusted size/digest validation" test_corrupt_gzip_failure
run_test "unsafe tar traversal path is rejected before extraction" test_unsafe_tar_path_failure
run_test "tar symlink member is rejected before extraction" test_symlink_tar_failure
run_test "missing required data structure fails closed" test_missing_structure_failure
run_test "inconsistent active and legacy tags fail closed" test_current_tag_inconsistency_failure
run_test "trading-calendar regression fails closed" test_calendar_regression
run_test "trading calendar later than release tag fails closed" test_calendar_after_release_failure
run_test "failure before atomic exchange leaves old directory" test_failure_before_exchange
run_test "exchange helper failure is propagated and fails closed" test_exchange_helper_failure
run_test "failure after atomic exchange restores old directory" test_failure_after_atomic_exchange
run_test "tag commit failure restores old directory" test_tag_commit_failure
run_test "mock flock refusal exits before API/download" test_lock_refusal
run_test "real flock contention exits before API/download" test_real_flock_contention
run_test "Linux renameat2 performs the real atomic exchange" test_real_linux_atomic_exchange
run_test "TERM after exchange restores old tree and cleans staging" test_term_after_exchange_restores_and_cleans
run_test "leftover interrupted exchange is recovered on next run" test_interrupted_swap_recovery

printf 'RESULT pass=%d skip=%d fail=%d\n' "$PASS" "$SKIP" "$FAIL"
[ "$FAIL" -eq 0 ]
