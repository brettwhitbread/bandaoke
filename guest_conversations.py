"""Two-way messages for individual guest requests in the active show."""
import sqlite3
import uuid

def initialize(c):
    if 'guest_history_id' not in {row[1] for row in c.execute('PRAGMA table_info(entries)')}:
        c.execute('ALTER TABLE entries ADD COLUMN guest_history_id INTEGER')
    c.execute("""CREATE TABLE IF NOT EXISTS guest_messages(
        id INTEGER PRIMARY KEY, history_id INTEGER NOT NULL, role TEXT NOT NULL,
        body TEXT NOT NULL, nonce TEXT, UNIQUE(history_id,nonce))""")
    c.execute('CREATE INDEX IF NOT EXISTS guest_messages_history ON guest_messages(history_id,id)')
    c.execute("""INSERT INTO guest_messages(history_id,role,body,nonce)
        SELECT h.id,'MC',h.mc_message,'legacy' FROM guest_request_history h
        WHERE h.mc_message<>'' AND NOT EXISTS(SELECT 1 FROM guest_messages m WHERE m.history_id=h.id)""")
    # Older approvals copied the phone token into the queue but had no history ID.
    for entry in c.execute("""SELECT * FROM entries WHERE guest_history_id IS NULL
            AND length(guest_token)>=16 AND status IN ('waiting','performing') ORDER BY id""").fetchall():
        params=(entry['show_id'],entry['guest_token'],entry['singer'],entry['song'])
        candidates=c.execute("""SELECT h.id FROM guest_request_history h WHERE h.show_id=?
            AND h.guest_token=? AND h.singer=? AND h.song=? AND h.status='Approved'
            AND NOT EXISTS(SELECT 1 FROM entries e WHERE e.guest_history_id=h.id)""",params).fetchall()
        if len(candidates)==1:
            history=candidates[0][0]
        else:
            history=c.execute("""INSERT INTO guest_request_history(show_id,guest_token,singer,song,status,updated)
                VALUES(?,?,?,?,'Approved',?)""",params+(entry['created'],)).lastrowid
        c.execute('UPDATE entries SET guest_history_id=? WHERE id=?',(history,entry['id']))

def threads(c,show_id,token=None):
    sql="""SELECT m.id,m.history_id,m.role,m.body FROM guest_messages m
           JOIN guest_request_history h ON h.id=m.history_id WHERE h.show_id=?"""
    args=(show_id,)
    if token is not None:
        sql+=' AND h.guest_token=?'
        args+=(token,)
    result={}
    for row in c.execute(sql+' ORDER BY m.id',args):
        result.setdefault(row['history_id'],[]).append(dict(id=row['id'],role=row['role'],body=row['body']))
    return result

def reply(c,show_id,data):
    token=data.get('guest_token')
    text=data.get('body')
    if not isinstance(token,str) or not 16<=len(token)<=100:raise ValueError('Guest session required')
    if not isinstance(text,str) or not 1<=len(text.strip())<=500:raise ValueError('Enter a reply of up to 500 characters')
    try:nonce=str(uuid.UUID(str(data.get('nonce'))))
    except ValueError:raise ValueError('Invalid reply ID') from None
    history=data.get('history_id')
    row=c.execute("""SELECT 1 FROM guest_request_history h WHERE h.id=? AND h.show_id=? AND h.guest_token=?
         AND EXISTS(SELECT 1 FROM guest_messages m WHERE m.history_id=h.id AND m.role='MC')""",(history,show_id,token)).fetchone()
    if not row:raise ValueError('This conversation is unavailable')
    c.execute("INSERT INTO guest_messages(history_id,role,body,nonce) VALUES(?,'You',?,?) ON CONFLICT(history_id,nonce) DO NOTHING",(history,text.strip(),nonce))
