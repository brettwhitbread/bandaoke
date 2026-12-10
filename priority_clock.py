"""Keep request-time bounds for each show, including requests subsequently removed."""
from collections import Counter
from datetime import datetime


def initialize_identity(c):
    for table in ('entries', 'performance_log'):
        columns = {row[1] for row in c.execute(f'PRAGMA table_info({table})')}
        if 'priority_singer' not in columns:
            c.execute(f'ALTER TABLE {table} ADD COLUMN priority_singer TEXT')
    c.execute("""CREATE INDEX IF NOT EXISTS priority_history_session
                 ON guest_request_history(show_id,guest_token,id)""")
    # The shared kiosk has a short, reserved token. Personal sessions have
    # at least 16 characters. The earliest submission anchors each session.
    first_name = """SELECT h.singer FROM guest_request_history h
                    WHERE h.show_id=entries.show_id AND h.guest_token=entries.guest_token
                    ORDER BY h.id LIMIT 1"""
    personal = "length(guest_token)>=16 AND priority_singer IS NULL"
    entry_update = f"UPDATE entries SET priority_singer=({first_name}) WHERE {personal}"
    ledger_update = """UPDATE performance_log SET priority_singer=(
        SELECT e.priority_singer FROM entries e WHERE e.id=performance_log.entry_id
        AND e.show_id=performance_log.show_id AND e.priority_singer IS NOT NULL)
        WHERE priority_singer IS NULL"""
    for table, update in [('entries', entry_update), ('performance_log', ledger_update)]:
        c.execute(update)
        c.execute(f"""CREATE TRIGGER IF NOT EXISTS priority_identity_{table}
                      AFTER INSERT ON {table} BEGIN {update} AND id=NEW.id; END""")


def initialize(c):
    initialize_identity(c)
    c.execute('CREATE TABLE IF NOT EXISTS priority_clock(show_id INTEGER PRIMARY KEY, earliest TEXT NOT NULL, latest TEXT NOT NULL)')
    sources = [('requests','created'), ('entries',"""CASE WHEN booking_created IS NOT NULL THEN booking_created
              WHEN guest_history_id IS NULL AND coalesce(guest_token,'')='' THEN created END""")]
    merge = """ ON CONFLICT(show_id) DO UPDATE SET earliest=min(earliest,excluded.earliest),
              latest=max(latest,excluded.latest)"""
    for table, expr in sources:
        c.execute(f"""INSERT INTO priority_clock SELECT show_id,min(t),max(t) FROM
                  (SELECT show_id,{expr} t FROM {table}) WHERE show_id IS NOT NULL AND t IS NOT NULL
                  GROUP BY show_id {merge}""")
        expr = 'NEW.created' if table=='requests' else """CASE WHEN NEW.booking_created IS NOT NULL THEN NEW.booking_created
                 WHEN NEW.guest_history_id IS NULL AND coalesce(NEW.guest_token,'')='' THEN NEW.created END"""
        c.execute(f'''CREATE TRIGGER IF NOT EXISTS priority_clock_{table} AFTER INSERT ON {table}
                 WHEN NEW.show_id IS NOT NULL AND ({expr}) IS NOT NULL BEGIN
                 INSERT INTO priority_clock VALUES(NEW.show_id,({expr}),({expr})) {merge}; END''')


def bounds(c,sid):
    row=c.execute('SELECT earliest,latest FROM priority_clock WHERE show_id=?',(sid,)).fetchone()
    return list(row) if row else []


