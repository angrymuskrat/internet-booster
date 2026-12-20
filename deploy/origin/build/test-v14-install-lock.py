"""Run in a v14 container: release the install lock despite a live child."""
import pathlib
import re
import subprocess
import sys

source = pathlib.Path(sys.argv[1]).read_text()
functions = []
for name in ("set_lock", "remove_lock"):
    match = re.search(r"^function " + name + r"\(\) \{.*?^\}", source, re.M | re.S)
    assert match, f"Missing upstream function: {name}"
    functions.append(match.group())

script = r'''
set -eu
lockdir=$(mktemp -d)
sleeper=
cleanup() {
    if [ -n "$sleeper" ]; then kill "$sleeper" 2>/dev/null || true; wait "$sleeper" 2>/dev/null || true; fi
    rm -f "$lockdir/test.lock"
    rmdir "$lockdir"
}
trap cleanup EXIT
lock_file() { printf '%s/test.lock' "$lockdir"; }
error() { printf '%s\n' "$*" >&2; }
FUNCTIONS
set_lock test
sleep 30 &
sleeper=$!
if flock -n "$lockdir/test.lock" true; then
    echo 'FAIL: concurrent installation acquired an active lock' >&2
    exit 1
fi
remove_lock test
kill -0 "$sleeper"
if ! flock -n "$lockdir/test.lock" true; then
    echo 'FAIL: completed installation left its lock held by a child' >&2
    exit 1
fi
echo 'PASS: active install excluded; completed install released with live child'
'''
raise SystemExit(subprocess.run(["bash", "-c", script.replace("FUNCTIONS", "\n".join(functions))]).returncode)
