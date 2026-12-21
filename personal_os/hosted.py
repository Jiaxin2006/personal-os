"""Desktop client for an explicitly configured always-on Personal OS workspace."""
import json
import os
from pathlib import Path
import re
import tempfile
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from personal_os.i18n import _, english

MAX_BACKUP = 32 * 1024 * 1024
TOKEN = re.compile(r'[A-Za-z0-9_-]{43}')
CONNECT_ERROR = '无法连接 Personal OS 服务器，请检查网络和服务器地址。'


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, message, headers, url):
        # Never forward a pairing code to a different origin.
        return None


def origin_address(value):
    if not isinstance(value, str):
        raise ValueError(_('请输入有效的 HTTPS 服务器地址。'))
    address = urlsplit(value.strip())
    if (address.scheme != 'https' or not address.hostname or address.username is not None
            or address.password is not None or address.query or address.fragment
            or address.path not in ('', '/')):
        raise ValueError(_('请输入有效的 HTTPS 服务器地址。'))
    # Accessing port also validates it.
    if address.port is not None and not 0 < address.port <= 65535:
        raise ValueError(_('请输入有效的 HTTPS 服务器地址。'))
    return 'https://' + address.netloc


def settings_path(root):
    return root / 'hosted-access.json'


def configuration(root):
    path = settings_path(root)
    return json.loads(path.read_text(encoding='utf-8')) if path.is_file() else None


def local_details(config):
    return {name: config[name] for name in ('origin', 'app', 'timer')}


def call(config, path, data=None):
    language = 'en' if english() else 'zh'
    headers = {'Authorization': 'Bearer ' + config['desktop'], 'Accept-Language': language,
               'Accept': 'application/json', 'Content-Type': 'application/json'}
    request = Request(config['origin'] + path, data, headers, method='GET' if data is None else 'POST')
    try:
        with build_opener(NoRedirect()).open(request, timeout=16) as response:
            content = response.read(MAX_BACKUP + 1)
    except HTTPError as exc:
        if exc.code == 401:
            raise ValueError(_('服务器配对码无效。')) from None
        try:
            body = json.loads(exc.read(4096)) if 400 <= exc.code < 500 else None
        except (ValueError, AttributeError):
            body = None
        finally:
            exc.close()
        if isinstance(body, dict) and body.get('code') == 'overlap_conflict' and body.get('error'):
            from personal_os import domain
            raise domain.OverlapConflictError(body['error'], body.get('conflicts', [])) from None
        error = body.get('error') if isinstance(body, dict) else None
        raise ValueError(error or _(CONNECT_ERROR)) from None
    except (URLError, OSError, ValueError):
        raise ValueError(_(CONNECT_ERROR)) from None
    if len(content) > MAX_BACKUP:
        raise ValueError(_('服务器备份超过大小限制。'))
    return content


def connect(root, request):
    config = {'origin': origin_address(request.get('origin'))}
    for scope in ('desktop', 'app', 'timer'):
        value = request.get(scope)
        if not isinstance(value, str) or not TOKEN.fullmatch(value):
            raise ValueError(_('服务器配对码无效。'))
        config[scope] = value
    snapshot = json.loads(call(config, '/api/desktop', b'{"action":"snapshot"}'))
    if not isinstance(snapshot.get('profile'), dict) or snapshot.get('workspace_kind') != 'hosted':
        raise ValueError(_(CONNECT_ERROR))
    path = settings_path(root)
    with tempfile.NamedTemporaryFile(mode='w', dir=root, delete=False) as stream:
        json.dump(config, stream)
    staged = Path(stream.name)
    try:
        staged.replace(path)
    finally:
        staged.unlink(missing_ok=True)
    return {'ok': True}


def dispatch(config, request):
    action = request.get('action', 'snapshot')
    if action == 'timer' and request.get('command') in ('sleep', 'wake', 'tick'):
        # Power changes on a client do not interrupt the server's timer.
        return {'ok': True}
    if action == 'export':
        destination = Path(request['path']).expanduser()
        if destination.exists() and not request.get('overwrite'):
            raise ValueError(_('备份文件已存在，请换一个文件名'))
        data = call(config, '/api/desktop/backup')
        with tempfile.NamedTemporaryFile(dir=destination.parent, delete=False) as stream:
            stream.write(data)
        staged = Path(stream.name)
        try:
            if request.get('overwrite') is True:
                staged.replace(destination)
            else:
                os.link(staged, destination)
        finally:
            staged.unlink(missing_ok=True)
        return {'path': str(destination)}
    if action == 'import':
        with Path(request['path']).expanduser().open('rb') as stream:
            data = stream.read(MAX_BACKUP + 1)
        if len(data) > MAX_BACKUP:
            raise ValueError(_('服务器备份超过大小限制。'))
        return json.loads(call(config, '/api/desktop/backup', data))
    result = json.loads(call(config, '/api/desktop', json.dumps(request).encode('utf-8')))
    if action == 'snapshot':
        result['source'] = {'path': config['origin'], 'warnings': [], 'read_only': True}
        result['hosted_access'] = local_details(config)
    return result
