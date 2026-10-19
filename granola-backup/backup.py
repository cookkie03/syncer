#!/usr/bin/env python3
"""Export all API-visible Granola notes to verified immutable snapshots."""
from __future__ import annotations

import argparse
import csv
import fcntl
import hashlib
import json
import logging
from logging.handlers import RotatingFileHandler
import math
import os
from pathlib import Path
import re
import shutil
import sys
import time
from datetime import datetime, timezone

from api import API, BackupError
from csv_source import CSVSource, latest_csv

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from backup_storage import new_staging, publish_snapshot

log = logging.getLogger('granola-backup')
NOTE_ID = re.compile(r'(?:not_[a-zA-Z0-9]{14}|csv_[a-f0-9]{64})')


def now():
    return datetime.now(timezone.utc).isoformat()


def write_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


def digest(path):
    h = hashlib.sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


def validate_note(note, expected):
    if note.get('id') != expected:
        raise BackupError('Note identity mismatch')
    for field in ('summary_text', 'summary_markdown', 'private_notes_text', 'private_notes_markdown'):
        if field not in note or (note[field] is not None and not isinstance(note[field], str)):
            raise BackupError('Missing or invalid content field: ' + field)


def transcript_text(items):
    lines = []
    for item in items:
        if not isinstance(item, dict) or not isinstance(item.get('text'), str):
            raise BackupError('Invalid transcript item')
        speaker = item.get('speaker')
        if not isinstance(speaker, dict):
            raise BackupError('Missing transcript speaker metadata')
        # Preserve names, attribution, source and diarization without inferring identity.
        label = '; '.join(f'{k}: {v}' for k, v in speaker.items() if v is not None)
        lines.append(f'[{item.get("start_time", "?")} — {item.get("end_time", "?")}] {label}\n{item["text"]}')
    return '\n\n'.join(lines) + ('\n' if lines else '')


def verify(snapshot):
    snapshot = Path(snapshot)
    manifest = json.loads((snapshot / 'manifest.json').read_text(encoding='utf-8'))
    if manifest.get('service') != 'granola-backup' or manifest.get('status') != 'complete':
        raise BackupError('Invalid manifest status')
    if (snapshot / 'COMPLETE').read_text().strip() != manifest.get('snapshot_id'):
        raise BackupError('Invalid completion marker')
    files = manifest.get('files')
    if not isinstance(files, dict) or not files:
        raise BackupError('Empty file inventory')
    actual = {p.relative_to(snapshot).as_posix() for p in snapshot.rglob('*') if p.is_file()}
    if actual != set(files) | {'manifest.json', 'COMPLETE'}:
        raise BackupError('Snapshot file inventory mismatch')
    for name, info in files.items():
        relative = Path(name)
        if relative.is_absolute() or '..' in relative.parts:
            raise BackupError('Invalid manifest path')
        path = snapshot / relative
        if path.is_symlink() or not path.is_file() or path.stat().st_size != info['bytes'] or digest(path) != info['sha256']:
            raise BackupError('Snapshot checksum mismatch')
    if len(manifest['notes']) != manifest['note_count']:
        raise BackupError('Note count mismatch')
    for note_id, info in manifest['notes'].items():
        if not NOTE_ID.fullmatch(note_id):
            raise BackupError('Invalid note ID in manifest')
        folder = snapshot / 'notes' / note_id
        note = json.loads((folder / 'note.json').read_text(encoding='utf-8'))
        validate_note(note, note_id)
        items = json.loads((folder / 'transcript.json').read_text(encoding='utf-8'))
        if not isinstance(items, list) or len(items) != info['transcript_items']:
            raise BackupError('Transcript count mismatch')
        if (folder / 'transcript.txt').read_text(encoding='utf-8') != transcript_text(items):
            raise BackupError('Transcript readback mismatch')
    return manifest


