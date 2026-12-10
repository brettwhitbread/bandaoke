"""Use a single channel bank while keeping stem assignments song-specific."""
import hashlib
import json


def canonical_name(name):
    return name.strip().casefold()


def channel_id(name):
    return 'global-' + hashlib.sha256(canonical_name(name).encode()).hexdigest()[:24]


def read(db):
    row = db.execute("SELECT value FROM settings WHERE key='global_output_channels'").fetchone()
    return json.loads(row[0]) if row else {'channels': [], 'aliases': {}}


def write(db, payload):
    current = read(db)
    incoming = payload.get('channels')
    if not isinstance(incoming, list) or len(incoming) > 32:
        raise ValueError('Use up to 32 output channels')
    names, ports, ids = set(), set(), set()
    channels = []
    aliases = dict(current['aliases'])
    for item in current['channels']:
        aliases[canonical_name(item['name'])] = item['id']
    for item in incoming:
        name, key, usb = item.get('name'), item.get('id'), item.get('usb')
        if not isinstance(name, str) or not 1 <= len(name.strip()) <= 120:
            raise ValueError('Invalid channel name')
        if not isinstance(key, str) or not 1 <= len(key) <= 90 or key in ids:
            raise ValueError('Invalid channel ID')
        if type(usb) is not int or not 0 <= usb <= 32 or (usb and usb in ports):
            raise ValueError('Choose a unique SQ USB destination')
        if canonical_name(name) in names:
            raise ValueError('Choose a unique channel name')
        ids.add(key)
        ports.add(usb)
        names.add(canonical_name(name))
        channels.append({'id': key, 'name': name.strip(), 'usb': usb})
        aliases[canonical_name(name)] = key
    for item in payload.get('previous', []):
        if isinstance(item.get('name'), str) and item.get('id') in ids:
            aliases[canonical_name(item['name'])] = item['id']
    retired = set(current.get('retired', ()))
    deleted = payload.get('delete_channel')
    if deleted:
        retired.add(deleted)
        for item in payload.get('previous', []):
            if item.get('id') == deleted:
                aliases[canonical_name(item['name'])] = deleted
    if retired.intersection(ids):
        raise ValueError('A deleted channel cannot be restored by an older channel list')
    state = {'channels': channels, 'aliases': aliases, 'retired': sorted(retired)}
    db.execute("INSERT OR REPLACE INTO settings VALUES('global_output_channels',?)", (json.dumps(state),))
    return state


def apply(song, bank):
    raw = song.get('project') or song.get('preparation') or {}
    if isinstance(raw, str):
        raw = json.loads(raw)
    channels = [dict(channel) for channel in bank['channels']]
    aliases = dict(bank['aliases'])
    retired = set(bank.get('retired', ()))
    local = {}
    ports = {channel['usb'] for channel in channels}
    ids = {channel['id'] for channel in channels}

    def register(name, usb=0):
        name = str(name or 'Main').strip() or 'Main'
        identity = aliases.get(canonical_name(name), channel_id(name))
        if identity in retired:
            return None
        if identity not in ids:
            usb = usb if type(usb) is int and 1 <= usb <= 32 and usb not in ports else 0
            channels.append({'id': identity, 'name': name, 'usb': usb})
            ids.add(identity)
            ports.add(usb)
        return identity

    for channel in raw.get('outputChannels', []):
        key = channel['id']
        local[key] = (None if key in retired else key if key in ids else
                      register(channel['name'], channel.get('usb')))
    assignments = song.get('channel_assignments') or []
    sources = raw.get('tracks') or [
        {'name': entry['path'][6:], 'fileName': entry['path'][6:]}
        for entry in song.get('files', []) if entry['path'].startswith('audio/')
    ]
    tracks = []
    for source in sources:
        track = dict(source)
        if 'outputIds' in track:
            keys = [local.get(key, key) for key in track['outputIds']]
        else:
            path = 'audio/' + str(track.get('fileName') or '')
            split = 'split:' + str(track.get('channel')) + ':' + path
            matches = [a for a in assignments if a.get('source') == split] if track.get('split') else []
            if not matches:
                matches = [a for a in assignments if a.get('source') == path]
            keys = []
            for item in matches:
                destination = str(item.get('destination') or '').removeprefix('SQ USB ')
                keys.append(register(item.get('name'), int(destination) if destination.isdecimal() else 0))
            if not keys:
                keys = [register(track.get('route') or 'Main')]
        track['outputIds'] = list(dict.fromkeys(key for key in keys if key in ids))
        tracks.append(track)
    if not channels and not retired:
        return song
    return {**song, 'project': {**raw, 'outputChannels': channels, 'tracks': tracks}}


def merge_existing(db, payload, storage):
    current = read(db)
    if current['channels'] or current.get('retired'):
        return payload
    bank = {'channels': list(payload.get('channels') or []), 'aliases': {}}
    if not bank['channels']:
        return payload
    for channel in bank['channels'] + payload.get('previous', []):
        if isinstance(channel.get('name'), str):
            bank['aliases'][canonical_name(channel['name'])] = channel.get('id')
    for item in storage.list():
        song = apply(storage.get(item['id']), bank)
        bank['channels'] = song.get('project', {}).get('outputChannels', bank['channels'])
    return {**payload, 'channels': bank['channels']}


def library_bank(db, storage):
    """Discover existing shared channels before the first global edit."""
    bank = read(db)
    if bank['channels'] or bank.get('retired'):
        return bank
    for item in storage.list():
        song = apply(storage.get(item['id']), bank)
        bank['channels'] = song.get('project', {}).get('outputChannels', bank['channels'])
    return bank

# Bandaoke workspace update V26


def delete_channel(db, payload, storage):
    bank = library_bank(db, storage)
    identity = payload['delete_channel']
    if not isinstance(identity, str) or not any(c['id'] == identity for c in bank['channels']):
        raise ValueError('That output channel no longer exists. Reload Song Manager.')
    return write(db, {
        'channels': [c for c in bank['channels'] if c['id'] != identity],
        'previous': bank['channels'],
        'delete_channel': identity,
    })
