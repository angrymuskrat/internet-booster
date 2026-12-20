"""Release the shared flock before closing an inherited descriptor."""
from pathlib import Path

path = Path('/opt/hiddify-manager/scripts/common/utils.sh')
source = path.read_text()
old = '    # Closing the descriptor is what releases the lock.\n    exec {HIDDIFY_LOCK_FD}>&-'
new = '    # Daemons inherit this descriptor; unlock the shared open-file description first.\n    flock -u "$HIDDIFY_LOCK_FD"\n    exec {HIDDIFY_LOCK_FD}>&-'
assert source.count(old) == 1, 'Upstream lock implementation changed; review before building'
path.write_text(source.replace(old, new))