def snapshot(api, root, *, retention=14, allow_missing=False):
    root = Path(root)
    previous = verify(root / 'current') if (root / 'current').exists() else None
    staging = new_staging(root)
    try:
        if hasattr(api, 'archive_source'):
            api.archive_source(staging)
        # Full enumeration every run, with no default seven-day/30-day date filter.
        listed, seen = [], set()
        for note in api.items('/v1/notes', 'notes', 30):
            note_id = note.get('id') if isinstance(note, dict) else None
            if not isinstance(note_id, str) or not NOTE_ID.fullmatch(note_id):
                raise BackupError('Invalid note ID in listing')
            if note_id in seen:
                raise BackupError('Duplicate note across listing pages; retry for consistent enumeration')
            seen.add(note_id)
            listed.append(note)
        missing = sorted(set(previous['notes']) - seen) if previous else []
        if missing and not allow_missing:
            raise BackupError('Previously archived notes disappeared; inspect API scope before GRANOLA_ALLOW_MISSING=1')
        write_json(staging / 'listing.json', listed)
        folders = list(api.items('/v1/folders', 'folders', 30))
        write_json(staging / 'folders.json', folders)
        inventory, warnings, index = {}, list(getattr(api, 'warnings', [])), ['# Granola backup', '', 'All notes visible to the configured API key.', '']
        for metadata in listed:
            note_id = metadata['id']
            note = api.get('/v1/notes/' + note_id)
            validate_note(note, note_id)
            # Always use the paginated endpoint, avoiding inline transcript size limits.
            pages = list(api.pages('/v1/notes/' + note_id + '/transcript', 'transcript', 100))
            items = [item for page in pages for item in page['transcript']]
            text = transcript_text(items)
            if previous and note_id in previous['notes'] and previous['notes'][note_id]['transcript_items'] and not items:
                raise BackupError('Previously nonempty transcript is now empty; nothing published')
            if not items:
                warnings.append({'note_id': note_id, 'code': 'empty_transcript'})
            if note['private_notes_text'] is None and note['private_notes_markdown'] is None:
                warnings.append({'note_id': note_id, 'code': 'private_notes_unavailable_or_absent'})
            directory = staging / 'notes' / note_id
            directory.mkdir(parents=True)
            write_json(directory / 'note.json', note)
            write_json(directory / 'transcript-pages.json', pages)
            write_json(directory / 'transcript.json', items)
            (directory / 'transcript.txt').write_text(text, encoding='utf-8')
            private = note['private_notes_markdown'] if note['private_notes_markdown'] is not None else note['private_notes_text']
            summary = note['summary_markdown'] if note['summary_markdown'] is not None else note['summary_text']
            title = note.get('title') or 'Untitled'
            content = (f'# {title}\n\nID: {note_id}\n\nCreated: {note.get("created_at", "")}\n\n'
                       f'Source: {note.get("web_url", "")}\n\n## Personal notes\n\n'
                       f'{private if private is not None else "Unavailable or absent in API response."}\n\n'
                       f'## AI summary\n\n{summary or ""}\n\n## Full transcript\n\n{text}')
            (directory / 'note.md').write_text(content, encoding='utf-8')
            index.append(f'- [{note_id}](notes/{note_id}/note.md): ' + str(title).replace('\n', ' '))
            inventory[note_id] = {'transcript_items': len(items), 'updated_at': note.get('updated_at')}
        (staging / 'index.md').write_text('\n'.join(index) + '\n', encoding='utf-8')
        files = {p.relative_to(staging).as_posix(): {'bytes': p.stat().st_size, 'sha256': digest(p)}
                 for p in staging.rglob('*') if p.is_file()}
        snapshot_id = datetime.now(timezone.utc).strftime('%Y-%m-%dT%H%M%S%fZ')
        manifest = {'service': 'granola-backup', 'schema_version': 1, 'status': 'complete',
                    'timestamp': now(), 'snapshot_id': snapshot_id, 'note_count': len(inventory),
                    'notes': inventory, 'files': files, 'warnings': warnings, 'missing_notes': missing,
                    'source': 'csv' if isinstance(api, CSVSource) else 'api',
                    'source_sha256': getattr(api, 'source_sha256', None),
                    'coverage': 'Selected official CSV export' if isinstance(api, CSVSource) else 'All notes accessible to this API key; not an account-wide access guarantee.'}
        write_json(staging / 'manifest.json', manifest)
        (staging / 'COMPLETE').write_text(snapshot_id + '\n', encoding='utf-8')
        verify(staging)
        publish_snapshot(staging, root, retention, snapshot_id)
        return manifest
    finally:
        if staging.exists():
            shutil.rmtree(staging)


def record_run(root, status):
    temporary = root / '.last-run.tmp'
    write_json(temporary, {'status': status, 'timestamp': now()})
    temporary.replace(root / 'last-run.json')


def health(root, max_age):
    try:
        manifest = json.loads((root / 'current' / 'manifest.json').read_text())
        last = json.loads((root / 'last-run.json').read_text())
        age = (datetime.now(timezone.utc) - datetime.fromisoformat(manifest['timestamp'])).total_seconds()
        return (last['status'] == 'success' and manifest['status'] == 'complete'
                and manifest['service'] == 'granola-backup' and 0 <= age <= max_age
                and (root / 'current' / 'COMPLETE').read_text().strip() == manifest['snapshot_id'])
    except (OSError, ValueError, KeyError, TypeError):
        return False


def number(name, default, *, integer=False, minimum=0):
    value = (int if integer else float)(os.environ.get(name, default))
    if not math.isfinite(value) or value < minimum:
        raise ValueError('Invalid ' + name)
    return value


