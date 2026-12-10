"""Recovery controls connect to the supervisor, not to the Bandaoke webpage."""
from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys
import time

from .config import Config
from .protocol import ProtocolError, read_json, request_json


class Client:
    def __init__(self, config):
        self.config = config

    def _discovery(self):
        value = read_json(self.config.state_dir / 'control.json')
        if not isinstance(value, dict) or value.get('root_id') != self.config.root_id:
            raise ProtocolError('The supervisor is not running for this installation.')
        return value

    def status(self):
        data = self._discovery()
        reply = request_json(data['url'], '/status', data['token'], timeout=2.5)
        if reply.get('root_id') != self.config.root_id or reply.get('daemon_id') != data.get('daemon_id'):
            raise ProtocolError('Supervisor identity did not match its saved record.')
        return reply

    def command(self, action, acknowledge='', force=False):
        self.status()
        data = self._discovery()
        return request_json(data['url'], '/command', data['token'],
                            {'action': action, 'acknowledge': acknowledge, 'force': force}, timeout=max(5, self.config.health_timeout + 3))

    def exit(self):
        self.status()
        data = self._discovery()
        return request_json(data['url'], '/exit', data['token'], {}, timeout=5)


def ensure_supervisor(config_path):
    config_path = Path(config_path).resolve()
    config = Config.from_file(config_path)
    client = Client(config)
    try:
        client.status()
        return client
    except (OSError, ProtocolError, ValueError):
        pass
    config.state_dir.mkdir(parents=True, exist_ok=True)
    logdir = config.state_dir / 'logs'
    logdir.mkdir(exist_ok=True)
    script = Path(__file__).resolve().parents[1] / 'run_supervisor.py'
    executable = Path(sys.executable)
    if os.name == 'nt' and executable.with_name('pythonw.exe').is_file():
        executable = executable.with_name('pythonw.exe')
    kwargs = {'creationflags': subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == 'nt' else {'start_new_session': True}
    with (logdir / 'controller-launch.log').open('ab', buffering=0) as log:
        child = subprocess.Popen([str(executable), str(script), '--config', str(config_path), 'daemon'],
                                 cwd=script.parent, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                                 close_fds=True, **kwargs)
    # Two launchers may race. The kernel lock admits one daemon; either client
    # connects to that daemon rather than starting a second application server.
    deadline = time.monotonic() + 12
    while time.monotonic() < deadline:
        try:
            client.status()
            return client
        except (OSError, ProtocolError, ValueError):
            time.sleep(.15)
    raise ProtocolError('The supervisor did not become available. Check controller-launch.log in ' + str(logdir))

