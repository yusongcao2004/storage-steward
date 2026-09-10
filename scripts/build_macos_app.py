"""Build a local Finder launcher. Generated app bundles are deliberately not published."""
from pathlib import Path
import subprocess
import sys

if sys.platform != 'darwin':
    raise SystemExit('The Finder launcher requires macOS.')
root = Path(__file__).resolve().parent.parent
target = root / 'build/Storage Steward.app'
if target.exists():
    raise SystemExit('Launcher already exists. It can be used directly; no overwrite performed.')
target.parent.mkdir(exist_ok=True)
subprocess.run(['/usr/bin/osacompile', '-o', str(target), str(root / 'scripts/launcher.applescript')], check=True)
print('Double-click this application in Finder:', target)

