"""Small authenticated, direct loopback protocol. No proxies or redirects."""
from __future__ import annotations

import json
import os
from pathlib import Path
import secrets
import tempfile
from urllib.parse import urlsplit
import urllib.error
import urllib.request


class ProtocolError(RuntimeError):
    pass


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def request_json(base_url, path, token, data=None, timeout=2.0):
    parsed = urlsplit(base_url)
    if parsed.scheme != 'http' or parsed.hostname != '127.0.0.1' or not parsed.port or parsed.username or parsed.password or parsed.query or parsed.fragment or parsed.path not in ('', '/'):
        raise ProtocolError('Control address must be an explicit loopback HTTP port.')
    if not isinstance(token, str) or len(token) < 32:
        raise ProtocolError('Missing lifecycle authentication token.')
    raw = None if data is None else json.dumps(data).encode('utf-8')
    req = urllib.request.Request(base_url.rstrip('/') + path, data=raw,
                                 headers={'Authorization': 'Bearer ' + token, 'Content-Type': 'application/json'})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    try:
        with opener.open(req, timeout=timeout) as response:
            payload = response.read(65537)
            if len(payload) > 65536:
                raise ProtocolError('Lifecycle response was too large.')
            value = json.loads(payload)
            if not isinstance(value, dict):
                raise ProtocolError('Invalid lifecycle response.')
            return value
    except urllib.error.HTTPError as exc:
        try:
            message = json.loads(exc.read(8192)).get('error', 'Control request rejected.')
        except (ValueError, AttributeError):
            message = 'Control request rejected (HTTP ' + str(exc.code) + ').'
        raise ProtocolError(str(message)) from None
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
        raise ProtocolError('Lifecycle endpoint did not respond: ' + type(exc).__name__) from None


def atomic_json(path, obj):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix='.' + path.name + '-', dir=path.parent)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            json.dump(obj, stream, ensure_ascii=False, indent=2)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        if os.name != 'nt':
            os.chmod(path, 0o600)
    finally:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass


def read_json(path):
    try:
        with open(path, encoding='utf-8') as stream:
            return json.load(stream)
    except FileNotFoundError:
        return None


class AppClient:
    def __init__(self, config, instance, token, pid):
        self.url = 'http://127.0.0.1:' + str(config.server_port)
        self.instance, self.token, self.pid = instance, token, pid
        self.app_root = str(config.app_root)
        self.timeout = config.health_timeout

    def health(self):
        value = request_json(self.url, '/api/supervisor/health', self.token, timeout=self.timeout)
        # The listener may legitimately run in a child process of the owned
        # launcher.  Identity is therefore proven by the unguessable per-launch
        # bearer token (required by the endpoint), the per-launch instance ID,
        # and the configured application root.  PID remains diagnostic only.
        if value.get('instance') != self.instance:
            raise ProtocolError('Server instance does not match this supervisor launch. No control action was sent.')
        try:
            actual_root = os.path.normcase(os.path.realpath(str(value.get('app_root') or '')))
            expected_root = os.path.normcase(os.path.realpath(self.app_root))
        except (TypeError, ValueError, OSError):
            actual_root = ''
            expected_root = self.app_root
        if not actual_root or actual_root != expected_root:
            raise ProtocolError('Server application folder does not match the configured Bandaoke installation. No control action was sent.')
        return value

    def stop(self):
        self.health()  # Never send stop to a process which replaced our listener.
        return request_json(self.url, '/api/supervisor/stop', self.token,
                            {'instance': self.instance}, timeout=self.timeout)

