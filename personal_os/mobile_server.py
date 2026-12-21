"""Personal OS web companion for a local or always-on workspace."""
import argparse
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile
import time

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from personal_os import cli, hosted

HERE = Path(__file__).resolve().parent
ASSETS = HERE / 'mobile'
STATIC = {
    '/': ('index.html', 'text/html; charset=utf-8'),
    '/app.js': ('app.js', 'text/javascript; charset=utf-8'),
    '/style.css': ('style.css', 'text/css; charset=utf-8'),
    '/manifest.webmanifest': ('manifest.webmanifest', 'application/manifest+json'),
    '/icon.png': ('icon.png', 'image/png'),
}
ACTIONS = {'snapshot', 'timer', 'add_activity', 'delete_activity', 'complete_task',
           'save_review', 'save_profile'}
TIMER_COMMANDS = {'start', 'pause', 'resume', 'stop', 'switch', 'discard', 'restore'}
SHORTCUTS = {'start', 'stop', 'toggle'}
MAX_BODY = 256 * 1024


def credentials_path():
    return cli.data_root() / 'mobile-access.json'


def credentials():
    return json.loads(credentials_path().read_text(encoding='utf-8'))


def pair(rotate=False, hosted_mode=False):
    path = credentials_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    previous = credentials() if path.exists() and not rotate else {}
    scopes = ('app', 'timer', 'desktop') if hosted_mode else ('app', 'timer')
    if all(name in previous for name in scopes):
        return previous
    value = {name: previous.get(name) or secrets.token_urlsafe(32) for name in scopes}
    with tempfile.NamedTemporaryFile(mode='w', dir=path.parent, delete=False) as temp:
        json.dump(value, temp)
    staged = Path(temp.name)
    try:
        if rotate or previous:
            staged.replace(path)
        else:
            try:
                os.link(staged, path)
            except FileExistsError:
                return credentials()
    finally:
        staged.unlink(missing_ok=True)
    return value


def backend(request, language, hosted_mode=False):
    environment = {**os.environ, 'PERSONAL_OS_LANGUAGE': language, 'PYTHONUTF8': '1',
                   'PERSONAL_OS_MOBILE_REQUEST': '1'}
    if hosted_mode:
        environment['PERSONAL_OS_HOSTED_SERVER'] = '1'
    result = subprocess.run(
        [sys.executable, '-B', str(HERE / 'cli.py')],
        input=json.dumps(request), text=True, capture_output=True, env=environment,
        timeout=25, check=False,
    )
    return json.loads(result.stdout)


class CompanionServer(HTTPServer):
    parent_pid = None
    hosted_mode = False

    def server_activate(self):
        super().server_activate()
        self.next_heartbeat = time.monotonic()

    def get_request(self):
        connection, address = super().get_request()
        connection.settimeout(5)
        return connection, address

    def service_actions(self):
        if self.parent_pid is not None and os.getppid() != self.parent_pid:
            raise SystemExit
        if self.hosted_mode or time.monotonic() < self.next_heartbeat:
            return
        self.next_heartbeat = time.monotonic() + 15
        try:
            backend({'action': 'mobile_heartbeat'}, 'en')
        except (OSError, ValueError, subprocess.SubprocessError):
            pass


