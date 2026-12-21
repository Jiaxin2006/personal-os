#!/usr/bin/env python3
"""Create a minimal, private archive for initial migration to a hosted workspace."""
import argparse
from io import BytesIO
import json
import os
from pathlib import Path
import re
import sqlite3
import sys
import tarfile
import tempfile

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from personal_os import backup, cli, hosted


def workspace_files():
    root, app, timer = cli.paths()
    if hosted.configuration(root):
        raise ValueError('The Mac is already configured to use a hosted workspace.')
    if not app.is_file():
        raise ValueError('Open Personal OS once to initialize its local workspace.')
    result = {'personal_os.sqlite3': backup.sqlite_bytes(app)}
    ledger = timer / 'focus.sqlite3'
    if ledger.is_file():
        snapshot = backup.sqlite_bytes(ledger)
        with tempfile.TemporaryDirectory() as temporary:
            frozen = Path(temporary) / 'focus.sqlite3'
            frozen.write_bytes(snapshot)
            db = sqlite3.connect(frozen.as_uri() + '?mode=ro', uri=True)
            try:
                tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                if 'state' in tables:
                    row = db.execute('SELECT value FROM state WHERE id=1').fetchone()
                    if row and json.loads(row[0])['mode'] != 'idle':
                        raise ValueError('Save or discard the running or paused timer before exporting.')
            finally:
                db.close()
        result['timer/focus.sqlite3'] = snapshot
    if timer.is_dir():
        for log in sorted(timer.glob('focus_????-??-??.log')):
            if log.is_file() and not log.is_symlink() and re.fullmatch(r'focus_\d{4}-\d{2}-\d{2}\.log', log.name):
                result['timer/' + log.name] = log.read_bytes()
    return result


def export(destination):
    with cli.workspace_lock():
        files = workspace_files()
    with tempfile.NamedTemporaryFile(dir=destination.parent, delete=False) as stream:
        staged = Path(stream.name)
    try:
        with tarfile.open(staged, 'w:gz') as archive:
            for name, data in files.items():
                member = tarfile.TarInfo(name)
                member.mode = 0o600
                member.size = len(data)
                archive.addfile(member, BytesIO(data))
        os.link(staged, destination)
    finally:
        staged.unlink(missing_ok=True)
    print(f'Exported {len(files)} verified workspace files.')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('destination', type=Path)
    args = parser.parse_args()
    try:
        export(args.destination.expanduser().resolve())
    except (OSError, ValueError, sqlite3.Error) as error:
        parser.exit(1, f'{error}\n')
