"""Free-plan CSV import exercises the real entrypoint, publication and verifier."""
import csv
import json
import os
from pathlib import Path
import subprocess
import shutil
import sys
import tempfile
import time
import unittest
import zipfile

import backup
from api import BackupError
from csv_source import CSVSource

HERE = Path(__file__).resolve().parent


class CSVTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.imports = self.root / 'imports'
        self.imports.mkdir()
        self.destination = self.root / 'backup'
        self.headers = ['ID', 'Title', 'Summary', 'Transcript', 'Private Notes', 'Created At', 'Extra Metadata']
        self.row = ['meeting-1', 'Meeting è, title', 'Full AI summary\nwith multiple lines',
                    'Speaker 1: Beginning\n' + ('Long transcript è, "quoted"\n' * 10000) + 'COMPLETE END',
                    'My personal notes\nNever truncated', '2026-10-19T10:00:00Z', 'preserve me too']
        self.path = self.imports / 'granola.csv'
        self.write()

    def tearDown(self):
        self.temp.cleanup()

    def write(self, rows=None):
        with self.path.open('w', encoding='utf-8-sig', newline='') as stream:
            writer = csv.writer(stream)
            writer.writerow(self.headers)
            writer.writerows([self.row] if rows is None else rows)

    def cli(self, *args):
        env = {**os.environ, 'PATH': str(Path(sys.executable).parent) + os.pathsep + os.environ.get('PATH', ''), 'GRANOLA_SOURCE': 'csv', 'GRANOLA_IMPORT_DIR': str(self.imports),
               'GRANOLA_BACKUP_DIR': str(self.destination)}
        return subprocess.run(['sh', str(HERE / 'entrypoint.sh'), *args], env=env,
                              capture_output=True, text=True, timeout=30)

    def test_free_entrypoint_roundtrip(self):
        result = self.cli('--once')
        self.assertEqual(0, result.returncode, result.stderr)
        manifest = backup.verify(self.destination / 'current')
        self.assertEqual('csv', manifest['source'])
        self.assertEqual(1, manifest['note_count'])
        self.assertEqual(self.path.read_bytes(), (self.destination / 'current' / 'source.csv').read_bytes())
        note_id = next(iter(manifest['notes']))
        folder = self.destination / 'current' / 'notes' / note_id
        raw = json.loads((folder / 'note.json').read_text())
        self.assertEqual(self.row[3], raw['export_transcript'])
        self.assertEqual(self.row[6], raw['csv_row']['Extra Metadata'])
        content = (folder / 'note.md').read_text()
        for field in self.row[1:5]:
            self.assertIn(field, content)
        self.assertEqual(0, self.cli('--verify').returncode)
        self.assertEqual(0, self.cli('--health').returncode)

    def test_same_source_does_not_rotate_or_refresh_snapshot(self):
        self.assertEqual(0, self.cli('--once').returncode)
        before = (self.destination / 'current').readlink()
        timestamp = json.loads((self.destination / 'current' / 'manifest.json').read_text())['timestamp']
        self.assertEqual(0, self.cli('--once').returncode)
        self.assertEqual(before, (self.destination / 'current').readlink())
        self.assertEqual(timestamp, json.loads((self.destination / 'current' / 'manifest.json').read_text())['timestamp'])

    def test_unknown_private_notes_are_explicit(self):
        self.headers.remove('Private Notes')
        self.row.pop(4)
        self.write()
        source = CSVSource(self.path)
        manifest = backup.snapshot(source, self.destination)
        codes = [warning['code'] for warning in manifest['warnings']]
        self.assertIn('csv_has_no_personal_notes_column', codes)
        self.assertIn('private_notes_unavailable_or_absent', codes)

    def test_missing_transcript_column_fails(self):
        self.headers[3] = 'Unrecognized'
        self.write()
        with self.assertRaisesRegex(BackupError, 'requires title'):
            CSVSource(self.path)

    def test_explicit_column_mapping(self):
        self.headers[3] = 'Custom transcript'
        self.write()
        source = CSVSource(self.path, columns={'transcript': 'Custom transcript'})
        self.assertEqual(1, len(source.notes))

    def test_duplicate_identity_is_never_silently_merged(self):
        self.write([self.row, self.row])
        with self.assertRaisesRegex(BackupError, 'Duplicate CSV'):
            CSVSource(self.path)

    def test_missing_identity_rejected(self):
        self.row[0] = ''
        self.row[5] = ''
        self.write()
        with self.assertRaisesRegex(BackupError, 'stable meeting identity'):
            CSVSource(self.path)

    def test_same_title_different_dates_preserved(self):
        self.row[0] = ''
        other = self.row.copy()
        other[5] = '2026-10-20T10:00:00Z'
        self.write([self.row, other])
        self.assertEqual(2, len(CSVSource(self.path).notes))

    def test_partial_export_does_not_replace_current(self):
        self.assertEqual(0, self.cli('--once').returncode)
        before = (self.destination / 'current').readlink()
        self.write([])
        self.assertEqual(1, self.cli('--once').returncode)
        self.assertEqual(before, (self.destination / 'current').readlink())
        self.assertEqual(1, self.cli('--health').returncode)

    def test_source_mutation_after_parse_rejected(self):
        source = CSVSource(self.path)
        self.row[2] = 'Changed during import'
        self.write()
        with self.assertRaisesRegex(BackupError, 'changed before archival'):
            backup.snapshot(source, self.destination)

    def test_malformed_row_rejected(self):
        self.write([self.row[:-1]])
        with self.assertRaisesRegex(BackupError, 'Malformed'):
            CSVSource(self.path)

    def test_truncated_quoted_csv_fails_without_publication(self):
        self.path.write_text('ID,Title,Summary,Transcript,Created At\n1,title,summary,"unfinished transcript', encoding='utf-8')
        result = self.cli('--once')
        self.assertEqual(1, result.returncode)
        self.assertFalse((self.destination / 'current').exists())

    def test_size_bound(self):
        with self.assertRaisesRegex(BackupError, 'MAX_BYTES'):
            CSVSource(self.path, max_bytes=100)

    def test_no_csv(self):
        self.path.unlink()
        result = self.cli('--once')
        self.assertEqual(1, result.returncode)
        self.assertFalse((self.destination / 'current').exists())

    def test_official_zip_schema_roundtrip(self):
        self.headers = ['document_id', 'user_email', 'document_title', 'workspace_name',
                        'document_created', 'summary', 'notes', 'transcript']
        self.row = ['example-id', 'example@example.invalid', 'Example meeting', 'Example workspace',
                    '2026-10-19T10:00:00Z', 'AI summary', 'Personal notes', 'Complete transcript']
        self.write()
        original_csv = self.path.read_bytes()
        zipped = self.imports / 'granola-export.zip'
        with zipfile.ZipFile(zipped, 'w', compression=zipfile.ZIP_DEFLATED) as archive:
            archive.writestr('example-workspace.csv', original_csv)
        self.path.unlink()
        result = self.cli('--once')
        self.assertEqual(0, result.returncode, result.stderr)
        manifest = backup.verify(self.destination / 'current')
        self.assertEqual([], manifest['warnings'])
        self.assertEqual(zipped.read_bytes(), (self.destination / 'current' / 'source.zip').read_bytes())
        self.assertEqual(original_csv, (self.destination / 'current' / 'source.csv').read_bytes())
        note_id = next(iter(manifest['notes']))
        row = json.loads((self.destination / 'current' / 'notes' / note_id / 'note.json').read_text())
        self.assertEqual('Personal notes', row['private_notes_text'])
        self.assertEqual('2026-10-19T10:00:00Z', row['created_at'])
        self.assertEqual('Complete transcript', row['export_transcript'])

    def test_zip_multiple_csvs_rejected(self):
        zipped = self.imports / 'export.zip'
        with zipfile.ZipFile(zipped, 'w') as archive:
            archive.writestr('one.csv', self.path.read_bytes())
            archive.writestr('two.csv', self.path.read_bytes())
        with self.assertRaisesRegex(BackupError, 'exactly one CSV'):
            CSVSource(zipped)

    def test_invalid_zip_rejected(self):
        zipped = self.imports / 'export.zip'
        zipped.write_bytes(b'not a ZIP archive')
        with self.assertRaisesRegex(BackupError, 'Invalid or unreadable ZIP'):
            CSVSource(zipped)

    def test_zip_decompressed_size_bound(self):
        zipped = self.imports / 'export.zip'
        with zipfile.ZipFile(zipped, 'w', compression=zipfile.ZIP_DEFLATED) as archive:
            archive.writestr('large.csv', b'x' * 1000000)
        self.assertLess(zipped.stat().st_size, 10000)
        with self.assertRaisesRegex(BackupError, 'MAX_BYTES'):
            CSVSource(zipped, max_bytes=10000)

    def test_zip_member_path_never_extracted(self):
        zipped = self.imports / 'export.zip'
        with zipfile.ZipFile(zipped, 'w') as archive:
            archive.writestr('../escaped.csv', self.path.read_bytes())
        manifest = backup.snapshot(CSVSource(zipped), self.destination)
        self.assertEqual(1, manifest['note_count'])
        self.assertFalse((self.root / 'escaped.csv').exists())
        self.assertFalse((self.destination / 'escaped.csv').exists())
        backup.verify(self.destination / 'current')

    def test_dockerfile_payload_runs_free_import(self):
        image = self.root / 'image-app'
        image.mkdir()
        for line in (HERE / 'Dockerfile').read_text().splitlines():
            if line.startswith('COPY '):
                for name in line.split()[1:-1]:
                    shutil.copyfile(HERE / name, image / name)
        shutil.copyfile(HERE.parent / 'backup_storage.py', image / 'backup_storage.py')
        env = {**os.environ, 'PATH': str(Path(sys.executable).parent) + os.pathsep + os.environ.get('PATH', ''),
               'GRANOLA_SOURCE': 'csv', 'GRANOLA_IMPORT_DIR': str(self.imports),
               'GRANOLA_BACKUP_DIR': str(self.destination)}
        result = subprocess.run(['sh', str(image / 'entrypoint.sh'), '--once'], env=env,
                                capture_output=True, text=True, timeout=30)
        self.assertEqual(0, result.returncode, result.stderr)
        backup.verify(self.destination / 'current')

    def test_new_csv_updates_current(self):
        self.assertEqual(0, self.cli('--once').returncode)
        before = (self.destination / 'current').readlink()
        self.row[2] = 'Updated AI summary'
        self.write()
        self.assertEqual(0, self.cli('--once').returncode)
        self.assertNotEqual(before, (self.destination / 'current').readlink())
        backup.verify(self.destination / 'current')


if __name__ == '__main__':
    unittest.main()