class Handler(BaseHTTPRequestHandler):
    def handle(self):
        try:
            super().handle()
        except (BrokenPipeError, ConnectionResetError):
            # Mobile browsers can close in-flight responses when backgrounded.
            pass

    def log_message(self, format, *args):
        # Pairing codes and personal data never enter the request log.
        pass

    def send_bytes(self, status, data, content_type):
        self.send_response(status)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(data)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Referrer-Policy', 'no-referrer')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Content-Security-Policy',
                         "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
        self.end_headers()
        self.wfile.write(data)

    def send_json(self, status, value):
        self.send_bytes(status, json.dumps(value, ensure_ascii=False).encode('utf-8'),
                        'application/json; charset=utf-8')

    def do_GET(self):
        if self.path == '/api/desktop/backup' and self.hosted_mode:
            if self.authorize('desktop'):
                self.workspace_backup()
            return
        if self.path == '/health':
            self.send_json(HTTPStatus.OK, {'ok': True})
            return
        asset = STATIC.get(self.path)
        if not asset:
            self.send_json(HTTPStatus.NOT_FOUND, {'error': 'Not found'})
            return
        name, content_type = asset
        path = ASSETS / name
        if name == 'icon.png':
            packaged = HERE.parent.parent / 'AppIcon.png'
            path = packaged if packaged.is_file() else HERE.parent / 'assets/icons/AppIcon.png'
        self.send_bytes(HTTPStatus.OK, path.read_bytes(), content_type)

    @property
    def hosted_mode(self):
        return getattr(self.server, 'hosted_mode', False)

    @property
    def language(self):
        return 'zh' if self.headers.get('Accept-Language', '').lower().startswith('zh') else 'en'

    def authorize(self, scope):
        try:
            expected = ('Bearer ' + credentials()[scope]).encode('ascii')
        except (OSError, ValueError, KeyError):
            self.send_json(HTTPStatus.SERVICE_UNAVAILABLE, {'error': 'Pairing is unavailable'})
            return False
        supplied = self.headers.get('Authorization', '').encode('utf-8')
        if not secrets.compare_digest(supplied, expected):
            self.send_json(HTTPStatus.UNAUTHORIZED, {'error': 'Pairing code required'})
            return False
        return True

    def read_body(self, maximum):
        length = int(self.headers.get('Content-Length', '0'))
        if not 0 < length <= maximum or self.headers.get_content_type() != 'application/json':
            raise ValueError
        body = self.rfile.read(length)
        if len(body) != length:
            raise ValueError
        return body

    def workspace_backup(self, content=None):
        with tempfile.TemporaryDirectory(prefix='personal-os-backup-transfer-') as temp:
            path = Path(temp) / 'workspace.json'
            if content is not None:
                path.write_bytes(content)
            request = {'action': 'export' if content is None else 'import', 'path': str(path)}
            response = self.execute(request)
            if response is None:
                return
            if content is not None:
                self.send_json(HTTPStatus.OK, response)
                return
            with path.open('rb') as stream:
                data = stream.read(hosted.MAX_BACKUP + 1)
            if len(data) > hosted.MAX_BACKUP:
                self.send_json(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, {'error': 'Backup exceeds the size limit'})
                return
            self.send_bytes(HTTPStatus.OK, data, 'application/json; charset=utf-8')

    def do_POST(self):
        scope = {'/api': 'app', '/api/timer': 'timer'}.get(self.path)
        if self.hosted_mode and self.path in ('/api/desktop', '/api/desktop/backup'):
            scope = 'desktop'
        if scope is None:
            self.send_json(HTTPStatus.NOT_FOUND, {'error': 'Not found'})
            return
        if not self.authorize(scope):
            return
        is_backup = self.path == '/api/desktop/backup'
        try:
            body = self.read_body(hosted.MAX_BACKUP if is_backup else MAX_BODY)
            request = json.loads(body)
            if not isinstance(request, dict):
                raise ValueError
            if is_backup:
                if request.get('format') != 'personal-os-backup':
                    raise ValueError
            elif scope == 'timer':
                if request.get('command') not in SHORTCUTS:
                    raise ValueError
                request = {'action': 'mobile_shortcut', 'command': request['command'],
                           'category': request.get('category'), 'device_timezone': request.get('device_timezone')}
            elif (request.get('action') not in ACTIONS
                  or request['action'] == 'timer' and request.get('command') not in TIMER_COMMANDS):
                raise ValueError
            elif request['action'] == 'save_profile' and not isinstance(request.get('profile', {}).get('revision'), int):
                raise ValueError
        except (ValueError, TypeError, AttributeError):
            self.send_json(HTTPStatus.BAD_REQUEST, {'error': 'Invalid request'})
            return
        if is_backup:
            self.workspace_backup(body)
            return
        response = self.execute(request)
        if response is not None:
            if request.get('action') == 'snapshot':
                response.pop('source', None)
                response['workspace_kind'] = 'hosted' if self.hosted_mode else 'mac'
            self.send_json(HTTPStatus.OK, response)

    def execute(self, request):
        try:
            response = backend(request, self.language, self.hosted_mode)
        except (OSError, ValueError, subprocess.SubprocessError):
            self.send_json(HTTPStatus.SERVICE_UNAVAILABLE, {'error': 'The workspace could not complete the request'})
            return None
        if 'error' in response:
            if response.pop('_invalid_request', False):
                self.send_json(HTTPStatus.CONFLICT, response)
            else:
                self.send_json(HTTPStatus.SERVICE_UNAVAILABLE, {'error': 'The workspace could not complete the request'})
            return None
        return response


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', default=8765, type=int)
    parser.add_argument('--hosted', action='store_true', help='Use a continuous timer and enable desktop access')
    parser.add_argument('--desktop-parent', type=int, help=argparse.SUPPRESS)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--pair', action='store_true', help='Print the private pairing codes')
    mode.add_argument('--rotate', action='store_true', help='Replace both pairing codes')
    args = parser.parse_args()
    if args.pair or args.rotate:
        print(json.dumps(pair(rotate=args.rotate, hosted_mode=args.hosted)))
        return
    value = pair(hosted_mode=args.hosted)
    with CompanionServer(('127.0.0.1', args.port), Handler) as server:
        server.parent_pid = args.desktop_parent
        server.hosted_mode = args.hosted
        if args.desktop_parent is not None:
            print(json.dumps(value), flush=True)
        else:
            print('Personal OS mobile is listening on http://127.0.0.1:%d' % server.server_port, flush=True)
        server.serve_forever()


if __name__ == '__main__':
    main()
