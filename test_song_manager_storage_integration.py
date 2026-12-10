import io, tempfile, zipfile, json
from pathlib import Path
from song_storage import SongStorage
html=Path(__file__).parent.joinpath('static/song_multitrack.html').read_text()
server=Path(__file__).parent.joinpath('server.py').read_text()
assert 'restoreProject();' not in html
for marker in ('storedSong','loadStored','importStoredBtn','exportAllStored','fetchSongFile','songTitle','project:snapshot'):
 assert marker in html,marker
assert "path=='/api/song-packages/file'" in server
with tempfile.TemporaryDirectory() as d:
 s=SongStorage(d)
 project={'tempo':{'bpm':130,'pins':[{'bar':2,'ms':800}]},'lyrics':{'sections':[{'text':'Alive'}]},'tracks':[{'fileName':'stem.mp3'}],'video':{'hasFile':True,'fileName':'video.mp4'}}
 obj=s.save({'title':'Alive','artist':'Test','project':project})
 obj=s.add_file(obj['id'],'stem.mp3',b'fake audio bytes','audio')
 obj=s.add_file(obj['id'],'video.mp4',b'fake video bytes','video')
 assert s.get(obj['id'])['project']==project
 with s.export(obj['id']) as f:
  with zipfile.ZipFile(f) as z:
   assert z.read('songs/'+obj['id']+'/audio/stem.mp3')==b'fake audio bytes'
   assert z.read('songs/'+obj['id']+'/video/video.mp4')==b'fake video bytes'
  f.seek(0)
  with tempfile.TemporaryDirectory() as d2:
   restored=SongStorage(d2);restored.import_zip(f)
   assert restored.get(obj['id'])['project']==project
   assert (restored.songs/obj['id']/'audio/stem.mp3').read_bytes()==b'fake audio bytes'
print('PASS: integration markers, server route, metadata/media persistence, complete ZIP restore')
