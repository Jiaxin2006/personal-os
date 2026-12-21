#!/usr/bin/env python3
"""Import an initial Personal OS archive into an empty server workspace."""
import argparse
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import sys
import tarfile
import tempfile

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from personal_os import cli

WORKSPACE_FILE = re.compile(r'personal_os\.sqlite3|timer/(?:focus\.sqlite3|focus_\d{4}-\d{2}-\d{2}\.log)')
MAX_WORKSPACE = 64 * 1024 * 1024


def check_database(path, required):
    db = sqlite3.connect(path.as_uri() + '?mode=ro', uri=True)
    try:
        if db.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
            raise ValueError(f'Workspace database failed integrity check: {path.name}')
        present = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if not required <= present:
            raise ValueError(f'Workspace database is missing required tables: {path.name}')
        return {table: db.execute(f'SELECT count(*) FROM {table}').fetchone()[0] for table in sorted(required)}
    finally:
        db.close()


def accept(source):
    with cli.workspace_lock():
        root, database, ledger = cli.paths()
        root = root.resolve()
        pointer = root / 'workspace.json'
        workspace = root / 'initial-workspace'
        if pointer.exists() or workspace.exists() or database.exists() or cli.has_ledger(ledger):
            raise ValueError('The destination already contains a workspace.')
        temporary = Path(tempfile.mkdtemp(prefix='.personal-os-import-', dir=root))
        try:
            incoming = temporary / 'workspace'
            incoming.mkdir()
            (incoming / 'timer').mkdir()
            total = 0
            files = set()
            with tarfile.open(fileobj=source, mode='r|gz') as archive:
                for item in archive:
                    if not item.isfile() or not WORKSPACE_FILE.fullmatch(item.name) or item.name in files:
                        raise ValueError('Archive contains an unexpected workspace entry.')
                    total += item.size
                    if total > MAX_WORKSPACE:
                        raise ValueError('Workspace archive exceeds the size limit.')
                    with archive.extractfile(item) as stream, (incoming / item.name).open('xb') as output:
                        shutil.copyfileobj(stream, output)
                    (incoming / item.name).chmod(0o600)
                    files.add(item.name)
            if 'personal_os.sqlite3' not in files:
                raise ValueError('Archive is missing the application database.')
            summary = check_database(incoming / 'personal_os.sqlite3', {
                'profile_versions', 'manual_activities', 'task_occurrences', 'weekly_reviews'})
            if 'timer/focus.sqlite3' in files:
                summary.update(check_database(incoming / 'timer/focus.sqlite3', {'sessions', 'state'}))
            summary['legacy_log_files'] = sum(name.endswith('.log') for name in files)
            staged_pointer = temporary / 'workspace.json'
            staged_pointer.write_text(json.dumps({'path': str(workspace), 'timer_dir': str(workspace / 'timer')}),
                                      encoding='utf-8')
            staged_pointer.chmod(0o600)
            incoming.rename(workspace)
            try:
                staged_pointer.replace(pointer)
            except BaseException:
                workspace.rename(incoming)
                raise
        finally:
            shutil.rmtree(temporary)
    return summary


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.parse_args()
    os.umask(0o077)
    try:
        print(json.dumps(accept(sys.stdin.buffer)))
    except (OSError, ValueError, sqlite3.Error, tarfile.TarError) as error:
        parser.exit(1, f'{error}\n')
