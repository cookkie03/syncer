"""Contract and end-to-end tests of the actual container scripts, without Docker."""
import copy
from datetime import datetime, timedelta, timezone
import fcntl
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import requests
from api import API, BackupError
import backup

HERE = Path(__file__).resolve().parent
IDS = ['not_00000000000001', 'not_00000000000002']
SECRET = 'fixture-token-do-not-log'


def note(note_id):
    return {'id': note_id, 'title': 'Meeting è / ../ title', 'created_at': '2026-01-01T10:00:00Z',
            'updated_at': '2026-01-01T11:00:00Z', 'web_url': 'https://notes.granola.ai/example',
            'private_notes_text': 'My complete personal notes', 'private_notes_markdown': '**My complete personal notes**',
            'summary_text': 'Full AI summary', 'summary_markdown': '## Full AI summary',
            'attendees': [{'name': 'Example'}], 'calendar_event': {'event_title': 'Example'},
            'folder_membership': [{'id': 'fol_00000000000001'}], 'transcript': None}


def utterance(text):
    return {'text': text, 'speaker': {'source': 'microphone', 'attribution': 'me', 'name': 'Example', 'diarization_label': 'Speaker A'},
            'start_time': '2026-01-01T10:00:00Z', 'end_time': '2026-01-01T10:01:00Z'}


class Service:
    def __init__(self):
        self.ids = IDS[:]
        self.errors = {}
        self.calls = []
        self.loop = False
        self.empty = False
        self.omit_private = False
        self.invalid = False

    def respond(self, path, query):
        self.calls.append((path, query))
        errors = self.errors.get(path, [])
        if errors:
            return errors.pop(0), {'error': SECRET}
        cursor = query.get('cursor', [None])[0]
        if path == '/v1/notes':
            if not self.ids:
                return 200, {'notes': [], 'hasMore': False, 'cursor': None}
            index = 1 if cursor else 0
            ids = self.ids[index:index + 1]
            return 200, {'notes': [{'id': x} for x in ids], 'hasMore': index + 1 < len(self.ids), 'cursor': 'notes-next'}
        if path == '/v1/folders':
            return 200, {'folders': [{'id': 'fol_00000000000001', 'name': 'Examples'}], 'hasMore': False, 'cursor': None}
        if path.endswith('/transcript'):
            text = 'END OF COMPLETE TRANSCRIPT' if cursor else 'Beginning è ' + ('x' * 90000)
            return 200, {'transcript': [] if self.empty else [utterance(text)],
                         'hasMore': self.loop or (not cursor and not self.empty), 'cursor': 'transcript-next'}
        if path.startswith('/v1/notes/'):
            result = note(path.rsplit('/', 1)[1])
            if self.omit_private:
                result.pop('private_notes_text')
            if self.invalid:
                result['id'] = IDS[1]
            return 200, result
        return 404, {}


class LocalServer:
    def __init__(self, service):
        class Handler(BaseHTTPRequestHandler):
            def do_GET(handler):
                if handler.headers.get('Authorization') != 'Bearer ' + SECRET:
                    code, payload = 401, {}
                else:
                    parsed = urlsplit(handler.path)
                    code, payload = service.respond(parsed.path, parse_qs(parsed.query))
                handler.send_response(code)
                handler.send_header('Content-Type', 'application/json')
                handler.send_header('Retry-After', '0')
                handler.end_headers()
                handler.wfile.write(json.dumps(payload).encode())

            def log_message(self, *args):
                pass
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.url = 'http://127.0.0.1:' + str(self.server.server_port)

    def __enter__(self):
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        return self

    def __exit__(self, *args):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()


class BackupTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name) / 'backup'
        self.service = Service()
        self.server = LocalServer(self.service).__enter__()
        self.api = API(SECRET, delay=0, sleep=lambda seconds: None)
        self.api.BASE_URL = self.server.url

    def tearDown(self):
        self.server.__exit__()
        self.temp.cleanup()

    def export(self, **kwargs):
        return backup.snapshot(self.api, self.root, **kwargs)

    def cli_env(self):
        # Test-only sitecustomize redirects the API class in child processes.
        # The production CLI deliberately has no arbitrary API-origin setting.
        hook = Path(self.temp.name) / 'sitecustomize.py'
        hook.write_text('import sys\nsys.path.insert(0, ' + repr(str(HERE)) + ')\nfrom api import API\nAPI.BASE_URL = ' + repr(self.server.url) + '\n')
        return {**os.environ, 'PATH': str(Path(sys.executable).parent) + os.pathsep + os.environ.get('PATH', ''), 'PYTHONPATH': self.temp.name, 'GRANOLA_API_KEY': SECRET,
                'GRANOLA_SOURCE': 'api', 'GRANOLA_BACKUP_DIR': str(self.root), 'GRANOLA_API_DELAY_SECONDS': '0',
                'GRANOLA_BACKUP_INTERVAL_SECONDS': '1', 'GRANOLA_API_ATTEMPTS': '2'}

    def cli(self, *args, entry=False):
        command = ['sh', str(HERE / 'entrypoint.sh')] if entry else [sys.executable, str(HERE / 'backup.py')]
        return subprocess.run(command + list(args), env=self.cli_env(), capture_output=True, text=True, timeout=30)

    def test_complete_readback_including_long_transcript(self):
        manifest = self.export()
        self.assertEqual(2, manifest['note_count'])
        verified = backup.verify(self.root / 'current')
        self.assertEqual(manifest, verified)
        content = (self.root / 'current' / 'notes' / IDS[0] / 'note.md').read_text()
        for text in ('My complete personal notes', 'Full AI summary', 'END OF COMPLETE TRANSCRIPT', 'Example', 'Speaker A', 'Beginning è'):
            self.assertIn(text, content)
        self.assertGreater(len(content), 90000)
        self.assertTrue((self.root / 'current').is_symlink())
        self.assertFalse(list(self.root.glob('.staging-*')))
        for path, query in self.service.calls:
            self.assertLessEqual(int(query.get('page_size', [1])[0]), 100 if path.endswith('/transcript') else 30)
        self.assertNotIn(SECRET, ''.join(p.read_text() for p in (self.root / 'current').rglob('*') if p.is_file()))

    def test_http_retries(self):
        self.service.errors['/v1/notes'] = [429, 503]
        self.export()
        self.assertGreaterEqual(self.api.calls, 9)

    def test_http_denied_and_failure_preserve_current(self):
        self.export()
        before = (self.root / 'current').readlink()
        for status in (401, 403, 404, 500):
            with self.subTest(status=status):
                self.service.errors['/v1/notes/' + IDS[0] + '/transcript'] = [status] * 5
                with self.assertRaises(BackupError):
                    self.export()
                self.assertEqual(before, (self.root / 'current').readlink())
                self.assertFalse(list(self.root.glob('.staging-*')))

    def test_repeated_transcript_cursor_rejected(self):
        self.service.loop = True
        with self.assertRaisesRegex(BackupError, 'cursor'):
            self.export()
        self.assertFalse((self.root / 'current').exists())

    def test_missing_notes_guard_and_explicit_override(self):
        self.export()
        self.service.ids.pop()
        with self.assertRaisesRegex(BackupError, 'disappeared'):
            self.export()
        result = self.export(allow_missing=True)
        self.assertEqual([IDS[1]], result['missing_notes'])

    def test_transcript_loss_rejected(self):
        self.export()
        self.service.empty = True
        with self.assertRaisesRegex(BackupError, 'now empty'):
            self.export()

    def test_missing_content_fields_fail(self):
        self.service.omit_private = True
        with self.assertRaisesRegex(BackupError, 'private_notes_text'):
            self.export()

    def test_wrong_note_identity_fails(self):
        self.service.invalid = True
        with self.assertRaisesRegex(BackupError, 'identity'):
            self.export()

    def test_retention(self):
        for _ in range(3):
            self.export(retention=2)
        self.assertEqual(2, len(list((self.root / 'snapshots').iterdir())))
        backup.verify(self.root / 'current')

    def test_tampering_detected(self):
        self.export()
        path = self.root / 'current' / 'notes' / IDS[0] / 'transcript.txt'
        path.write_text('tampered')
        with self.assertRaisesRegex(BackupError, 'checksum'):
            backup.verify(self.root / 'current')

    def test_empty_account_has_valid_inventory(self):
        self.service.ids = []
        self.assertEqual(0, self.export()['note_count'])
        backup.verify(self.root / 'current')

    def test_real_entrypoint_health_and_verify(self):
        self.assertEqual(1, self.cli('--health').returncode)
        result = self.cli('--once', entry=True)
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertIn('Published verified snapshot', result.stderr)
        self.assertEqual(0, self.cli('--health').returncode)
        self.assertEqual(0, self.cli('--verify').returncode)
        self.service.errors['/v1/notes'] = [403]
        result = self.cli('--once', entry=True)
        self.assertEqual(1, result.returncode)
        self.assertNotIn(SECRET, result.stderr + result.stdout)
        self.assertEqual(1, self.cli('--health').returncode)
        self.assertEqual(0, self.cli('--verify').returncode)

    def test_watch_recovers_after_failed_startup(self):
        self.service.errors['/v1/notes'] = [503, 503]
        proc = subprocess.Popen(['sh', str(HERE / 'entrypoint.sh')], env=self.cli_env(), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            deadline = time.monotonic() + 15
            while time.monotonic() < deadline and not backup.health(self.root, 43200):
                time.sleep(0.05)
            self.assertTrue(backup.health(self.root, 43200))
            backup.verify(self.root / 'current')
        finally:
            proc.terminate()
            stdout, stderr = proc.communicate(timeout=5)
        self.assertIn('Backup failed', stderr)
        self.assertIn('Published verified snapshot', stderr)
        self.assertNotIn(SECRET, stdout + stderr)

    def test_cli_lock(self):
        self.root.mkdir()
        with (self.root / '.backup.lock').open('a') as stream:
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.assertEqual(1, self.cli('--once').returncode)
        self.assertFalse((self.root / 'current').exists())

    def test_stale_health(self):
        self.export()
        backup.record_run(self.root, 'success')
        self.assertTrue(backup.health(self.root, 43200))
        manifest_path = self.root / 'current' / 'manifest.json'
        manifest = json.loads(manifest_path.read_text())
        manifest['timestamp'] = (datetime.now(timezone.utc) - timedelta(days=3)).isoformat()
        backup.write_json(manifest_path, manifest)
        self.assertFalse(backup.health(self.root, 43200))

    def test_check_access(self):
        result = self.cli('--check-access')
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertFalse(self.root.exists())

    def test_missing_key_fails(self):
        with self.assertRaises(BackupError):
            API('')

    def test_request_budget(self):
        self.api.max_requests = 1
        with self.assertRaisesRegex(BackupError, 'budget'):
            self.export()

    def test_connection_error_redacted(self):
        with patch.object(self.api.session, 'get', side_effect=requests.ConnectionError(SECRET)):
            with self.assertRaises(BackupError) as raised:
                self.api.get('/v1/notes')
        self.assertNotIn(SECRET, str(raised.exception))

    def test_invalid_pagination_response(self):
        with patch.object(self.api, 'get', return_value={'notes': [], 'hasMore': True, 'cursor': None}):
            with self.assertRaisesRegex(BackupError, 'cursor'):
                list(self.api.items('/v1/notes', 'notes', 30))


if __name__ == '__main__':
    unittest.main()
