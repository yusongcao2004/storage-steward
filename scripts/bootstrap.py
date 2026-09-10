"""Create a per-user runtime without installing a daemon or modifying system Python."""
import argparse
import os
from pathlib import Path
import shutil
import subprocess
import sys
import venv


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--runtime', type=Path, default=Path.home() / 'Documents/Codex/StorageStewardRuntime')
    parser.add_argument('--update', action='store_true', help='Explicitly allow updating an existing runtime')
    parser.add_argument('--dev', action='store_true', help='Also install the test dependency')
    args = parser.parse_args()
    if sys.platform != 'darwin' or sys.version_info < (3, 12):
        parser.error('macOS and Python 3.12 or newer are required')
    root = Path(__file__).resolve().parent.parent
    runtime = args.runtime.expanduser().resolve()
    python = runtime / 'venv/bin/python'
    if python.exists() and not args.update:
        parser.error('Runtime already exists. Use it as-is, or explicitly pass --update to change its dependencies.')
    runtime.mkdir(parents=True, exist_ok=True, mode=0o700)
    if not python.exists():
        venv.EnvBuilder(with_pip=True).create(runtime / 'venv')
    deps = ['-r', str(root / 'requirements.txt')]
    if args.dev:
        deps += ['pytest==9.1.1']
    subprocess.run([str(python), '-m', 'pip', 'install', *deps], check=True)
    if not shutil.which('rclone') and not (runtime / 'bin/rclone').is_file():
        print('Local files are ready. For cloud storage, separately install rclone: https://rclone.org/install/')
    print('Runtime ready:', python)
    if runtime != Path.home() / 'Documents/Codex/StorageStewardRuntime':
        print('Set STORAGE_STEWARD_PYTHON to this executable when using a custom runtime.')
    print('Next: run the launcher from this repository, then add and scan selected directories.')


if __name__ == '__main__':
    main()

