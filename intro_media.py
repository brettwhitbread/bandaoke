"""Shared show intro media stored alongside the show database."""
import mimetypes
import re
import uuid
from pathlib import Path

TYPES = {
    'loop': {'.mp3', '.wav', '.ogg', '.opus', '.flac', '.m4a', '.aac', '.mp4', '.webm'},
    'video': {'.mp4', '.webm', '.m4v', '.mov', '.ogv'},
}


def initialize(db):
    db.execute("""CREATE TABLE IF NOT EXISTS intro_media(
        id TEXT PRIMARY KEY, kind TEXT NOT NULL, name TEXT NOT NULL, filename TEXT NOT NULL,
        position INTEGER NOT NULL UNIQUE)""")
    db.execute("CREATE TABLE IF NOT EXISTS intro_defaults95 (id INTEGER PRIMARY KEY CHECK(id=1), channel TEXT NOT NULL)")
    columns = {row[1] for row in db.execute('PRAGMA table_info(intro_media)')}
    for name, declaration in (
        ('selected', 'INTEGER NOT NULL DEFAULT 1'),
        ('channel', "TEXT NOT NULL DEFAULT ''"),
        ('headphone', "TEXT NOT NULL DEFAULT ''"),
        ('trim', 'INTEGER NOT NULL DEFAULT 100'),
        ('pan', "TEXT NOT NULL DEFAULT 'Mono'"),
    ):
        if name not in columns:
            db.execute(f'ALTER TABLE intro_media ADD COLUMN {name} {declaration}')


def default_intro_channel95(db):
    row = db.execute("SELECT channel FROM intro_defaults95 WHERE id=1").fetchone()
    return row[0] if row else ''


def playlist(db):
    default = default_intro_channel95(db)
    return [dict(row, default_channel=default) for row in db.execute(
        'SELECT id,kind,name,filename,selected,channel,headphone,trim,pan FROM intro_media ORDER BY position')]


def save(db, folder, query, source, size):
    if not 0 < size <= 1024 * 1024 * 1024:
        raise ValueError('Choose a media file up to 1 GB')
    kind = query.get('kind', [''])[0]
    filename = query.get('filename', [''])[0].rsplit('/', 1)[-1].rsplit(chr(92), 1)[-1][:240]
    ext = Path(filename).suffix.lower()
    if ext not in TYPES.get(kind, ()):
        raise ValueError('Unsupported intro file format')
    name = query.get('name', [''])[0].strip()[:120] or Path(filename).stem[:120]
    identity = uuid.uuid4().hex
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / (identity + ext)
    temp = target.with_suffix('.upload')
    try:
        with temp.open('xb') as file:
            remaining = size
            while remaining:
                data = source.read(min(remaining, 1024 * 1024))
                if not data:
                    raise ValueError('Upload interrupted')
                file.write(data)
                remaining -= len(data)
        temp.replace(target)
        try:
            with db:
                db.execute("""INSERT INTO intro_media(id,kind,name,filename,position,selected,channel,headphone)
                    VALUES(?,?,?,?,(SELECT COALESCE(MAX(position),0)+1 FROM intro_media),1,'','')""",
                           (identity, kind, name, filename))
        except BaseException:
            target.unlink(missing_ok=True)
            raise
    finally:
        temp.unlink(missing_ok=True)
    return {'id': identity, 'kind': kind, 'name': name, 'filename': filename}


def rename(db, data):
    name = data['name'].strip()
    if not 1 <= len(name) <= 120:
        raise ValueError('Enter a name of up to 120 characters')
    with db:
        result = db.execute('UPDATE intro_media SET name=? WHERE id=?', (name, data['id']))
        if result.rowcount != 1:
            raise ValueError('Intro file not found')
    return {'ok': True}


def configure(db, data):
    identity = data.get('id')
    if identity == '__default__':
        channel = data.get('channel')
        if not isinstance(channel, str) or len(channel) > 120:
            raise ValueError('Invalid default output channel')
        with db:
            db.execute('INSERT OR REPLACE INTO intro_defaults95 VALUES (1,?)', (channel,))
            if data.get('apply_loops') is True:
                db.execute("UPDATE intro_media SET channel=? WHERE kind='loop'", (channel,))
        return {'ok': True, 'default_channel': channel}
    name = data.get('name')
    selected = data.get('selected')
    channel = data.get('channel', '')
    headphone = data.get('headphone', '')
    trim = data.get('trim')
    pan = data.get('pan')
    if trim is not None and (type(trim) is not int or not 0 <= trim <= 100):
        raise ValueError('Intro level must be 0 to 100')
    if pan is not None and pan not in ('L', 'R', 'Mono'):
        raise ValueError('Invalid intro headphone channel')
    if not isinstance(identity, str) or not identity or len(identity) > 64:
        raise ValueError('Invalid intro media ID')
    if not isinstance(name, str) or not 1 <= len(name.strip()) <= 120:
        raise ValueError('Enter a name of up to 120 characters')
    if type(selected) is not bool:
        raise ValueError('Invalid rotation selection')
    if not isinstance(channel, str) or len(channel) > 120:
        raise ValueError('Invalid output channel')
    if not isinstance(headphone, str) or len(headphone) > 512:
        raise ValueError('Invalid headphone output')
    with db:
        result = db.execute(
            'UPDATE intro_media SET name=?,selected=?,channel=?,headphone=?,trim=COALESCE(?,trim),pan=COALESCE(?,pan) WHERE id=?',
            (name.strip(), int(selected), channel, headphone, trim, pan, identity))
        if result.rowcount != 1:
            raise ValueError('Intro file not found')
    row = db.execute(
        'SELECT id,kind,name,filename,selected,channel,headphone,trim,pan FROM intro_media WHERE id=?',
        (identity,)).fetchone()
    return {'ok': True, 'item': dict(row)}


