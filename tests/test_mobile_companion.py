import concurrent.futures
import io
import json
import os
from pathlib import Path
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from personal_os import cli, hosted, mobile_server, timer_bridge


class MemoryConnection:
    def __init__(self, request):
        self.request = io.BytesIO(request)
        self.response = bytearray()

    def makefile(self, mode, *args):
        return self.request

    def sendall(self, data):
        self.response.extend(data)


class MobileCompanionTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.ledger = Path(temporary.name) / 'timer'
        settings = patch.dict(os.environ, {
            'PERSONAL_OS_DATA_DIR': str(Path(temporary.name) / 'workspace'),
            'SKETCHYBAR_DATA_DIR': str(self.ledger),
            'PERSONAL_OS_NO_BAR': '1',
        })
        settings.start()
        self.addCleanup(settings.stop)
        self.codes = mobile_server.pair()
        self.server = None

    def request(self, path, data=None, scope=None):
        authorization = f'Authorization: Bearer {self.codes.get(scope, "")}\r\n'
        if data is None:
            raw = f'GET {path} HTTP/1.0\r\n{authorization}\r\n'.encode()
        else:
            body = json.dumps(data).encode()
            raw = (f'POST {path} HTTP/1.0\r\n'
                   f'Content-Type: application/json\r\nContent-Length: {len(body)}\r\n'
                   f'{authorization}\r\n').encode() + body
        connection = MemoryConnection(raw)
        mobile_server.Handler(connection, ('127.0.0.1', 0), self.server)
        headers, body = bytes(connection.response).split(b'\r\n\r\n', 1)
        status = int(headers.split()[1])
        if b'Content-Type: application/json' in headers:
            body = json.loads(body)
        return status, body

    def test_shortcut_and_desktop_share_one_timer_and_ledger(self):
        desktop = cli.dispatch({'action': 'snapshot'})
        self.assertFalse(desktop['timer']['active'])
        status, result = self.request('/api/timer', {'command': 'start', 'category': 'reading'}, 'timer')
        self.assertEqual((status, result), (200, {'ok': True, 'active': True, 'running': True}))
        self.assertEqual(cli.dispatch({'action': 'snapshot'})['timer']['category'], 'reading')
        cli.dispatch({'action': 'timer', 'command': 'stop'})
        self.assertFalse(self.request('/api', {'action': 'snapshot'}, 'app')[1]['timer']['active'])

        timer_bridge.command(self.ledger, 'start', 'research',
                             now=int(time.time()) - 20, refresh=False)
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as workers:
            requests = [workers.submit(self.request, '/api/timer', {'command': 'stop'}, 'timer')
                        for _ in range(2)]
            for request in requests:
                self.assertEqual(request.result(), (200, {'ok': True, 'active': False, 'running': False}))
        saved = [row for row in cli.dispatch({'action': 'snapshot'})['activities']
                 if row['saved'] and row['category'] == 'research']
        self.assertEqual(len(saved), 1)
        self.assertGreaterEqual(saved[0]['seconds'], 20)

    def test_mobile_writes_appear_in_the_desktop_and_codes_are_scoped(self):
        status, home = self.request('/', None)
        self.assertEqual(status, 200)
        self.assertIn(b'manifest.webmanifest', home)
        self.assertEqual(self.request('/icon.png')[0], 200)

        query = {'action': 'snapshot'}
        self.assertEqual(self.request('/api', query)[0], 401)
        self.assertEqual(self.request('/api', query, 'timer')[0], 401)
        self.assertEqual(self.request('/api/timer', {'command': 'toggle'}, 'app')[0], 401)
        self.assertEqual(self.request('/api/timer', {'command': 'discard'}, 'timer')[0], 400)
        self.assertEqual(self.request('/api', {'action': 'import', 'path': '/tmp/foo'}, 'app')[0], 400)
        status, snapshot = self.request('/api', query, 'app')
        self.assertEqual(status, 200)
        self.assertNotIn('source', snapshot)

        day = snapshot['today']
        self.assertEqual(self.request('/api', {'action': 'add_activity', 'day': day,
                         'category': 'course', 'seconds': 120}, 'app')[0], 200)
        self.assertEqual(self.request('/api', {'action': 'save_review', 'week_start': snapshot['week_start'],
                         'text': 'Mobile review', 'completed': False}, 'app')[0], 200)
        desktop = cli.dispatch(query)
        self.assertEqual(desktop['statistics']['total_seconds'], 120)
        self.assertEqual(desktop['reviews'][0]['text'], 'Mobile review')

        rotated = mobile_server.pair(rotate=True)
        self.assertEqual(self.request('/api', query, 'app')[0], 401)
        self.codes = rotated
        self.assertEqual(self.request('/api', query, 'app')[0], 200)

    def test_hosted_workspace_continues_without_the_mac_and_limits_backup_access(self):
        self.server = SimpleNamespace(hosted_mode=True)
        self.codes = mobile_server.pair(hosted_mode=True)
        timer_bridge.command(self.ledger, 'start', 'research', now=int(time.time()) - 90, refresh=False)
        forbidden = {'action': 'timer', 'command': 'sleep'}
        self.assertEqual(self.request('/api/desktop', forbidden, 'desktop')[0], 400)
        with patch.object(hosted, 'call') as send:
            self.assertEqual(hosted.dispatch({}, forbidden), {'ok': True})
            send.assert_not_called()
        status, phone = self.request('/api', {'action': 'snapshot'}, 'app')
        self.assertEqual(status, 200)
        self.assertEqual(phone['workspace_kind'], 'hosted')
        self.assertTrue(phone['timer']['running'])
        self.assertEqual(self.request('/api/timer', {'command': 'stop'}, 'timer')[0], 200)
        status, desktop = self.request('/api/desktop', {'action': 'snapshot'}, 'desktop')
        self.assertEqual(status, 200)
        self.assertFalse(desktop['timer']['active'])
        self.assertGreaterEqual(desktop['statistics']['work_seconds'], 90)
        self.assertEqual(self.request('/api/desktop/backup', scope='app')[0], 401)
        status, exported = self.request('/api/desktop/backup', scope='desktop')
        self.assertEqual(status, 200)
        self.assertEqual(exported['format'], 'personal-os-backup')
        self.assertIn('focus.sqlite3', exported['legacy_files'])

    def test_auto_timezone_uses_each_device_zone_with_a_hosted_fallback(self):
        self.server = SimpleNamespace(hosted_mode=True)
        self.codes = mobile_server.pair(hosted_mode=True)

        def snapshot(path, scope, zone):
            status, state = self.request(path, {'action': 'snapshot', 'device_timezone': zone}, scope)
            self.assertEqual(status, 200, state)
            return state

        original = snapshot('/api', 'app', 'Pacific/Kiritimati')
        self.assertEqual(original['effective_timezone'], original['profile']['timezone'])
        profile = dict(original['profile'], timezone='Europe/Berlin', follow_device_timezone=True)
        self.assertEqual(self.request('/api', {'action': 'save_profile', 'profile': profile}, 'app')[0], 200)

        phone = snapshot('/api', 'app', 'Pacific/Kiritimati')
        desktop = snapshot('/api/desktop', 'desktop', 'Etc/GMT+12')
        self.assertEqual(phone['effective_timezone'], 'Pacific/Kiritimati')
        self.assertEqual(desktop['effective_timezone'], 'Etc/GMT+12')
        self.assertNotEqual(phone['today'], desktop['today'])
        self.assertEqual(phone['profile'], desktop['profile'])
        self.assertEqual(snapshot('/api', 'app', '../invalid')['effective_timezone'], 'Europe/Berlin')

        profile = dict(phone['profile'], follow_device_timezone=False)
        self.assertEqual(self.request('/api', {'action': 'save_profile', 'profile': profile}, 'app')[0], 200)
        self.assertEqual(snapshot('/api', 'app', 'Pacific/Kiritimati')['effective_timezone'], 'Europe/Berlin')


if __name__ == '__main__':
    unittest.main()