def csv_columns():
    return {field: os.environ['GRANOLA_CSV_' + field.upper() + '_COLUMN']
            for field in ('title', 'summary', 'transcript', 'private', 'id', 'created', 'url')
            if os.environ.get('GRANOLA_CSV_' + field.upper() + '_COLUMN')}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', choices=('csv', 'api'), default=os.environ.get('GRANOLA_SOURCE', 'csv'))
    parser.add_argument('--import-dir', type=Path, default=Path(os.environ.get('GRANOLA_IMPORT_DIR', '/imports')))
    parser.add_argument('--watch', action='store_true')
    parser.add_argument('--once', action='store_true', help='One run, including via container entrypoint')
    parser.add_argument('--verify', action='store_true', help='Read back inventory, SHA-256 and transcripts')
    parser.add_argument('--health', action='store_true')
    parser.add_argument('--check-access', action='store_true', help='Check API access without exporting')
    parser.add_argument('--backup-dir', type=Path, default=Path(os.environ.get('GRANOLA_BACKUP_DIR', '/backup')))
    args = parser.parse_args(argv)
    root = args.backup_dir
    try:
        max_age = number('GRANOLA_BACKUP_MAX_AGE', '259200' if args.source == 'csv' else '43200', minimum=1)
        if args.health:
            return 0 if health(root, max_age) else 1
        if args.verify:
            result = verify(root / 'current')
            print(f'OK: verified {result["note_count"]} notes')
            return 0
        interval = number('GRANOLA_BACKUP_INTERVAL_SECONDS', '14400', minimum=1)
        retention = number('GRANOLA_BACKUP_RETENTION', '14', integer=True, minimum=1)
        api = None
        if args.source == 'api':
            api = API(os.environ.get('GRANOLA_API_KEY', ''),
                  max_requests=number('GRANOLA_MAX_REQUESTS', '20000', integer=True, minimum=1),
                  timeout=number('GRANOLA_API_TIMEOUT', '60', minimum=1),
                  attempts=number('GRANOLA_API_ATTEMPTS', '5', integer=True, minimum=1),
                  delay=number('GRANOLA_API_DELAY_SECONDS', '0.5'))
        if args.check_access and api is None:
            source = CSVSource(latest_csv(args.import_dir), columns=csv_columns())
            print(f'OK: readable CSV with {len(source.notes)} notes; original export coverage still applies')
            return 0
        if args.check_access:
            page = api.get('/v1/notes', page_size=1)
            if not isinstance(page.get('notes'), list):
                raise BackupError('Invalid notes listing')
            print('OK: Granola API reachable; this does not establish complete account coverage')
            return 0
        root.mkdir(parents=True, exist_ok=True)
        logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')
        log_dir = os.environ.get('GRANOLA_LOG_DIR')
        if log_dir:
            Path(log_dir).mkdir(parents=True, exist_ok=True)
            log.addHandler(RotatingFileHandler(Path(log_dir) / 'backup.log', maxBytes=5_000_000, backupCount=2))
        with (root / '.backup.lock').open('a') as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise BackupError('Another Granola backup is running') from None
            while True:
                try:
                    if args.source == 'csv':
                        api = CSVSource(latest_csv(args.import_dir), columns=csv_columns(),
                                        max_bytes=number('GRANOLA_CSV_MAX_BYTES', '33554432', integer=True, minimum=1))
                        current = root / 'current'
                        if current.exists():
                            previous = verify(current)
                            if previous.get('source_sha256') == api.source_sha256:
                                record_run(root, 'success')
                                log.info('CSV unchanged; waiting for a new export')
                                if args.once or not args.watch:
                                    return 0
                                time.sleep(interval)
                                continue
                    else:
                        api.calls = 0
                    manifest = snapshot(api, root, retention=retention,
                                        allow_missing=os.environ.get('GRANOLA_ALLOW_MISSING', '0') == '1')
                    record_run(root, 'success')
                    log.info('Published verified snapshot: %d notes, %d warnings', manifest['note_count'], len(manifest['warnings']))
                    result = 0
                except (BackupError, OSError, ValueError, KeyError, TypeError, csv.Error) as exc:
                    record_run(root, 'failed')
                    # No API content, titles, tokens or response bodies in logs.
                    log.error('Backup failed; previous snapshot preserved: %s', str(exc) if isinstance(exc, BackupError) else type(exc).__name__)
                    result = 1
                if args.once or not args.watch:
                    return result
                time.sleep(interval)
    except (BackupError, OSError, ValueError, KeyError, TypeError, csv.Error) as exc:
        print('Granola backup error: ' + (str(exc) if isinstance(exc, BackupError) else type(exc).__name__), file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
