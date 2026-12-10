"""Single show player, read-only console state and shared stage alerts."""
import json
import secrets
import v95_pc_timing
import threading
import time
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

lock = threading.Condition()
owner = None
snapshot = {}
waveform = None
catalog = {}
seen = 0
pending = {}
queue = []
alert = {}
alert_until = 0
BASE = Path(__file__).resolve().parent
SCORE_FIELDS = (
    'id', 'title', 'artist', 'name', 'duration', 'revision', 'project', 'preparation',
    'details', 'source_to_stems_semitones', 'bars', 'lyrics', 'chords', 'notes',
    'meters', 'key_changes', 'tempo', 'default_capo', 'sync_offsets',
    'base_key', 'originalKey', 'original_key', 'key',
)
PROJECT_FIELDS = (
    'tempo', 'bpm', 'duration', 'rhythmGuitar', 'chords', 'lyrics', 'sections',
    'songSections', 'gpInstrumentFlow', 'gp_instrument_flow', 'instrumentFlow',
    'gpTracks', 'instrumentTracks', 'base_key', 'baseKey', 'original_key',
    'originalKey', 'songKey', 'key', 'keySignature',
)


def html(handler, body):
    handler.send_response(200)
    handler.send_header('Content-Type', 'text/html; charset=utf-8')
    handler.send_header('Cache-Control', 'no-store')
    handler.send_header('Content-Length', str(len(body)))
    handler.end_headers()
    handler.wfile.write(body)


def active(token):
    with lock:
        return bool(owner and owner == token)


def player_online():
    return bool(owner and time.monotonic() - seen < 4)


def payload(handler, limit):
    size = int(handler.headers.get('Content-Length', 0))
    if not 0 <= size <= limit:
        raise ValueError('Invalid request size')
    raw = handler.rfile.read(size)
    data = json.loads(raw) if raw else {}
    if not isinstance(data, dict):
        raise ValueError('Expected a JSON object')
    return data


def stage_alert(handler, params):
    global alert, alert_until
    if handler.command == 'GET':
        after = params.get('after', [None])[0]
        with lock:
            if params.get('snapshot') != ['1']:
                lock.wait_for(lambda: alert.get('id') != after, timeout=5)
            remaining = max(0, round((alert_until - time.monotonic()) * 1000))
            reply = {**alert, 'remaining': remaining}
        return handler.send(200, reply)

    data = payload(handler, 2048)
    kind, message, button = (data.get(k, '') for k in ('kind', 'message', 'button'))
    if not isinstance(kind, str) or kind not in ('warning', 'celebration', 'clear'):
        raise ValueError('Invalid stage alert')
    if not isinstance(message, str) or not isinstance(button, str) or len(message) > 120 or len(button) > 64:
        raise ValueError('Invalid stage alert')
    duration = {'warning': 5, 'celebration': 9, 'clear': 0}[kind]
    with lock:
        alert = {'id': secrets.token_hex(12), 'kind': kind, 'message': message, 'button': button}
        alert_until = time.monotonic() + duration
        lock.notify_all()
        reply = {**alert, 'remaining': duration * 1000}
    return handler.send(200, reply)


def score(handler, params, storage):
    arrangement = params.get('arrangement', [''])[0]
    with lock:
        flow = snapshot.get('flow', {}) if player_online() else {}
        song_id = flow.get('id')
        if not song_id or arrangement != flow.get('arrangement'):
            return handler.send(409, {'error': 'The active arrangement changed'})
    try:
        song = storage.get(song_id)
    except (KeyError, ValueError, OSError):
        return handler.send(404, {'error': 'Active arrangement unavailable'})
    if flow.get('revision') is not None and str(song.get('revision')) != str(flow['revision']):
        return handler.send(409, {'error': 'Reload the updated arrangement on the show computer'})
    result = {key: song[key] for key in SCORE_FIELDS if key in song}
    for key in ('project', 'preparation', 'details'):
        project = result.get(key)
        if isinstance(project, str):
            try:
                project = json.loads(project)
            except ValueError:
                project = {}
        if isinstance(project, dict):
            clean = {field: project[field] for field in PROJECT_FIELDS if field in project}
            for field in ('rhythmGuitar', 'chords', 'lyrics'):
                if isinstance(clean.get(field), dict):
                    clean[field] = {k: v for k, v in clean[field].items() if k in ('pins', 'sections', 'offset', 'showOutput')}
            if isinstance(project.get('outputChannels'), list):
                clean['outputChannels'] = [
                    {k: channel[k] for k in ('id', 'name') if k in channel}
                    for channel in project['outputChannels'] if isinstance(channel, dict)
                ]
            if isinstance(project.get('score'), dict):
                clean['score'] = {'base_key': project['score'].get('base_key')}
            result[key] = clean
    if isinstance(song.get('score'), dict):
        result['score'] = {'base_key': song['score'].get('base_key')}
    return handler.send(200, result)


