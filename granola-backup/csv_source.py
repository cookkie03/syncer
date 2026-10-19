"""Offline ingestion of Granola's official CSV export (including Basic/Free)."""
import csv
import hashlib
import json
from pathlib import Path
import re
import shutil

from api import BackupError


def sha256(path):
    result = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            result.update(block)
    return result.hexdigest()


def normalized(value):
    return re.sub(r'[^a-z0-9]', '', value.casefold())


ALIASES = {
    'title': ('title', 'note_title', 'meeting_title', 'document_title'),
    'summary': ('summary', 'note_summary', 'summary_markdown', 'enhanced_notes', 'ai_summary', 'ai_notes'),
    'transcript': ('transcript', 'full_transcript', 'transcription', 'meeting_transcript'),
    'private': ('private_notes', 'private_notes_text', 'private_notes_markdown', 'personal_notes', 'user_notes', 'raw_notes'),
    'id': ('id', 'note_id', 'document_id', 'meeting_id'),
    'created': ('created_at', 'created', 'date', 'meeting_date', 'start_time'),
    'url': ('url', 'web_url', 'note_url', 'link'),
}


class CSVSource:
    def __init__(self, path, *, columns=None, max_bytes=32 * 1024 * 1024):
        self.path = Path(path)
        if not self.path.is_file() or self.path.stat().st_size > max_bytes:
            raise BackupError('Missing CSV or GRANOLA_CSV_MAX_BYTES exceeded')
        self.source_sha256 = sha256(self.path)
        self.notes = {}
        self.warnings = []
        csv.field_size_limit(max_bytes)
        with self.path.open(encoding='utf-8-sig', newline='') as stream:
            reader = csv.DictReader(stream, strict=True)
            headers = reader.fieldnames or []
            if not headers or len(set(headers)) != len(headers):
                raise BackupError('CSV headers missing or duplicated')
            self.columns = {}
            for field, aliases in ALIASES.items():
                override = (columns or {}).get(field)
                candidates = [h for h in headers if normalized(h) in {normalized(a) for a in aliases}]
                if override:
                    if override not in headers:
                        raise BackupError('Configured CSV column is absent: ' + field)
                    self.columns[field] = override
                elif len(candidates) == 1:
                    self.columns[field] = candidates[0]
                elif len(candidates) > 1:
                    raise BackupError('Ambiguous CSV column; configure GRANOLA_CSV_' + field.upper() + '_COLUMN')
            if any(field not in self.columns for field in ('title', 'summary', 'transcript')):
                raise BackupError('CSV requires title, summary and transcript columns; configure explicit mappings')
            if 'private' not in self.columns:
                self.warnings.append({'code': 'csv_has_no_personal_notes_column'})
            for row in reader:
                if None in row or any(value is None for value in row.values()):
                    raise BackupError('Malformed CSV row; nothing published')
                def value(field):
                    return row.get(self.columns.get(field))
                # Prefer a source ID/URL. Otherwise require title+date for stable identity.
                # Never silently merge meetings with identical titles.
                identity = value('id') or value('url')
                if not identity:
                    if not value('created'):
                        raise BackupError('CSV needs an ID, URL, or date column for stable meeting identity')
                    identity = json.dumps([value('title'), value('created')], ensure_ascii=False)
                note_id = 'csv_' + hashlib.sha256(identity.encode()).hexdigest()
                if note_id in self.notes:
                    raise BackupError('Duplicate CSV meeting identity; nothing published')
                private, transcript = value('private'), value('transcript')
                self.notes[note_id] = {
                    'id': note_id, 'title': value('title'), 'created_at': value('created'),
                    'updated_at': None, 'web_url': value('url'),
                    'summary_text': value('summary'), 'summary_markdown': None,
                    'private_notes_text': private, 'private_notes_markdown': None,
                    'csv_row': row, 'export_transcript': transcript,
                }
        if sha256(self.path) != self.source_sha256:
            raise BackupError('CSV changed while reading')

    def items(self, path, field, page_size):
        if path == '/v1/notes':
            return iter({'id': note_id} for note_id in self.notes)
        if path == '/v1/folders':
            return iter([])
        raise BackupError('Unsupported CSV operation')

    def get(self, path):
        return self.notes[path.rsplit('/', 1)[1]]

    def pages(self, path, field, page_size):
        text = self.notes[path.split('/')[-2]]['export_transcript']
        # The export is verbatim text. Do not invent timestamps or named speakers.
        items = [{'text': text, 'speaker': {'source': 'csv_export'}}] if text else []
        yield {'transcript': items, 'hasMore': False, 'cursor': None}

    def archive_source(self, staging):
        target = staging / 'source.csv'
        shutil.copyfile(self.path, target)
        if sha256(target) != self.source_sha256:
            raise BackupError('CSV changed before archival')


def latest_csv(path):
    path = Path(path)
    if path.is_file():
        return path
    candidates = list(path.glob('*.csv')) if path.is_dir() else []
    if not candidates:
        raise BackupError('No Granola CSV export found in GRANOLA_IMPORT_DIR')
    return max(candidates, key=lambda p: (p.stat().st_mtime_ns, p.name))
