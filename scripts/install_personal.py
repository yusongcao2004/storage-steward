"""Install reviewed source through the official personal-marketplace scaffold workflow."""
import json
import shutil
import subprocess
import sys
import time
from pathlib import Path

source = Path(__file__).resolve().parent.parent
destination = Path.home() / 'plugins/storage-steward'
helpers = Path.home() / '.codex/skills/.system/plugin-creator/scripts'
market = Path.home() / '.agents/plugins/marketplace.json'
backup = Path.home() / 'Documents/Codex/StorageStewardData/install-backups'
if not (helpers / 'create_basic_plugin.py').is_file() or not (helpers / 'validate_plugin.py').is_file():
    raise SystemExit('This optional installer requires the Codex plugin-creator helpers. Use the standalone panel or configure scripts/mcp-server as a stdio MCP server instead.')
if not shutil.which('codex'):
    raise SystemExit('Install the Codex CLI first, or use the standalone dashboard.')
backup.mkdir(parents=True, exist_ok=True, mode=0o700)
stamp = str(int(time.time()))
if destination.exists():
    raise SystemExit('已存在个人插件源目录；请使用明确的更新流程，避免覆盖已有版本。')
if market.exists():
    shutil.copy2(market, backup / ('marketplace-' + stamp + '.json'))
subprocess.run([sys.executable, str(helpers / 'create_basic_plugin.py'), 'storage-steward', '--with-skills', '--with-mcp', '--with-marketplace'], check=True)
shutil.copytree(source, destination, dirs_exist_ok=True, ignore=shutil.ignore_patterns('__pycache__', '.pytest_cache', 'tests', '.git', 'build', 'dist', 'work', 'data', 'runtime', '.venv', 'access-token', 'rclone.conf*', '*.sqlite*', '*.db', '*.log', '*.jsonl', '.env*'))
subprocess.run([sys.executable, str(helpers / 'validate_plugin.py'), str(destination)], check=True)
subprocess.run(['codex', 'plugin', 'add', 'storage-steward@personal'], check=True)
print('Installed:', destination)