def open_player(handler):
    global owner, seen
    page = (BASE / 'static/band_leader_new.html').read_text(encoding='utf-8-sig')
    with lock:
        if owner and time.monotonic() - seen < 15:
            token = None
        else:
            reset_player()
            token = owner = secrets.token_hex(16)
            seen = time.monotonic()
    if not token:
        return html(handler, b'<!doctype html><title>Band Leader console</title>')
    owner_script = "const nativeOwner=Array.from(crypto.getRandomValues(new Uint8Array(16)),n=>n.toString(16).padStart(2,'0')).join('');"
    page = page.replace(owner_script, 'const nativeOwner=' + json.dumps(token) + ';', 1)
    page = page.replace('</body>', '<script src="/static/player79.js?v=83-starttrace2"></script></body>', 1)
    page = page.replace('<head>', '<head><script>window.pcTimingPort='+str(v95_pc_timing.port)+'</script>',1)
    return html(handler, page.encode())


def reset_player():
    global owner, snapshot, waveform, catalog, seen
    owner, snapshot, waveform, catalog, seen = None, {}, None, {}, 0
    queue.clear()
    for identity in pending:
        pending[identity] = 'Player closed'
    lock.notify_all()


def command(data):
    if not player_online() or not snapshot or len(pending) >= 32:
        return 409, {'error': 'Player unavailable or busy'}
    identity = secrets.token_hex(12)
    item = {k: data.get(k) for k in ('key', 'value', 'guard', 'song')}
    item['id'] = identity
    queue.append(item)
    pending[identity] = None
    lock.notify_all()
    timeout = 30 if item['key'] in ('manualLoad', 'showStart') else 5
    lock.wait_for(lambda: pending[identity] is not None, timeout)
    message = pending.pop(identity)
    if item in queue:
        queue.remove(item)
    return (200, {'ok': True}) if message == 'ok' else (409, {'error': message or 'Command unconfirmed'})


def player_update(action, data):
    global snapshot, waveform, catalog, seen
    if action == 'command':
        return command(data)
    token = data.get('owner')
    if not active(token):
        return 403, {'error': 'Inactive player'}
    if action == 'close':
        reset_player()
    elif action == 'sync':
        state = data.get('state')
        if not isinstance(state, dict):
            raise ValueError('Invalid player state')
        v95_pc_timing.align(state.get('flow',{}),data.get('sampledAt'))
        state.get('flow', {})['serverAt'] = round(time.time()*1000)
        snapshot, seen = state, time.monotonic()
        if 'wave' in data:
            waveform = data['wave']
        if isinstance(data.get('catalog'), dict):
            catalog = data['catalog']
        if data.get('receive_command') is True:
            return 200, {'command': queue.pop(0) if queue else None}
    elif action == 'next':
        lock.wait_for(lambda: queue or not active(token), timeout=4)
        if not active(token):
            return 403, {'error': 'Inactive player'}
        return 200, {'command': queue.pop(0) if queue else None}
    elif action == 'ack':
        identity = data.get('id')
        if isinstance(identity, str) and identity in pending:
            result = data.get('result')
            pending[identity] = result[:240] if isinstance(result, str) and result else 'Failed'
            lock.notify_all()
    else:
        return 404, {}
    return 200, {}


show_sync = None

def accept_update(action, data):
    with lock:
        code, result = player_update(action, data)
    # Enter the show-controller lock only after releasing the player lock.
    if action == "sync" and code == 200 and show_sync and isinstance(data.get("show"), dict):
        result["show"] = show_sync(data["owner"], data["show"])
    return code, result

def handle(handler, storage=None):
    request = urlsplit(handler.path)
    path = request.path
    if not path.startswith('/player79/'):
        return False
    if handler.guest_host() or getattr(handler, 'pad_role', None) or not handler.mc_authorized():
        handler.send(403, {'error': 'Operator login required'})
        return True
    action = path.removeprefix('/player79/')
    params = parse_qs(request.query)
    if handler.command == 'GET':
        if action in ('state', 'wave', 'catalog'):
            with lock:
                data = {}
                if player_online():
                    age = time.monotonic() - seen
                    if action == 'state':
                        data = {**snapshot, 'age': age}
                    elif action == 'wave':
                        data = waveform or {}
                    else:
                        data = catalog
            handler.send(200, data)
        elif action == 'score':
            score(handler, params, storage)
        elif action == 'alert':
            stage_alert(handler, params)
        else:
            handler.send(404, {})
        return True

    origin = urlsplit(handler.headers.get('Origin', ''))
    if handler.command != 'POST' or origin.netloc.lower() != handler.headers.get('Host', '').lower() or origin.scheme not in ('http', 'https'):
        handler.send(403, {'error': 'Use the operator page'})
        return True
    if action not in ('command', 'alert') and not handler.local_admin():
        handler.send(403, {'error': 'Show PC only'})
        return True
    try:
        if action == 'open':
            open_player(handler)
        elif action == 'alert':
            stage_alert(handler, params)
        else:
            data = payload(handler, 2_000_000 if action == 'sync' else 4096)
            code, result = accept_update(action, data)
            handler.send(code, result)
    except (ValueError, UnicodeError):
        handler.send(400, {'error': 'Invalid operator request'})
    return True
