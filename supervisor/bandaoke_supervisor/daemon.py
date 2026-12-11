"""Independent loopback control service, kept alive while Bandaoke restarts."""
from __future__ import annotations

import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import secrets
import socket
import threading
import time
from urllib.parse import urlsplit
import uuid

from .locking import InstanceLock
from .manager import Manager, LifecycleError
from .protocol import atomic_json, read_json


def open_control_window(manager):
    """Open the installed Supervisor controller without exposing its control token."""
    if os.name != 'nt':
        raise LifecycleError('Open Supervisor is available on the Windows show PC.')
    launcher = manager.config.app_root.parent / 'CONTROL_BANDAOKE.vbs'
    if not launcher.is_file():
        raise LifecycleError('CONTROL_BANDAOKE.vbs was not found beside the Bandaoke folder.')
    os.startfile(str(launcher))


def prompt_workspace_close():
    """Ask after the managed workspace is closed; True means stop server + supervisor."""
    if os.name != 'nt':
        return False
    import ctypes
    MB_YESNO = 0x00000004
    MB_ICONQUESTION = 0x00000020
    MB_SETFOREGROUND = 0x00010000
    MB_TOPMOST = 0x00040000
    IDYES = 6
    result = ctypes.windll.user32.MessageBoxW(
        None,
        'The Bandaoke workspace was closed.\n\nShut down the Bandaoke server and Supervisor too?',
        'Bandaoke Workspace Closed',
        MB_YESNO | MB_ICONQUESTION | MB_SETFOREGROUND | MB_TOPMOST,
    )
    return result == IDYES


def mark_intentional_exit(manager, daemon_id, reason):
    """Best-effort UI signal; failure must never prevent a real shutdown."""
    try:
        atomic_json(manager.config.state_dir / 'intentional_exit.json', {
            'schema_version': 1,
            'root_id': manager.config.root_id,
            'daemon_id': daemon_id,
            'reason': str(reason),
            'timestamp': time.time(),
        })
        return True
    except Exception:
        return False


def workspace_prompt_error(message):
    if os.name != 'nt':
        return
    import ctypes
    MB_OK = 0x00000000
    MB_ICONERROR = 0x00000010
    MB_SETFOREGROUND = 0x00010000
    MB_TOPMOST = 0x00040000
    ctypes.windll.user32.MessageBoxW(None, str(message), 'Bandaoke Supervisor',
                                    MB_OK | MB_ICONERROR | MB_SETFOREGROUND | MB_TOPMOST)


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
                    mark_intentional_exit(manager, daemon_id, 'controller_exit')
                    self.reply(202, {'accepted': True})
                    threading.Thread(target=self.server.shutdown, daemon=True).start()
                    return
                action = data.get('action')
                if action == 'open_control':
                    open_control_window(manager)
                    return self.reply(202, {'accepted': True, 'opened': True})
                if action == 'stop_exit':
                    result = manager.request('stop', acknowledge=data.get('acknowledge', ''))
                    def exit_when_stopped():
                        deadline = time.monotonic() + manager.config.shutdown_timeout + 15
                        while time.monotonic() < deadline:
                            state = manager.status()
                            if state.get('state') == 'stopped' and not state.get('operation'):
                                mark_intentional_exit(manager, daemon_id, 'stop_exit')
                                self.server.shutdown()
                                return
                            if state.get('state') in ('failed', 'recovery_needed') and not state.get('operation'):
                                return
                            time.sleep(.1)
                    threading.Thread(target=exit_when_stopped, daemon=True, name='stop-and-exit-supervisor').start()
                    return self.reply(202, result)
                result = manager.request(action, acknowledge=data.get('acknowledge', ''),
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

        workspace_prompt_lock = threading.Lock()

        def handle_workspace_close():
            if not workspace_prompt_lock.acquire(blocking=False):
                return
            try:
                if not prompt_workspace_close():
                    return
                accepted = False
                last_error = None
                for _ in range(2):
                    state = manager.status()
                    try:
                        manager.request('stop', acknowledge=state.get('warning', ''))
                        accepted = True
                        break
                    except LifecycleError as exc:
                        last_error = exc
                        time.sleep(.15)
                if not accepted:
                    workspace_prompt_error('Bandaoke could not be shut down automatically.\n\n' + str(last_error or 'Open Bandaoke Supervisor for recovery.'))
                    return
                deadline = time.monotonic() + manager.config.shutdown_timeout + 15
                while time.monotonic() < deadline:
                    state = manager.status()
                    if state.get('state') == 'stopped' and not state.get('operation'):
                        mark_intentional_exit(manager, daemon_id, 'workspace_close')
                        control.shutdown()
                        return
                    if state.get('state') in ('failed', 'recovery_needed') and not state.get('operation'):
                        workspace_prompt_error('Bandaoke shutdown did not complete. The Supervisor has been left running for recovery.')
                        return
                    time.sleep(.1)
                workspace_prompt_error('Bandaoke shutdown timed out. The Supervisor has been left running for recovery.')
            finally:
                workspace_prompt_lock.release()

        def monitor():
            previous_browser = manager.status().get('browser_running') is True
            while not done.wait(.25):
                manager.tick()
                state = manager.status()
                browser_now = state.get('browser_running') is True
                if (previous_browser and not browser_now and state.get('state') == 'running'
                        and not state.get('operation') and state.get('server_ready')):
                    threading.Thread(target=handle_workspace_close, daemon=True,
                                     name='workspace-close-prompt').start()
                previous_browser = browser_now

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

