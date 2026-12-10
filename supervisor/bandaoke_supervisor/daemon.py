"""Independent loopback control service, kept alive while Bandaoke restarts."""
from __future__ import annotations

import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import logging
from logging.handlers import RotatingFileHandler
import os
import secrets
import socket
import threading
import time
from urllib.parse import urlsplit
import uuid

from .locking import InstanceLock
from .manager import Manager, LifecycleError
from .protocol import atomic_json, read_json


class ControlServer(ThreadingHTTPServer):
    allow_reuse_address = os.name != 'nt'
    daemon_threads = True

    def server_bind(self):
        if os.name == 'nt':
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        return super().server_bind()


def make_handler(manager, token, daemon_id):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = 'HTTP/1.0'

        def setup(self):
            super().setup()
            self.connection.settimeout(4)

        def log_message(self, *args):
            pass  # Never log authentication headers, request bodies or tokens.

        def reply(self, status, value):
            payload = json.dumps(value).encode('utf-8')
            try:
                self.send_response(status)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(payload)))
                self.send_header('Cache-Control', 'no-store')
                self.send_header('X-Content-Type-Options', 'nosniff')
                self.end_headers()
                self.wfile.write(payload)
            except (BrokenPipeError, ConnectionResetError):
                pass

        def authorized(self):
            expected = '127.0.0.1:' + str(self.server.server_port)
            if self.client_address[0] != '127.0.0.1' or self.headers.get('Host') != expected:
                return False
            if any(name in self.headers for name in ('Origin', 'Forwarded', 'X-Forwarded-For', 'X-Forwarded-Host', 'CF-Connecting-IP', 'CF-Ray')):
                return False
            return hmac.compare_digest(self.headers.get('Authorization', ''), 'Bearer ' + token)

        def do_GET(self):
            if not self.authorized():
                return self.reply(403, {'error': 'Local authenticated supervisor access is required.'})
            if self.path != '/status':
                return self.reply(404, {'error': 'Unknown control endpoint.'})
            return self.reply(200, {**manager.status(), 'daemon_id': daemon_id})

        def do_POST(self):
            if not self.authorized():
                return self.reply(403, {'error': 'Local authenticated supervisor access is required.'})
            if self.path not in ('/command', '/exit'):
                return self.reply(404, {'error': 'Unknown control endpoint.'})
            try:
                if self.headers.get('Transfer-Encoding'):
                    raise ValueError('Chunked bodies are not accepted.')
                size = int(self.headers.get('Content-Length', '0'))
                if not 0 < size <= 4096 or self.headers.get_content_type() != 'application/json':
                    raise ValueError('Use a small JSON command.')
                data = json.loads(self.rfile.read(size))
                if not isinstance(data, dict):
                    raise ValueError('Expected a JSON object.')
                if self.path == '/exit':
                    state = manager.status()
                    if state['state'] != 'stopped' or state['operation']:
                        raise LifecycleError('Stop Bandaoke before exiting its supervisor.')
                    self.reply(202, {'accepted': True})
                    threading.Thread(target=self.server.shutdown, daemon=True).start()
                    return
                result = manager.request(data.get('action'), acknowledge=data.get('acknowledge', ''),
                                         force=data.get('force') is True)
                return self.reply(202, result)
            except LifecycleError as exc:
                return self.reply(409, {'error': str(exc), 'warning': manager.status().get('warning', '')})
            except (ValueError, TypeError, TimeoutError) as exc:
                return self.reply(400, {'error': 'Invalid supervisor command: ' + str(exc)})

    return Handler


def configure_logging(folder):
    folder.mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger('bandaoke.supervisor')
    logger.setLevel(logging.INFO)
    handler = RotatingFileHandler(folder / 'supervisor.log', maxBytes=2_000_000, backupCount=4, encoding='utf-8')
    handler.setFormatter(logging.Formatter('%(asctime)s %(levelname)s %(message)s'))
    logger.addHandler(handler)
    return handler


def serve(config):
    with InstanceLock(config.state_dir / 'supervisor.lock'):
        logger_handler = configure_logging(config.state_dir / 'logs')
        previous = read_json(config.state_dir / 'control.json')
        port, token = 0, secrets.token_urlsafe(48)
        if previous:
            if not isinstance(previous, dict) or previous.get('root_id') != config.root_id:
                raise LifecycleError('Control metadata is invalid or belongs to another installation.')
            parsed = urlsplit(previous.get('url', ''))
            if parsed.scheme != 'http' or parsed.hostname != '127.0.0.1' or not parsed.port or parsed.username or parsed.password or parsed.path or parsed.query or parsed.fragment:
                raise LifecycleError('Recorded control address is invalid. Existing processes were left untouched.')
            if not isinstance(previous.get('token'), str) or len(previous['token']) < 32:
                raise LifecycleError('Recorded control authentication is invalid.')
            # A surviving server retains this address and token in its environment.
            port, token = parsed.port, previous['token']
        manager = Manager(config)
        daemon_id = uuid.uuid4().hex
        deadline = time.monotonic() + 8
        while True:
            try:
                control = ControlServer(('127.0.0.1', port), make_handler(manager, token, daemon_id))
                break
            except OSError:
                if not port or time.monotonic() >= deadline:
                    raise
                # Keep the original port for a surviving server's adapter.
                # Never replace or kill an unrelated listener to obtain it.
                time.sleep(.2)
        manager.control_url = 'http://127.0.0.1:' + str(control.server_port)
        manager.control_token = token
        atomic_json(config.state_dir / 'control.json', {'schema_version': 1, 'root_id': config.root_id,
                    'url': manager.control_url, 'token': token, 'daemon_id': daemon_id, 'pid': os.getpid()})
        manager.recover()
        done = threading.Event()

        def monitor():
            while not done.wait(.25):
                manager.tick()

        thread = threading.Thread(target=monitor, daemon=True, name='bandaoke-monitor')
        thread.start()
        try:
            control.serve_forever(poll_interval=.2)
        finally:
            done.set()
            thread.join(timeout=config.health_timeout + 2)
            control.server_close()
            manager.detach()
            logging.getLogger('bandaoke.supervisor').removeHandler(logger_handler)
            logger_handler.close()

