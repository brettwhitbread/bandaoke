"""Minimum number of intervening songs within a Bandaoke show."""
import re
import unicodedata

def title_key(song):
    title=re.split(r'\s+[-–—]\s+',unicodedata.normalize('NFKC',song).strip()) 
    name=' - '.join(title[:-1]) if len(title)>1 else title[0]
    return ' '.join(name.lower().replace('’',"'").split())

def check(c,sid,songs):
    history=c.execute('SELECT song FROM performance_log WHERE show_id=? ORDER BY id DESC LIMIT 10',(sid,)).fetchall()
    recent=[title_key(r[0]) for r in reversed(history)]
    for song in songs:
        key=title_key(song)
        if key and key in recent:
            intervening=recent[::-1].index(key)
            # BANDAOKE_REPEAT_ADVISORY_V1
            __import__('logging').getLogger('bandaoke.song_spacing').warning(f'{song} needs {10-intervening} more intervening song(s) before it can be performed again.')
        recent=(recent+[key])[-10:]

def recent_titles(c,sid):
    records=c.execute("SELECT song FROM performance_log WHERE show_id=? ORDER BY id DESC LIMIT 10",(sid,)).fetchall()
    return [title_key(r[0]) for r in reversed(records)]

def clash_levels(rows,history):
    recent=[(title,('history',i)) for i,title in enumerate(history)]
    previous=None
    clashes={}
    for entry,title,singer in rows:
        token=('entry',entry)
        for i,(prior,other) in enumerate(recent):
            if prior==title and title:
                clashes[('title',frozenset((other,token)))]=11-(len(recent)-i)
        if previous and previous[1]==singer:
            clashes[('singer',frozenset((previous[0],token)))]=1
        previous=token,singer
        recent=(recent+[(title,token)])[-10:]
    return clashes

def check_queue(c,sid,ids):
    stored=c.execute("""SELECT id,song,coalesce(priority_singer,singer) FROM entries
        WHERE show_id=? AND status='waiting' ORDER BY position,id""",(sid,)).fetchall()
    rows=[(i,title_key(t),' '.join(s.lower().split())) for i,t,s in stored]
    by_id={r[0]:r for r in rows}
    history=recent_titles(c,sid)
    before=clash_levels(rows,history)
    after=clash_levels([by_id[i] for i in ids],history)
    if any(value>before.get(key,0) for key,value in after.items()):
        raise ValueError('Shuffle would introduce or worsen a spacing conflict.')

def flag_waiting(c,sid,waiting):
    rows=[(r['id'],title_key(r['song']),' '.join((r.get('priority_singer') or r['singer']).lower().split())) for r in waiting]
    labels={r['id']:set() for r in waiting}
    for rule,pair in clash_levels(rows,recent_titles(c,sid)):
        for kind,entry in pair:
            if kind=='entry':
                labels[entry].add('Duplicate within 10' if rule=='title' else 'Consecutive singer')
    for row in waiting:
        row['shuffle_flags']=sorted(labels[row['id']])
    return waiting