def late_batch_ids(c,sid):
    limits=bounds(c,sid)
    if len(limits)!=2 or limits[0]==limits[1]:
        return []
    first,last=map(datetime.fromisoformat,limits)
    cutoff=first+(last-first)*3/4
    def key(name):
        return ' '.join(name.split()).lower()
    waiting={}
    completed=Counter()
    late=Counter()
    for row in c.execute("""SELECT id,coalesce(priority_singer,singer),status,
            coalesce(booking_created,CASE WHEN guest_history_id IS NULL
            AND coalesce(guest_token,'')='' THEN created END) FROM entries WHERE show_id=?""",(sid,)):
        entry,singer,status,submitted=row
        singer=key(singer)
        if status=='completed':
            completed[singer]+=1
        is_late=bool(submitted and datetime.fromisoformat(submitted)>=cutoff)
        if is_late:
            late[singer]+=1
        if status=='waiting':
            waiting[entry]=(singer,is_late)
    for singer,submitted in c.execute("""SELECT coalesce((SELECT h.singer FROM guest_request_history h
            WHERE h.show_id=r.show_id AND length(r.guest_token)>=16 AND h.guest_token=r.guest_token
            ORDER BY h.id LIMIT 1),r.singer),r.created FROM requests r WHERE r.show_id=?""",(sid,)):
        if submitted and datetime.fromisoformat(submitted)>=cutoff:
            late[key(singer)]+=1
    maximum=int(c.execute("SELECT value FROM settings WHERE key='max_requests'").fetchone()[0])
    singers={name for name,_ in waiting.values()}
    experienced=sum(completed[name]>=2 for name in singers)
    return [entry for entry,(name,is_late) in waiting.items() if is_late and late[name]>=maximum
            and 2*(experienced-int(completed[name]>=2))<=len(singers)-1]


def validate(c,sid,ids):
    rows=list(c.execute("SELECT * FROM entries WHERE status='waiting' AND show_id=? ORDER BY position,id",(sid,)))
    if len(ids)!=len(rows) or set(ids)!={r['id'] for r in rows}:
        raise ValueError('Queue changed. Shuffle again.')
    ranks={n:i for i,n in enumerate(ids)}
    restricted=set(late_batch_ids(c,sid))
    front=(len(rows)+1)//2
    limits=bounds(c,sid)
    span=datetime.fromisoformat(limits[1])-datetime.fromisoformat(limits[0]) if limits else None
    seen=set()
    past=Counter(' '.join(r[0].split()).lower() for r in c.execute('SELECT coalesce(priority_singer,singer) FROM performance_log WHERE show_id=?',(sid,)))
    times=[]
    repeats=[]
    from song_spacing import recent_titles,title_key
    titles=recent_titles(c,sid)
    for i,r in enumerate(rows):
        n=' '.join((r['priority_singer'] or r['singer']).split()).lower()
        title=title_key(r['song'])
        protected=i==0 or (i<4 and n not in seen and title not in titles[-10:])
        titles.append(title)
        if (r['shuffle_locked'] or protected) and ranks[r['id']]!=i:
            raise ValueError('Shuffle would move a protected song.')
        seen.add(n)
        repeats.append(past[n]>0)
        past[n]+=1
        t=r['booking_created'] or (r['created'] if not r['guest_history_id'] and not r['guest_token'] else None)
        times.append(datetime.fromisoformat(t) if t else None)
    if span and times and all(t is not None for t in times):
        latest=datetime.fromisoformat(limits[1])
        recent=[(latest-t)*4<=span for t in times]
        boundary=next((i for i,eligible in enumerate(recent) if eligible),len(times))
        if len(times)-boundary>=2 and all(recent[boundary:]):
            front=boundary
    for index,row in enumerate(rows):
        if row['id'] in restricted and ranks[row['id']]<min(index,front):
            raise ValueError('Late bulk requests cannot advance into the front half yet.')
    for j,later in enumerate(rows):
        for i in range(j):
            if ranks[later['id']]>=ranks[rows[i]['id']]:continue
            if span is None or times[i] is None or times[j] is None:
                raise ValueError('Cannot cross a song without its original request time.')
            divisor=2 if repeats[i] else 4
            if abs(times[j]-times[i])*divisor>span:
                raise ValueError('Shuffle exceeds the session request-time limit.')