def reorder(db, data):
    ids = data.get('ids')
    if not isinstance(ids, list) or not ids or len(ids) > 256 or any(not isinstance(i, str) for i in ids):
        raise ValueError('Invalid intro media order')
    if len(ids) != len(set(ids)):
        raise ValueError('Duplicate intro media in order')
    with db:
        rows = db.execute('SELECT id,kind,position FROM intro_media ORDER BY position').fetchall()
        by_id = {row['id']: row for row in rows}
        kinds = {by_id[i]['kind'] for i in ids if i in by_id}
        if len(kinds) != 1 or any(i not in by_id for i in ids):
            raise ValueError('Reload intro media and try the reorder again')
        kind = next(iter(kinds))
        current = [row for row in rows if row['kind'] == kind]
        if set(ids) != {row['id'] for row in current}:
            raise ValueError('Reload intro media and try the reorder again')
        slots = sorted(row['position'] for row in current)
        for index, identity in enumerate(ids):
            db.execute('UPDATE intro_media SET position=? WHERE id=?', (-1000000000-index, identity))
        for position, identity in zip(slots, ids):
            db.execute('UPDATE intro_media SET position=? WHERE id=?', (position, identity))
    return {'ok': True}


def send_file(handler, db, folder, identity):
    item = db.execute('SELECT filename FROM intro_media WHERE id=?', (identity,)).fetchone()
    if not item:
        return handler.send(404, {'error': 'Intro file not found'})
    ext = Path(item[0]).suffix.lower()
    path = folder / (identity + ext)
    if not path.is_file():
        return handler.send(404, {'error': 'Intro file is missing'})
    with path.open('rb') as file:
        size = path.stat().st_size
        start, end = 0, size - 1
        value = handler.headers.get('Range')
        if value:
            match = re.fullmatch(r'bytes=(\d{0,19})-(\d{0,19})', value.strip())
            if match and any(match.groups()):
                first, last = match.groups()
                if first:
                    start = int(first)
                    end = min(end, int(last)) if last else end
                else:
                    start = max(0, size - int(last))
            else:
                start = size
        if not 0 <= start <= end < size:
            handler.send_response(416)
            handler.send_header('Content-Range', f'bytes */{size}')
            handler.end_headers()
            return
        handler.send_response(206 if value else 200)
        handler.send_header('Content-Type', mimetypes.guess_type(item[0])[0] or 'application/octet-stream')
        handler.send_header('Accept-Ranges', 'bytes')
        handler.send_header('Content-Length', str(end - start + 1))
        if value:
            handler.send_header('Content-Range', f'bytes {start}-{end}/{size}')
        handler.end_headers()
        file.seek(start)
        remaining = end - start + 1
        try:
            while remaining:
                chunk = file.read(min(remaining, 1024 * 1024))
                if not chunk:
                    break
                try:
                    handler.wfile.write(chunk)
                except OSError:
                    return
                remaining -= len(chunk)
        except (BrokenPipeError, ConnectionResetError):
            return


def remove(db, folder, identity):
    """Remove one uploaded item, restoring its file if the DB commit fails."""
    with db:
        db.execute('BEGIN IMMEDIATE')
        row = db.execute('SELECT filename FROM intro_media WHERE id=?', (identity,)).fetchone()
        if not row:
            return {'ok': True}
        path = folder / (identity + Path(row[0]).suffix.lower())
        staged = path.with_suffix('.deleting')
        moved = False
        try:
            if path.exists():
                path.replace(staged)
                moved = True
            db.execute('DELETE FROM intro_media WHERE id=?', (identity,))
            db.commit()
        except BaseException:
            if moved:
                staged.replace(path)
            raise
        staged.unlink(missing_ok=True)
    return {'ok': True}

# Bandaoke workspace update V34

# Bandaoke native audio intro and stream repair V60

# Bandaoke V62 intro selection, ordering, and device settings
