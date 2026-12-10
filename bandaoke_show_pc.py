"""Local controls for the Windows show PC."""
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import time
from urllib.parse import urlsplit
import uuid

ENDPOINT = '/api/settings/show-pc'
INSTANCE = uuid.uuid4().hex
LOCK = threading.Lock()
ACTION = None

def matches(request_target):
    try:
        return urlsplit(request_target).path == ENDPOINT
    except ValueError:
        return False

def playback_warning(connect, telemetry):
    with connect() as db:
        entry = db.execute(
            "SELECT song FROM entries WHERE show_id=(SELECT id FROM shows WHERE active=1) "
            "AND status='performing' ORDER BY id LIMIT 1"
        ).fetchone()
    if entry:
        return 'On stage: ' + str(entry['song']) + '. This action may interrupt playback.'
    telemetry = telemetry.copy()
    received = telemetry.get('received_monotonic')
    if telemetry.get('playing') and received is not None and time.monotonic() - received < 5:
        return 'A song is playing. This action may interrupt playback.'
    return ''

def is_local(handler):
    return handler.local_admin() and not any(
        handler.headers.get(name) for name in
        ('Forwarded', 'X-Forwarded-For', 'X-Forwarded-Host', 'CF-Connecting-IP')
    )

def serve(handler, root, playback_warning):
    global ACTION
    if not is_local(handler):
        return handler.send(403, {'error': 'Open Settings on localhost on the show PC.'})
    launcher = root.parent / 'START_BANDAOKE.cmd'
    restart_available = os.name == 'nt' and launcher.is_file()
    if handler.command == 'GET':
        return handler.send(200, {'instance': INSTANCE, 'restart_available': restart_available,
                                  'warning': playback_warning()})
    if (handler.headers.get('Origin') != 'http://' + handler.headers.get('Host', '') or
            handler.headers.get('Content-Type', '').split(';', 1)[0] != 'application/json'):
        return handler.send(403, {'error': 'Open Settings directly on the show PC.'})
    try:
        size = int(handler.headers.get('Content-Length', 0))
        if not 0 < size <= 1024:
            raise ValueError()
        data = json.loads(handler.rfile.read(size))
        action = data.get('action') if isinstance(data, dict) else None
        if action not in ('restart', 'shutdown'):
            raise ValueError()
    except (ValueError, TypeError):
        return handler.send(400, {'error': 'Invalid show PC command.'})

    with LOCK:
        if ACTION is not None:
            return handler.send(409, {'error': 'Bandaoke is already stopping.'})
        warning = playback_warning()
        if warning and data.get('acknowledged_warning') != warning:
            return handler.send(409, {'warning': warning})
        if action == 'restart':
            if not restart_available:
                return handler.send(503, {'error': 'START_BANDAOKE.cmd was not found beside the Bandaoke folder.'})
            try:
                subprocess.Popen(
                    [sys.executable, '-B', str(Path(__file__).resolve()), str(os.getpid()), str(launcher)],
                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    creationflags=subprocess.CREATE_NO_WINDOW,
                )
            except OSError as exc:
                return handler.send(503, {'error': 'Could not start the restart helper: ' + str(exc)})
        ACTION = action
    try:
        return handler.send(202, {'instance': INSTANCE})
    finally:
        threading.Thread(target=handler.server.shutdown, name='bandaoke-shutdown', daemon=True).start()

def relaunch(pid, launcher):
    # Wait for Windows to release the server socket and backup lock on process exit.
    import ctypes
    from ctypes import wintypes
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
    kernel.WaitForSingleObject.restype = wintypes.DWORD
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    process = kernel.OpenProcess(0x00100000, False, pid)
    if process:
        try:
            if kernel.WaitForSingleObject(process, 90000) != 0:
                return
        finally:
            kernel.CloseHandle(process)
    elif ctypes.get_last_error() != 87:  # PID no longer exists.
        return
    subprocess.Popen(
        [str(Path(os.environ['SystemRoot']) / 'System32' / 'cmd.exe'), '/d', '/c', launcher.name],
        cwd=launcher.parent, creationflags=subprocess.CREATE_NEW_CONSOLE,
    )

if __name__ == '__main__':
    relaunch(int(sys.argv[1]), Path(sys.argv[2]))
