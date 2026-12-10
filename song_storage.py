"""Local, portable Bandaoke song packages. Standard library only."""
import zlib
import io,json,os,re,shutil,sqlite3,tempfile,threading,uuid,zipfile,hashlib
from pathlib import Path
from datetime import datetime,timezone

class SongStorage:
 def __init__(self,root):
  self.root=Path(root);self.root.mkdir(parents=True,exist_ok=True)
  self.songs=self.root/'songs';self.songs.mkdir(exist_ok=True)
  self.backups=self.root/'backups';self.backups.mkdir(exist_ok=True)
  self.db=self.root/'songs.sqlite';self.lock=threading.RLock()
  with self.connect() as c:c.execute('CREATE TABLE IF NOT EXISTS songs (id TEXT PRIMARY KEY, library_id INTEGER, title TEXT NOT NULL, artist TEXT NOT NULL DEFAULT \'\', revision INTEGER NOT NULL, updated TEXT NOT NULL)')
  with self.connect() as c:
   c.execute('BEGIN IMMEDIATE')
   columns={row[1] for row in c.execute('PRAGMA table_info(songs)')}
   for name in ('current_document','previous_document'):
    if name not in columns:c.execute(f'ALTER TABLE songs ADD COLUMN {name} BLOB')
   for sid,revision in c.execute('SELECT id,revision FROM songs WHERE current_document IS NULL').fetchall():
    document=json.loads((self.songs/self._id(sid)/'song.json').read_text('utf-8-sig'))
    if document['id']!=sid or document['revision']!=revision:
     raise ValueError(f'Legacy song/index revision mismatch for {sid}')
    c.execute('UPDATE songs SET current_document=? WHERE id=?',(self._pack(document),sid))
 @staticmethod
 def _pack(song):
  return zlib.compress(json.dumps(song,ensure_ascii=False,separators=(',',':')).encode(),3)
 def previous(self,sid):
  with self.connect() as c:
   row=c.execute('SELECT previous_document FROM songs WHERE id=?',(self._id(sid),)).fetchone()
   return json.loads(zlib.decompress(row[0])) if row and row[0] else None
 def _commit(self,song,expected):
  packed=self._pack(song)
  fields=(song.get('library_id'),song['title'],song.get('artist',''),song['revision'],song['updated'],packed,song['id'])
  with self.connect() as c:
   if expected is None:
    try:c.execute('INSERT INTO songs(library_id,title,artist,revision,updated,current_document,id) VALUES(?,?,?,?,?,?,?)',fields)
    except sqlite3.IntegrityError as exc:raise ValueError('Song already exists. Reload before saving.') from exc
   else:
    updated=c.execute("""UPDATE songs SET previous_document=CASE WHEN length(current_document)<=262144
                         THEN current_document ELSE previous_document END,library_id=?,title=?,artist=?,revision=?,updated=?,
                         current_document=? WHERE id=? AND revision=?""",fields+(expected,))
    if updated.rowcount!=1:raise ValueError('Song changed since last load. Reload before saving.')
 def _archive_document(self,folder,song):
  temp=folder/'song.json.tmp'
  temp.write_text(json.dumps(song,ensure_ascii=False),encoding='utf-8')
  os.replace(temp,folder/'song.json')
  prev=self.previous(song['id'])
  if prev:
   history=folder/'history';history.mkdir(exist_ok=True)
   (history/f"{prev['revision']:06d}.json").write_text(json.dumps(prev,ensure_ascii=False),encoding='utf-8')
 def connect(self):return sqlite3.connect(self.db,timeout=20)
 def _id(self,s):
  if not isinstance(s,str) or not re.fullmatch('[a-zA-Z0-9_-]{1,100}',s):raise ValueError('Invalid song ID')
  return s
 def list(self):
  with self.lock,self.connect() as c:
   return [dict(zip(('id','library_id','title','artist','revision','updated'),r)) for r in c.execute('SELECT id,library_id,title,artist,revision,updated FROM songs ORDER BY title COLLATE NOCASE')]
 def get(self,sid):
  sid=self._id(sid)
  with self.lock,self.connect() as c:
   row=c.execute('SELECT current_document FROM songs WHERE id=?',(sid,)).fetchone()
   if not row:raise ValueError('Song not found')
   return json.loads(zlib.decompress(row[0]))
 def save(self,obj):
  if not isinstance(obj,dict):raise ValueError('Song must be a JSON object')
  sid=self._id(obj.get('id') or uuid.uuid4().hex)
  title=str(obj.get('title','')).strip()
  if not title or len(title)>300:raise ValueError('Song title required (max 300 characters)')
  artist=str(obj.get('artist','')).strip()[:300]
  library_id=obj.get('library_id')
  if library_id is not None:library_id=int(library_id)
  with self.lock:
   folder=self.songs/sid;folder.mkdir(exist_ok=True)
   with self.connect() as c:exists=c.execute('SELECT 1 FROM songs WHERE id=?',(sid,)).fetchone()
   prior=self.get(sid) if exists else None
   if not exists and (obj.get('expected_revision') is not None or (folder/'song.json').exists()):raise ValueError('Song missing from index. Reload before saving.')
   if prior is not None and obj.get('expected_revision')!=prior.get('revision'):raise ValueError('Song changed since last load. Reload before saving.')
   revision=1 if prior is None else prior['revision']+1
   now=datetime.now(timezone.utc).isoformat()
   # Song Manager submits only its editor snapshot. Carry forward other preparation and assignments.
   payload=dict(prior or {})
   payload.update({k:v for k,v in obj.items() if k not in ('expected_revision','files','revision','updated')})
   payload.update(id=sid,title=title,artist=artist,library_id=library_id,revision=revision,updated=now,format='bandaoke-song-v1')
   # Preserve previously uploaded files, never accept client-supplied paths.
   payload['files']=prior.get('files',[]) if prior else []
   if prior and dict(payload,updated=prior['updated'],revision=prior['revision'])==prior:return prior
   self._commit(payload,prior['revision'] if prior else None)
   return payload
 def delete(self,sid,expected_revision=None):
  sid=self._id(sid)
  with self.lock:
   song=self.get(sid)
   if expected_revision is not None and int(expected_revision)!=song['revision']:
    raise ValueError('Song changed since selection; reload before deleting')
   folder=self.songs/sid
   deleted=self.root/'deleted-songs';deleted.mkdir(exist_ok=True)
   target=deleted/(sid+'-'+uuid.uuid4().hex[:12])
   # Move the entire song directory, including media and version history, for recovery.
   self._archive_document(folder,song)
   os.replace(folder,target)
   with self.connect() as c:c.execute('DELETE FROM songs WHERE id=?',(sid,))
   return {'deleted':sid,'archive':str(target.relative_to(self.root))}
 def add_file(self,sid,filename,raw,category):
  if category not in ('audio','video','music','other'):raise ValueError('Invalid file category')
  if len(raw)>1024*1024*1024:raise ValueError('File too large')
  name=Path(str(filename).replace('\\','/')).name
  if name in ('','.','..') or len(name)>240:raise ValueError('Invalid filename')
  with self.lock:
   song=self.get(sid);folder=self.songs/sid/category;folder.mkdir(exist_ok=True)
   dest=folder/name
   if dest.exists():raise ValueError('Filename already exists; rename it first')
   with tempfile.NamedTemporaryFile(dir=folder,delete=False) as f:
    tmp=Path(f.name);f.write(raw);f.flush();os.fsync(f.fileno())
   os.replace(tmp,dest)
   song['files'].append({'path':f'{category}/{name}','size':len(raw),'sha256':hashlib.sha256(raw).hexdigest()})
   try:self._write_song(song,song['revision'])
   except Exception:
    dest.unlink()
    raise
   return song
 def remove_file(self,sid,relative_path,expected_revision):
  sid=self._id(sid)
  if not isinstance(relative_path,str):raise ValueError('Invalid media path')
  parts=Path(relative_path.replace('\\','/')).parts
  if len(parts)!=2 or parts[0]!='audio' or parts[1] in ('','.','..') or '/' in parts[1] or '\\' in parts[1]:
   raise ValueError('Only a saved audio stem can be deleted here')
  name=parts[1]
  with self.lock:
   song=self.get(sid)
   if type(expected_revision) is not int or song['revision']!=expected_revision:
    raise ValueError('Song changed since selection. Reload it before deleting the stem.')
   record=next((f for f in song.get('files',[]) if f.get('path')==relative_path),None)
   if not record:raise ValueError('Stem file is no longer in this song. Reload and try again.')
   folder=(self.songs/sid).resolve()
   media=(folder/'audio'/name).resolve()
   if not media.is_relative_to(folder) or not media.is_file():raise ValueError('Stem file is missing or outside the song folder')
   staged=media.with_name(media.name+'.delete-'+uuid.uuid4().hex)
   song['files']=[f for f in song.get('files',[]) if f.get('path')!=relative_path]
   project=song.get('project')
   if isinstance(project,dict):
    project['tracks']=[t for t in project.get('tracks',[]) if t.get('fileName')!=name]
    channels=project.get('outputChannels')
    if isinstance(channels,list):
     used={key for track in project['tracks'] for key in track.get('outputIds',[])}
     project['outputChannels']=[c for c in channels if c.get('id') in used]
   assignments=song.get('channel_assignments')
   if isinstance(assignments,list):
    song['channel_assignments']=[a for a in assignments if a.get('source') not in (relative_path,'split:L:'+relative_path,'split:R:'+relative_path)]
   os.replace(media,staged)
   try:
    self._write_song(song,expected_revision)
   except Exception:
    os.replace(staged,media)
    raise
   staged.unlink(missing_ok=True)
   try:(folder/'audio').rmdir()
   except OSError:pass
   return {'ok':True,'deleted':relative_path,'song':song}
 def _write_song(self,song,expected):
  song['revision']=expected+1;song['updated']=datetime.now(timezone.utc).isoformat()
  self._commit(song,expected)
 def _add_song_to_zip(self,z,sid):
  song=self.get(sid);base=self.songs/sid
  z.writestr(f'songs/{sid}/song.json',json.dumps(song,ensure_ascii=False))
  for f in song['files']:
   rel=Path(f['path']);p=(base/rel).resolve()
   if not p.is_relative_to(base.resolve()) or not p.is_file():raise ValueError(f'Missing media: {rel}')
   if hashlib.sha256(p.read_bytes()).hexdigest()!=f['sha256']:raise ValueError(f'Corrupt media: {rel}')
   z.write(p,f'songs/{sid}/{rel.as_posix()}')
 def export(self,sid=None):
  with self.lock:
   ids=[self._id(sid)] if sid else [s['id'] for s in self.list()]
   f=tempfile.SpooledTemporaryFile(max_size=8*1024*1024)
   with zipfile.ZipFile(f,'w',zipfile.ZIP_DEFLATED,compresslevel=4,allowZip64=True) as z:
    z.writestr('manifest.json',json.dumps({'format':'bandaoke-library-v1','songs':ids}))
    for x in ids:self._add_song_to_zip(z,x)
   f.seek(0);return f
 def import_zip(self,source,replace=False):
  with self.lock,zipfile.ZipFile(source) as z:
   names=z.namelist()
   if len(names)>10000 or len(names)!=len(set(names)):raise ValueError('Invalid package entries')
   if 'manifest.json' not in names:raise ValueError('Missing manifest')
   manifest=json.loads(z.read('manifest.json'))
   if manifest.get('format')!='bandaoke-library-v1':raise ValueError('Unsupported package format')
   ids=[self._id(x) for x in manifest['songs']]
   if len(ids)!=len(set(ids)):raise ValueError('Duplicate song IDs in manifest')
   if len(ids)>20000:raise ValueError('Too many songs')
   allowed={'manifest.json'}
   plans=[]
   for sid in ids:
    prefix=f'songs/{sid}/';meta=prefix+'song.json';allowed.add(meta)
    song=json.loads(z.read(meta));self._id(song['id'])
    if song['id']!=sid or song.get('format')!='bandaoke-song-v1':raise ValueError('Invalid song metadata')
    if not isinstance(song.get('title'),str) or not song['title'].strip():raise ValueError('Missing title')
    for item in song.get('files',[]):
     path=item['path'];parts=Path(path).parts
     if len(parts)!=2 or parts[0] not in ('audio','video','music','other') or parts[1] in ('','.','..') or '/' in parts[1] or '\\' in parts[1]:raise ValueError('Invalid media path')
     allowed.add(prefix+path)
     if z.getinfo(prefix+path).file_size!=item['size']:raise ValueError('Media size mismatch')
    plans.append((sid,song))
   if set(names)!=allowed:raise ValueError('Unexpected or missing package files')
   if sum(x.file_size for x in z.infolist())>50*1024**3:raise ValueError('Package too large')
   conflicts=[sid for sid,_ in plans if (self.songs/sid).exists()]
   if conflicts and not replace:raise ValueError('Existing song IDs: '+', '.join(conflicts[:8])+'. Choose replace explicitly.')
   staging=Path(tempfile.mkdtemp(prefix='bandaoke-import-',dir=self.root))
   try:
    for sid,song in plans:
     folder=staging/sid;folder.mkdir()
     for entry in ['song.json']+[f['path'] for f in song.get('files',[])]:
      dest=folder/entry;dest.parent.mkdir(parents=True,exist_ok=True)
      with z.open(f'songs/{sid}/{entry}') as src,dest.open('wb') as dst:shutil.copyfileobj(src,dst,1024*1024)
     for item in song.get('files',[]):
      p=folder/item['path']
      with p.open('rb') as stream:
       h=hashlib.sha256()
       for chunk in iter(lambda:stream.read(1024*1024),b''):h.update(chunk)
      if h.hexdigest()!=item['sha256']:raise ValueError('Media checksum mismatch')
    for sid,song in plans:
     target=self.songs/sid
     if target.exists():
      archive=self.backups/(sid+'-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%f'))
      self._archive_document(target,self.get(sid))
      shutil.move(str(target),str(archive))
     try:
      shutil.move(str(staging/sid),str(target))
     except Exception:
      if sid in conflicts:shutil.move(str(archive),str(target))
      raise
     try:
      with self.connect() as c:
       fields=(song.get('library_id'),song['title'],song.get('artist',''),song.get('revision',1),song.get('updated',''),self._pack(song),sid)
       if sid in conflicts:
        c.execute('UPDATE songs SET library_id=?,title=?,artist=?,revision=?,updated=?,current_document=?,previous_document=NULL WHERE id=?',fields)
       else:
        c.execute('INSERT INTO songs(library_id,title,artist,revision,updated,current_document,id) VALUES(?,?,?,?,?,?,?)',fields)
     except Exception:
      shutil.move(str(target),str(staging/sid))
      if sid in conflicts:shutil.move(str(archive),str(target))
      raise
    return {'imported':ids,'replaced':conflicts}
   finally:shutil.rmtree(staging,ignore_errors=True)

# Bandaoke V56 confirmed stem deletion and MC startup
