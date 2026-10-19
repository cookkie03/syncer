"""Read-only official Granola API. No desktop cookies or session credentials."""
import time
import requests


class BackupError(RuntimeError):
    pass


class API:
    BASE_URL = 'https://public-api.granola.ai'

    def __init__(self, key, *, max_requests=20000, timeout=60, attempts=5,
                 delay=0.5, session=None, sleep=time.sleep):
        if not key or key == 'YOUR_VALUE_HERE':
            raise BackupError('Configure GRANOLA_API_KEY locally (personal API key)')
        self.session = session or requests.Session()
        self.session.headers.update({'Authorization': 'Bearer ' + key})
        self.max_requests, self.timeout, self.attempts = max_requests, timeout, attempts
        self.delay, self.sleep, self.calls = delay, sleep, 0

    def get(self, path, **params):
        for attempt in range(self.attempts):
            self.calls += 1
            if self.calls > self.max_requests:
                raise BackupError('Request budget exceeded; nothing published')
            self.sleep(self.delay)
            try:
                response = self.session.get(self.BASE_URL + path, params=params,
                                            timeout=(10, self.timeout), allow_redirects=False)
            except requests.RequestException:
                if attempt + 1 == self.attempts:
                    raise BackupError('Granola connection failed after retries') from None
                self.sleep(min(2 ** attempt, 60))
                continue
            if response.status_code == 429 or response.status_code >= 500:
                if attempt + 1 == self.attempts:
                    raise BackupError(f'Granola HTTP {response.status_code} after retries')
                try:
                    wait = float(response.headers.get('Retry-After', 2 ** attempt))
                except ValueError:
                    wait = 2 ** attempt
                self.sleep(max(0, min(wait, 60)))
                continue
            if response.status_code != 200:
                # Response bodies and request exceptions can contain sensitive data.
                raise BackupError(f'Granola HTTP {response.status_code}; nothing published')
            try:
                payload = response.json()
            except ValueError:
                raise BackupError('Granola returned invalid JSON') from None
            if not isinstance(payload, dict):
                raise BackupError('Granola response must be an object')
            return payload
        raise BackupError('No API attempts configured')

    def pages(self, path, field, page_size):
        cursor, seen = None, set()
        while True:
            params = {'page_size': page_size}
            if cursor is not None:
                params['cursor'] = cursor
            page = self.get(path, **params)
            if not isinstance(page.get(field), list) or type(page.get('hasMore')) is not bool:
                raise BackupError('Invalid paginated response; nothing published')
            yield page
            if not page['hasMore']:
                return
            cursor = page.get('cursor')
            if not isinstance(cursor, str) or not cursor or cursor in seen:
                raise BackupError('Missing or repeated pagination cursor')
            seen.add(cursor)

    def items(self, path, field, page_size):
        for page in self.pages(path, field, page_size):
            yield from page[field]
