#!/usr/bin/env python3
"""Run the container's Granola exporter locally, isolated from NAS backup data."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from project_env import load_project_env


def main():
    root = Path(__file__).resolve().parent.parent
    env = dict(os.environ)
    if (root / '.env').exists():
        for key, value in load_project_env(root / '.env').items():
            if key.startswith('GRANOLA_'):
                env.setdefault(key, value)
    env.setdefault('GRANOLA_IMPORT_DIR', str(root / 'granola-backup' / 'imports'))
    env.setdefault('GRANOLA_BACKUP_DIR', str(Path(tempfile.gettempdir()) / 'syncer-granola-test' / 'backup'))
    return subprocess.call([sys.executable, str(root / 'granola-backup' / 'backup.py'), *sys.argv[1:]], env=env)


if __name__ == '__main__':
    raise SystemExit(main())
