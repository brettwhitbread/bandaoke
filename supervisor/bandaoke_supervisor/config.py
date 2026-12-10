"""Explicit configuration and read-only checks; never create show data."""
from __future__ import annotations

from dataclasses import dataclass, field
import ast
import hashlib
import json
import os
from pathlib import Path
import socket
import sys


class ConfigurationError(RuntimeError):
    pass


@dataclass
class Config:
    app_root: Path
    python_executable: Path
    server_port: int = 8765
    data_dir: Path | None = None
    browser_executable: str | None = None
    browser_enabled: bool = True
    startup_timeout: float = 60.0
    shutdown_timeout: float = 45.0
    browser_close_timeout: float = 8.0
    health_interval: float = 2.0
    health_timeout: float = 2.0
    health_failure_limit: int = 3
    crash_restart_delays: tuple[float, ...] = (2.0, 5.0, 15.0)
    crash_window_seconds: float = 300.0
    state_directory: Path | None = None
    environment: dict[str, str] = field(default_factory=dict)

    def __post_init__(self):
        self.app_root = Path(self.app_root).expanduser().resolve()
        self.python_executable = Path(self.python_executable).expanduser().absolute()
        if self.data_dir is not None:
            self.data_dir = Path(self.data_dir).expanduser().resolve()
        if self.state_directory is not None:
            self.state_directory = Path(self.state_directory).expanduser().resolve()
        if not isinstance(self.server_port, int) or isinstance(self.server_port, bool) or not 1024 <= self.server_port <= 65520:
            raise ConfigurationError('server_port must be an integer between 1024 and 65520.')
        for key in ('startup_timeout', 'shutdown_timeout', 'browser_close_timeout', 'health_interval', 'health_timeout', 'crash_window_seconds'):
            value = getattr(self, key)
            if not isinstance(value, (int, float)) or isinstance(value, bool) or not 0 < value <= 3600:
                raise ConfigurationError(key + ' must be positive and no greater than 3600 seconds.')
        if type(self.health_failure_limit) is not int or not 1 <= self.health_failure_limit <= 30:
            raise ConfigurationError('health_failure_limit must be 1 to 30.')
        if not isinstance(self.browser_enabled, bool):
            raise ConfigurationError('browser_enabled must be true or false.')
        if not isinstance(self.crash_restart_delays, (list, tuple)) or len(self.crash_restart_delays) > 5:
            raise ConfigurationError('Specify at most five crash restart delays; an empty list disables recovery.')
        self.crash_restart_delays = tuple(self.crash_restart_delays)
        if any(not isinstance(x, (float, int)) or isinstance(x, bool) or not 0 <= x <= 300 for x in self.crash_restart_delays):
            raise ConfigurationError('Crash delays must be between 0 and 300 seconds.')
        if not isinstance(self.environment, dict) or any(not isinstance(k, str) or not k or not isinstance(v, str) or '\0' in k + v or '=' in k for k, v in self.environment.items()):
            raise ConfigurationError('environment must contain text names and values.')
        if any(k.upper().startswith('BANDAOKE_SUPERVISOR_') or k.upper() in ('BANDAOKE_SUPERVISED', 'BANDAOKE_DATA_DIR', 'PORT') for k in self.environment):
            raise ConfigurationError('Lifecycle, PORT and BANDAOKE_DATA_DIR environment keys are reserved. Use data_dir for the show folder.')

    @property
    def root_id(self):
        return hashlib.sha256(os.path.normcase(str(self.app_root)).encode('utf-8')).hexdigest()[:20]

    @property
    def state_dir(self):
        if self.state_directory is not None:
            return self.state_directory
        base = Path(os.environ.get('LOCALAPPDATA', str(Path.home() / '.local' / 'state')))
        return base / 'Bandaoke' / 'Supervisor' / self.root_id

    @property
    def browser_profile(self):
        return self.state_dir / 'browser-profile'

    @property
    def server_script(self):
        return self.app_root / 'server.py'

    @property
    def command(self):
        return [str(self.python_executable), '-u', '-B', str(self.server_script)]

    @classmethod
    def from_file(cls, path):
        with open(path, encoding='utf-8-sig') as stream:
            obj = json.load(stream)
        if not isinstance(obj, dict) or obj.pop('schema_version', 1) != 1:
            raise ConfigurationError('Unsupported supervisor configuration version.')
        allowed = set(cls.__dataclass_fields__)
        if set(obj) - allowed:
            raise ConfigurationError('Unknown configuration fields: ' + ', '.join(sorted(set(obj) - allowed)))
        try:
            return cls(**obj)
        except TypeError as exc:
            raise ConfigurationError('Configuration requires app_root and python_executable.') from exc


def port_available(port, host='127.0.0.1'):
    """A best-effort exclusive bind probe, followed by verified child readiness."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        if os.name == 'nt':
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        else:
            # POSIX allows an exited server's TIME_WAIT sockets to coexist with
            # a new bind, but still rejects an existing listening TCP socket.
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind((host, port))
        except OSError:
            return False
        return True


def service_ports(config):
    # Ports used by the V95 pad listeners are part of the same server process.
    offsets = [0, 10, 11, 12]
    pad_access = config.app_root / 'pad_access.py'
    if pad_access.is_file():
        for node in ast.parse(pad_access.read_text(encoding='utf-8-sig')).body:
            if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == 'PORT_OFFSETS' for t in node.targets):
                try:
                    value = ast.literal_eval(node.value)
                    if isinstance(value, dict) and all(type(x) is int and 0 <= x <= 100 for x in value.values()):
                        offsets = [0, *value.values()]
                except (ValueError, TypeError):
                    pass
    ports = sorted({config.server_port + offset for offset in offsets})
    if any(port > 65535 for port in ports):
        raise ConfigurationError('Configured pad offsets exceed the valid port range.')
    return ports


def preflight(config):
    if not config.server_script.is_file():
        raise ConfigurationError('server.py was not found in the configured application folder.')
    if not config.python_executable.is_file():
        raise ConfigurationError('The configured Python interpreter was not found.')
    if (config.app_root / '.bandaoke-versions' / 'pending.json').exists():
        raise ConfigurationError('Complete the pending software rollback using the original launcher, then re-integrate the supervisor.')
    source = config.server_script.read_text(encoding='utf-8-sig')
    ast.parse(source, filename='server.py')
    if 'BANDAOKE_SUPERVISOR_INTEGRATION_V1' not in source or not (config.app_root / 'bandaoke_supervisor_bridge.py').is_file():
        raise ConfigurationError('Supervisor integration is missing. Run the integration installer before starting.')
    folder = config.data_dir or Path(os.environ.get('BANDAOKE_DATA_DIR', str(config.app_root.parent / 'data')))
    if not (folder / 'bandaoke.db').is_file():
        raise ConfigurationError('The existing show database was not found. Check data_dir; a new database will not be created.')
    occupied = [port for port in service_ports(config) if not port_available(port)]
    if occupied:
        raise ConfigurationError('A process is already using Bandaoke port(s) ' + ', '.join(map(str, sorted(occupied))) + '. It was left running; close the previous Bandaoke session first.')
    if config.browser_enabled:
        from .windows import locate_browser
        locate_browser(config.browser_executable)

