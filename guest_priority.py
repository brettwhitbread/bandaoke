from collections import Counter, defaultdict, deque


def ensure_columns(db):
    columns = {row[1] for row in db.execute('PRAGMA table_info(entries)')}
    if 'shuffle_locked' not in columns:
        db.execute('ALTER TABLE entries ADD COLUMN shuffle_locked INTEGER NOT NULL DEFAULT 0')
    if 'booking_created' not in columns:
        db.execute('ALTER TABLE entries ADD COLUMN booking_created TEXT')


def singer(name):
    return ' '.join(name.split()).casefold()


def change(db, show, data):
    if data.get('show_id') != show:
        raise ValueError('The active show changed. Refresh the MC queue.')
    queue = list(db.execute("""SELECT id,singer,shuffle_locked,COALESCE(booking_created,created) booked
        FROM entries WHERE show_id=? AND status='waiting' ORDER BY position,id""",(show,)))
    if data['action'] == 'priority_lock':
        if type(data.get('locked')) is not bool or data.get('id') not in [r['id'] for r in queue]:
            raise ValueError('That singer is no longer waiting.')
        db.execute('UPDATE entries SET shuffle_locked=? WHERE show_id=? AND id=?',
                   (int(data['locked']), show, data['id']))
        return
    turns = Counter()
    previous = None
    for row in db.execute('SELECT singer FROM performance_log WHERE show_id=? ORDER BY id',(show,)):
        previous = singer(row['singer'])
        turns[previous] += 1
    pending = defaultdict(deque)
    for row in sorted(queue,key=lambda r:(r['booked'],r['id'])):
        if not row['shuffle_locked']:
            pending[singer(row['singer'])].append(row)
    for position, slot in enumerate(queue):
        if slot['shuffle_locked']:
            chosen = slot
        else:
            def priority(name):
                first = pending[name][0]
                return turns[name], name == previous, first['booked'], first['id']
            name = min(pending,key=priority)
            chosen = pending[name].popleft()
            if not pending[name]:
                del pending[name]
        previous = singer(chosen['singer'])
        turns[previous] += 1
        db.execute('UPDATE entries SET position=? WHERE show_id=? AND id=?',
                   (position,show,chosen['id']))
