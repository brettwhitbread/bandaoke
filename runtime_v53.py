"""Data layout, backup cleanup and operator controls for the Windows pilot."""
import os
import re
import shutil
import sqlite3
from pathlib import Path

ROLLBACK = re.compile(
    r"(?:v\d+-code|leader-show|transport-layout|transport-v\d+(?:-code)?|"
    r"(?:output|timing|controls|headphones)-v\d+-code)-backup-[\w-]+$"
)
RUNTIME_FILES = (
    'bandaoke.db', 'bandaoke.db-wal', 'bandaoke.db-shm', 'bandaoke.db-journal',
    '.kiosk_secret.key', '.obs_connection.json', 'push_vapid_private.pem',
    'stage_calibration.json', 'native_audio_config.json',
)
LEGACY_DIRS = ('backups', 'band_leader_data', 'intro_media', 'Pictures')


def data_root(root):
    default = (root.parent if os.name == 'nt' else root) / 'data'
    path = Path(os.environ.get('BANDAOKE_DATA_DIR') or default)
    if os.name == 'nt' and not (path / 'bandaoke.db').is_file():
        raise RuntimeError('Bandaoke data was not found at ' + str(path) + '. Run Start Bandaoke.cmd from the pilot folder.')
    path.mkdir(parents=True, exist_ok=True)
    return path


def linked(path):
    return path.is_symlink() or bool(getattr(path.lstat(), 'st_file_attributes', 0) & 0x400)


def clear_backups(data):
    removed = 0
    for name in ('show-backups', 'backups', 'installer-backups'):
        folder = data / name
        if not folder.is_dir() or linked(folder):
            continue
        for item in folder.iterdir():
            if linked(item):
                continue
            if item.is_dir():
                shutil.rmtree(item)
            elif item.is_file():
                item.unlink()
            else:
                continue
            removed += 1
    return removed


def chat_generation(db):
    row = db.execute("SELECT value FROM settings WHERE key='operator_chat_generation'").fetchone()
    return int(row[0]) if row else 0


def clear_chat(db):
    db.execute("INSERT INTO settings(key,value) VALUES('operator_chat_generation','1') "
               "ON CONFLICT(key) DO UPDATE SET value=CAST(value AS INTEGER)+1")
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='operator_team_messages'").fetchone():
        db.execute('DELETE FROM operator_team_messages')


def clear_show(db, sid):
    # Remove only records belonging to the selected show. Messages use history IDs.
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='guest_messages'").fetchone():
        db.execute('DELETE FROM guest_messages WHERE history_id IN '
                   '(SELECT id FROM guest_request_history WHERE show_id=?)', (sid,))
    for table in ('push_alerts', 'push_stage_state', 'performance_log', 'entries', 'requests', 'guest_request_history'):
        db.execute(f'DELETE FROM {table} WHERE show_id=?', (sid,))


def save_routing(data):
    import urllib.parse
    if os.name != 'nt':
        raise ValueError('Save Cloudflare settings on the Windows show PC.')
    secret = data.get('secret', '')
    url = data.get('url', '')
    if not isinstance(secret, str) or not isinstance(url, str):
        raise ValueError('Enter a valid Cloudflare URL or secret.')
    secret, url = secret.strip(), url.strip()
    if not secret and not url:
        raise ValueError('Enter the Cloudflare secret or control URL.')
    if secret and (len(secret) > 512 or not re.fullmatch(r'[!-~]+', secret)):
        raise ValueError('Enter the Cloudflare secret without spaces.')
    if url:
        parsed = urllib.parse.urlsplit(url)
        if parsed.scheme != 'https' or not parsed.hostname or parsed.username or parsed.password or parsed.fragment:
            raise ValueError('Enter the HTTPS URL for your Cloudflare routing control.')
    import winreg
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, 'Environment') as key:
        if url:
            winreg.SetValueEx(key, 'BANDAOKE_ROUTING_CONTROL_URL', 0, winreg.REG_SZ, url)
        if secret:
            winreg.SetValueEx(key, 'BANDAOKE_ROUTING_CONTROL_SECRET', 0, winreg.REG_SZ, secret)


def open_mc_window(port):
    """Open MC in the Windows default browser after the server binds."""
    import subprocess
    import webbrowser

    url = f'http://localhost:{port}/workspace#mc'
    if os.name == 'nt':
        import winreg
        try:
            choice = r'Software\Microsoft\Windows\Shell\Associations\UrlAssociations\http\UserChoice'
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, choice) as key:
                handler, _ = winreg.QueryValueEx(key, 'ProgId')
            with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, handler + r'\shell\open\command') as key:
                command, _ = winreg.QueryValueEx(key, '')
            match = re.match(r'^\s*(?:"([^"]+)"|(\S+))', command)
            if match:
                executable = Path(os.path.expandvars(match[1] or match[2]))
                browser = executable.name.lower()
                if executable.is_file() and browser in {
                    'msedge.exe', 'chrome.exe', 'firefox.exe', 'brave.exe',
                    'vivaldi.exe', 'opera.exe', 'waterfox.exe', 'librewolf.exe',
                }:
                    flag = '-new-window' if browser in {'firefox.exe', 'waterfox.exe', 'librewolf.exe'} else '--new-window'
                    subprocess.Popen([str(executable), flag, url], close_fds=True)
                    return
        except OSError:
            pass
        try:
            os.startfile(url)
            return
        except OSError as exc:
            print(f'Open {url} in your browser. Windows reported: {exc}')
    else:
        webbrowser.open_new(url)
