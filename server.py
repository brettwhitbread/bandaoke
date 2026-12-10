"""Bandaoke local prototype. Python 3.10+; no third-party packages."""
import re
import zipfile,json,sqlite3,threading,datetime,os,mimetypes,csv,io,shutil,ipaddress,hashlib,hmac,secrets,time,base64,subprocess,socket,urllib.request,urllib.error,tempfile,wave,bisect,uuid
from http.server import ThreadingHTTPServer,BaseHTTPRequestHandler
from urllib.parse import urlsplit,parse_qs
from pathlib import Path
import song_spacing
# Bandaoke software version recovery
import bandaoke_versions as bv_recovery
if __name__ == '__main__':
 bv_recovery.startup(Path(__file__).resolve().parent)
import pad_access
import guest_priority
import priority_clock
import v95_pc_timing
from song_storage import SongStorage
import guest_conversations
import global_outputs
import intro_media
import native_audio_bridge
import song_assignments
import band_leader_mix
from native_routing import apply_sq_routes, split_source
from show_controller_integrated import ShowController, SongScore, MusicalEvent, MeterChange, KeyChange
ROOT=Path(__file__).resolve().parent
import runtime_v53
DATA=runtime_v53.data_root(ROOT)
DB=DATA/'bandaoke.db'
SONG_STORAGE=SongStorage(DATA)
BACKUP_DIR=DATA/'show-backups'
BACKUP_DIR.mkdir(exist_ok=True)
LOCK=threading.RLock()
STAGE_STREAM_SLOTS=threading.BoundedSemaphore(2)
STAGE_PUBLISHER=None
STAGE_PUBLISHER_LOCK=threading.RLock()
STAGE_FFMPEG=Path(r'C:\Program Files\Bandaoke\FFmpeg\bin\ffmpeg.exe')
STAGE_LAST_ERROR=''
STAGE_LAST_EXIT=None
STAGE_LOG=DATA/'stage_ffmpeg.log'
STAGE_LOG_HANDLE=None
STAGE_MEDIAMTX=None
STAGE_MEDIAMTX_EXE=Path(r'C:\Program Files\Bandaoke\MediaMTX\mediamtx.exe')
STAGE_MEDIAMTX_CONFIG=Path(r'C:\Program Files\Bandaoke\MediaMTX\mediamtx.yml')
STAGE_MEDIAMTX_LOG=DATA/'stage_mediamtx.log'
STAGE_CALIBRATION=DATA/'stage_calibration.json'
# Local-only prepared video frames. The FFmpeg decoder is NOT a playback clock.
SONG_FRAME_ROOT=Path(tempfile.gettempdir())/'bandaoke_song_frames'
SONG_FRAME_ROOT.mkdir(parents=True,exist_ok=True)
SONG_FRAME_JOBS={}
SONG_FRAME_LOCK=threading.RLock()
# Preview integration: the coordinator is shared across authenticated local clients.
# It NEVER claims audio transposition until an audio-engine acknowledgement arrives.
SHOW_COORDINATOR=ShowController()
SHOW_COORDINATOR_LOCK=threading.RLock()
# Observational bridge only: the WebAudio context remains the actual clock.
# A delayed HTTP request must never schedule or modify playback.
TRANSPORT_TELEMETRY={'received_monotonic':None,'position_ms':0,'playing':False,'source':'browser-webaudio'}


def coordinator_action(data):
 with SHOW_COORDINATOR_LOCK:
  c=SHOW_COORDINATOR; action=data.get('action')
  if action=='activate':
   raw=data.get('score',{})
   score=SongScore(base_key=raw['base_key'],bar_starts_ms=raw['bar_starts_ms'],
    events=[MusicalEvent(**x) for x in raw.get('events',[])],
    meters=[MeterChange(**x) for x in raw.get('meters',[{'bar':1,'numerator':4,'denominator':4}])],
    key_changes=[KeyChange(**x) for x in raw.get('key_changes',[])],
    source_to_stems_semitones=int(raw.get('source_to_stems_semitones',0)),
    default_capo=int(raw.get('default_capo',0)))
   c.activate(str(data['song_id']),score)
  elif action=='preload':c.preload_result(bool(data['success']),data.get('error'))
  elif action=='play_pause':c.start_pause()
  elif action=='reset':c.stop_return_zero()
  elif action=='finish':c.finish()
  elif action=='sync_position':c.sync_audio_position(int(data['position_ms']))
  elif action=='transport_telemetry':
   # Only accept a live position for an already-active controller. No implicit
   # song activation, no start/pause and no network work on the audio thread.
   pos=int(data['position_ms'])
   if pos<0 or pos>86400000:raise ValueError('Invalid transport position')
   TRANSPORT_TELEMETRY.update(received_monotonic=time.monotonic(),position_ms=pos,playing=bool(data.get('playing')))
   if c.phase in (Phase.PLAYING,Phase.PAUSED):c.sync_audio_position(pos)
  elif action=='key_request':
   # No audio pitch-shift engine is connected: fail closed, never display a false key.
   raise ValueError('Live key changes unavailable: no synchronized stem pitch-shift engine connected')
  elif action=='key_reject':c.reject_key_change(int(data['request_id']),str(data.get('reason','audio rejected')))
  elif action=='capo':c.set_musician_capo(str(data['musician_id']),bool(data['no_capo']),None if data.get('capo') is None else int(data['capo']))
  else:raise ValueError('Unknown coordinator action')
  return c.flow_snapshot(data.get('musician_id'))


def song_prepare_frames(job_id,source):
 job=SONG_FRAME_JOBS[job_id]
 folder=Path(job['folder'])
 ffmpeg=str(STAGE_FFMPEG) if STAGE_FFMPEG.is_file() else shutil.which('ffmpeg')
 ffprobe=str(STAGE_FFMPEG.with_name('ffprobe.exe')) if STAGE_FFMPEG.with_name('ffprobe.exe').is_file() else shutil.which('ffprobe')
 try:
  if not ffmpeg or not ffprobe:raise RuntimeError('FFmpeg and ffprobe are both required')
  flags=getattr(subprocess,'CREATE_NO_WINDOW',0)
  meta=subprocess.run([ffprobe,'-v','error','-select_streams','v:0','-show_entries','frame=best_effort_timestamp_time','-of','csv=p=0',str(source)],capture_output=True,text=True,timeout=120,creationflags=flags)
  if meta.returncode:raise RuntimeError('ffprobe: '+meta.stderr[-300:])
  pts=[]
  for line in meta.stdout.splitlines():
   try:pts.append(float(line.strip().split(',')[0]))
   except (ValueError,IndexError):pass
  if not pts:raise RuntimeError('No video frames found')
  with SONG_FRAME_LOCK:job.update(stage='decoding frames',progress=0,total_frames=len(pts))
  if len(pts)>20000:raise RuntimeError('Video exceeds 20,000 frames; prepare a shorter clip')
  # Decode once to sequential JPEG frames, preserving original presentation order.
  cmd=[ffmpeg,'-hide_banner','-loglevel','error','-nostdin','-i',str(source),'-map','0:v:0','-an','-fps_mode','passthrough','-vf','scale=960:-2','-q:v','5',str(folder/'%06d.jpg')]
  result=subprocess.run(cmd,capture_output=True,timeout=300,creationflags=flags)
  if result.returncode:raise RuntimeError('Frame decode failed: '+result.stderr.decode(errors='replace')[-300:])
  count=len(list(folder.glob('*.jpg')))
  if count!=len(pts):raise RuntimeError(f'Frame count mismatch: decoded {count}, timestamps {len(pts)}')
  first=pts[0]
  # Hold the final frame for its frame interval; the final PTS is a frame start, not clip end.
  last_interval=max(1/60,pts[-1]-pts[-2]) if len(pts)>1 else 1/30
  with SONG_FRAME_LOCK:job.update(state='ready',stage='ready',progress=100,pts=[round(t-first,6) for t in pts],count=count,duration=max(0,pts[-1]-first+last_interval))
 except Exception as exc:
  with SONG_FRAME_LOCK:job.update(state='error',stage='error',error=str(exc))
 finally:
  try:source.unlink()
  except OSError:pass


def stage_calibration():
 try:
  d=json.loads(STAGE_CALIBRATION.read_text(encoding='utf-8'))
  v=int(d.get('hollyland_lead_ms',180))
  if 0<=v<=500:return v
 except (OSError,ValueError,TypeError,AttributeError):pass
 return 180

def stage_start_mediamtx():
 global STAGE_MEDIAMTX
 if stage_media_online():return 'MediaMTX already running'
 if not STAGE_MEDIAMTX_EXE.is_file() or not STAGE_MEDIAMTX_CONFIG.is_file():
  raise ValueError('MediaMTX executable/configuration not found in Program Files/Bandaoke/MediaMTX')
 with open(STAGE_MEDIAMTX_LOG,'a',encoding='utf-8') as logfile:
  STAGE_MEDIAMTX=subprocess.Popen([str(STAGE_MEDIAMTX_EXE),str(STAGE_MEDIAMTX_CONFIG)],
   cwd=str(STAGE_MEDIAMTX_EXE.parent),stdin=subprocess.DEVNULL,stdout=logfile,stderr=subprocess.STDOUT,
   creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
 for _ in range(30):
  if stage_media_online():return 'MediaMTX started'
  if STAGE_MEDIAMTX.poll() is not None:break
  time.sleep(0.1)
 raise ValueError('MediaMTX did not start. Check stage_mediamtx.log; possible port conflict.')

def stage_media_online():
 try:
  with socket.create_connection(('127.0.0.1',8889),timeout=0.5):return True
 except OSError:return False

def stage_log_tail():
 try:return STAGE_LOG.read_text(encoding='utf-8',errors='replace')[-3000:]
 except OSError:return ''

def stage_publisher_status():
 global STAGE_LAST_EXIT
 with STAGE_PUBLISHER_LOCK:
  code=STAGE_PUBLISHER.poll() if STAGE_PUBLISHER is not None else None
  if code is not None and STAGE_PUBLISHER is not None:STAGE_LAST_EXIT=code
  running=STAGE_PUBLISHER is not None and code is None
  return {'publisher_running':running,'mediamtx_online':stage_media_online(),
          'publisher_exit_code':STAGE_LAST_EXIT,'last_error':STAGE_LAST_ERROR,
          'ffmpeg_log_tail':stage_log_tail() if not running else '',
          'player_port':8889,'relative_hollyland_lead_ms':stage_calibration(),
          'calibration_applied':False,'mediamtx_managed':STAGE_MEDIAMTX is not None and STAGE_MEDIAMTX.poll() is None,
          'note':'Publisher running does not guarantee a WebRTC viewer is receiving video.'}

def stage_publisher_action(action):
 global STAGE_PUBLISHER,STAGE_LAST_ERROR,STAGE_LAST_EXIT,STAGE_LOG_HANDLE
 with STAGE_PUBLISHER_LOCK:
  if action=='start':
   if STAGE_PUBLISHER is not None and STAGE_PUBLISHER.poll() is None:return stage_publisher_status()
   STAGE_LAST_ERROR='';STAGE_LAST_EXIT=None
   if not STAGE_FFMPEG.is_file():raise ValueError('FFmpeg not found at '+str(STAGE_FFMPEG))
   if not stage_media_online():stage_start_mediamtx()
   cmd=[str(STAGE_FFMPEG),'-hide_banner','-loglevel','warning','-nostdin','-thread_queue_size','2','-f','dshow','-rtbufsize','8M','-i','video=OBS Virtual Camera','-an','-vf','fps=30,scale=1280:720:flags=fast_bilinear,format=nv12','-c:v','h264_qsv','-async_depth','1','-global_quality','25','-g','30','-bf','0','-f','rtsp','-rtsp_transport','tcp','rtsp://127.0.0.1:8554/bandaoke']
   try:
    if STAGE_LOG_HANDLE is not None:STAGE_LOG_HANDLE.close()
    STAGE_LOG_HANDLE=open(STAGE_LOG,'w',encoding='utf-8')
    STAGE_PUBLISHER=subprocess.Popen(cmd,stdin=subprocess.DEVNULL,stdout=STAGE_LOG_HANDLE,stderr=subprocess.STDOUT,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    time.sleep(0.8)
    code=STAGE_PUBLISHER.poll()
    if code is not None:
     STAGE_LAST_EXIT=code
     STAGE_LAST_ERROR='FFmpeg exited immediately (code '+str(code)+'). See diagnostic log below.'
   except OSError as exc:
    STAGE_LAST_ERROR=str(exc)
    raise ValueError('Unable to launch FFmpeg: '+str(exc))
  elif action=='stop':
   if STAGE_PUBLISHER is not None and STAGE_PUBLISHER.poll() is None:
    STAGE_PUBLISHER.terminate()
    try:STAGE_PUBLISHER.wait(timeout=3)
    except subprocess.TimeoutExpired:STAGE_PUBLISHER.kill()
   STAGE_PUBLISHER=None
   STAGE_LAST_ERROR=''
  else:raise ValueError('Unknown stage action')
 return stage_publisher_status()

# Optional Cloudflare public guest-page routing control. Configure environment variables
# BANDAOKE_ROUTING_CONTROL_URL and BANDAOKE_ROUTING_CONTROL_SECRET on the gig PC.
# No secret is ever sent to the MC browser.
def routing_windows_setting(name):
 # Read the saved Windows user setting directly, independently of the launcher.
 # Fall back to the process environment for non-Windows deployments.
 if os.name == 'nt':
  try:
   import winreg
   with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r'Environment') as key:
    value, _ = winreg.QueryValueEx(key, name)
    if isinstance(value, str) and value.strip():
     return value.strip()
  except (OSError, ImportError):
   pass
 return os.getenv(name, '').strip()

def routing_call(mode=None):
 url=routing_windows_setting('BANDAOKE_ROUTING_CONTROL_URL')
 secret=routing_windows_setting('BANDAOKE_ROUTING_CONTROL_SECRET')
 if not url or not secret:
  raise ValueError('Cloudflare routing control not configured on this PC')
 if not url.startswith('https://'):
  raise ValueError('Routing control URL must use HTTPS')
 if mode is not None and mode not in ('auto','live','holding'):
  raise ValueError('Invalid routing mode')
 body=None if mode is None else json.dumps({'mode':mode}).encode('utf-8')
 req=urllib.request.Request(url,data=body,headers={'Authorization':'Bearer '+secret,'Accept':'application/json','User-Agent':'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36',**({'Content-Type':'application/json'} if body else {})},method='POST' if body else 'GET')
 try:
  with urllib.request.urlopen(req,timeout=8) as response:
   return json.loads(response.read(16384).decode('utf-8'))
 except urllib.error.HTTPError as exc:
  raise ValueError('Cloudflare control returned HTTP '+str(exc.code))
 except (urllib.error.URLError,TimeoutError,OSError) as exc:
  raise ValueError('Cloudflare control unavailable: '+str(exc))

KIOSK_SESSIONS={}
MC_SESSIONS={}
LOGIN_ATTEMPTS={}
GUEST_RATE_EVENTS={}
GUEST_RATE_LOCK=threading.Lock()
# Optional dependency: python -m pip install pywebpush cryptography
try:
 from pywebpush import webpush, WebPushException
 from cryptography.hazmat.primitives.asymmetric import ec
 from cryptography.hazmat.primitives import serialization
 PUSH_AVAILABLE=True
except ImportError:
 PUSH_AVAILABLE=False
PUSH_DISPATCH_LOCK=threading.Lock()
# OBS WebSocket is optional; only the host PC connects to OBS (never the browser).
OBS_SCENES=('Song','Queue','Info','Camera')
OBS_CONFIG_FILE=DATA/'.obs_connection.json'
def obs_config():
 config={'host':'127.0.0.1','port':4455,'password':''}
 if OBS_CONFIG_FILE.exists():
  try:
   saved=json.loads(OBS_CONFIG_FILE.read_text(encoding='utf-8'))
   if isinstance(saved,dict):config.update({k:saved[k] for k in config if k in saved})
  except (OSError,ValueError):pass
 return config
def save_obs_config(data):
 current=obs_config()
 # Restrict OBS access to local machine, never arbitrary remote hosts.
 port=int(data.get('port',current['port']))
 if port<1 or port>65535:raise ValueError('OBS port must be 1–65535')
 password=data.get('password',None)
 if password is not None:
  if not isinstance(password,str) or len(password)>512:raise ValueError('Invalid OBS password')
  if password:current['password']=password
 current['host']='127.0.0.1'
 current['port']=port
 tmp=OBS_CONFIG_FILE.with_suffix('.tmp')
 tmp.write_text(json.dumps(current),encoding='utf-8')
 try:os.chmod(tmp,0o600)
 except OSError:pass
 tmp.replace(OBS_CONFIG_FILE)
 return {'ok':True,'host':'127.0.0.1','port':port,'password_set':bool(current['password'])}

def obs_enabled():
 from contextlib import closing
 with closing(connect()) as db:return setting(db,'auto_obs_scenes','no')=='yes'

DIRECT_CAMERA_UNTIL = 0

def direct_output_config(db):
 selected=setting(db,'direct_selected','Queue')
 if selected=='Camera':selected='Queue'
 return {'obs':setting(db,'auto_obs_scenes','no')=='yes','selected':'Camera' if time.monotonic()<DIRECT_CAMERA_UNTIL else selected,
         'monitor':json.loads(setting(db,'direct_monitor','null'))}

def song_with_global_outputs(song):
 from contextlib import closing
 with closing(connect()) as db:return global_outputs.apply(song,global_outputs.read(db))

def obs_request(scene=None):
 if not obs_enabled():raise ValueError("OBS output is disabled in Settings")
 if scene is not None and scene not in OBS_SCENES:raise ValueError('Unknown OBS scene')
 try:
  import obsws_python as obs
 except ImportError:
  raise RuntimeError('OBS control requires: py -m pip install obsws-python')
 config=obs_config()
 host=config['host']
 if host not in ('127.0.0.1','localhost','::1'):
  raise RuntimeError('OBS must be accessed locally on the host PC')
 port=int(config['port'])
 password=config['password']
 client=obs.ReqClient(host=host,port=port,password=password,timeout=2)
 if scene is not None:
  available=[item['sceneName'] for item in client.get_scene_list().scenes]
  if scene not in available:raise ValueError('OBS scene not found: '+scene)
  client.set_current_program_scene(scene)
 return {'connected':True,'scene':client.get_current_program_scene().current_program_scene_name}



def obs_scene_screenshot(scene):
 if not obs_enabled():raise ValueError("OBS output is disabled in Settings")
 if scene not in OBS_SCENES:raise ValueError('Unknown OBS scene')
 try:
  import obsws_python as obs
 except ImportError:
  raise RuntimeError('OBS control requires obsws-python')
 cfg=obs_config()
 client=obs.ReqClient(host='127.0.0.1',port=int(cfg['port']),password=cfg['password'],timeout=4)
 # OBS WebSocket GetSourceScreenshot works on scenes, including scenes not on Program.
 result=client.get_source_screenshot(scene,'png',640,360,70)
 uri=result.image_data
 if not isinstance(uri,str) or not uri.startswith('data:image/png;base64,'):
  raise RuntimeError('OBS did not return a PNG preview')
 raw=base64.b64decode(uri.split(',',1)[1],validate=True)
 if len(raw)>2_000_000:raise RuntimeError('OBS preview too large')
 return raw

def guest_rate_limit(identity, category, limit, window):
 # In-memory limits: reset when the server restarts. No guest emails or DB writes.
 now=time.monotonic()
 key=(identity,category)
 with GUEST_RATE_LOCK:
  if len(GUEST_RATE_EVENTS)>5000:
   for k,events in list(GUEST_RATE_EVENTS.items()):
    if not events or events[-1]<now-3600:GUEST_RATE_EVENTS.pop(k,None)
  events=[t for t in GUEST_RATE_EVENTS.get(key,[]) if t>now-window]
  if len(events)>=limit:
   GUEST_RATE_EVENTS[key]=events
   return False
  events.append(now)
  GUEST_RATE_EVENTS[key]=events
  return True

def connect():
 c=sqlite3.connect(DB,timeout=10)
 c.row_factory=sqlite3.Row
 return c

def init():
 with connect() as c:
  intro_media.initialize(c)
  c.executescript('''CREATE TABLE IF NOT EXISTS songs(id INTEGER PRIMARY KEY,title TEXT UNIQUE NOT NULL);
  CREATE TABLE IF NOT EXISTS entries(id INTEGER PRIMARY KEY,singer TEXT NOT NULL,song TEXT NOT NULL,status TEXT NOT NULL DEFAULT 'waiting',position INTEGER NOT NULL DEFAULT 0,created TEXT NOT NULL,completed TEXT);
  CREATE TABLE IF NOT EXISTS requests(id INTEGER PRIMARY KEY,singer TEXT NOT NULL,song TEXT NOT NULL,created TEXT NOT NULL,guest_token TEXT DEFAULT '');''')
  for col in ('genre','decade','vocal','difficulty'):
   if col not in [r[1] for r in c.execute('PRAGMA table_info(songs)')]: c.execute(f'ALTER TABLE songs ADD COLUMN {col} TEXT DEFAULT \'\'')
  if 'active' not in [r[1] for r in c.execute('PRAGMA table_info(songs)')]: c.execute('ALTER TABLE songs ADD COLUMN active INTEGER NOT NULL DEFAULT 1')
  if 'guest_token' not in [r[1] for r in c.execute('PRAGMA table_info(entries)')]: c.execute("ALTER TABLE entries ADD COLUMN guest_token TEXT DEFAULT ''")
  if 'guest_token' not in [r[1] for r in c.execute('PRAGMA table_info(requests)')]: c.execute("ALTER TABLE requests ADD COLUMN guest_token TEXT DEFAULT ''")
  c.execute("CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY,value TEXT NOT NULL)")
  c.execute("CREATE TABLE IF NOT EXISTS song_performance_settings(song_id TEXT PRIMARY KEY, bpm INTEGER NOT NULL, key_semitones INTEGER NOT NULL, updated TEXT NOT NULL)")
  c.execute("CREATE TABLE IF NOT EXISTS guest_request_history(id INTEGER PRIMARY KEY,show_id INTEGER NOT NULL,guest_token TEXT NOT NULL,singer TEXT NOT NULL,song TEXT NOT NULL,status TEXT NOT NULL,updated TEXT NOT NULL)")
  c.execute("INSERT OR IGNORE INTO settings(key,value) VALUES('max_requests','2')")
  c.execute("INSERT OR IGNORE INTO settings(key,value) VALUES('max_song_plays','2')")
  c.execute("INSERT OR IGNORE INTO settings(key,value) VALUES('kiosk_locked','0')")
  c.execute("INSERT OR IGNORE INTO settings(key,value) VALUES('show_code',?)",(f'{secrets.randbelow(10000):04d}',))
  c.execute("CREATE TABLE IF NOT EXISTS shows(id INTEGER PRIMARY KEY AUTOINCREMENT,name TEXT NOT NULL,created TEXT NOT NULL,archived TEXT,active INTEGER NOT NULL DEFAULT 0)")
  c.execute("CREATE TABLE IF NOT EXISTS performance_log(id INTEGER PRIMARY KEY AUTOINCREMENT,show_id INTEGER NOT NULL,singer TEXT NOT NULL,song TEXT NOT NULL,started TEXT NOT NULL,entry_id INTEGER)")
  c.execute("""CREATE TABLE IF NOT EXISTS push_subscriptions(
     endpoint TEXT PRIMARY KEY, guest_token TEXT NOT NULL, subscription_json TEXT NOT NULL,
     created TEXT NOT NULL)""")
  c.execute("""CREATE TABLE IF NOT EXISTS push_alerts(
     show_id INTEGER NOT NULL, entry_id INTEGER NOT NULL, guest_token TEXT NOT NULL,
     stage TEXT NOT NULL, sent_at TEXT NOT NULL,
     PRIMARY KEY(show_id,entry_id,stage))""")
  c.execute("""CREATE TABLE IF NOT EXISTS push_stage_state(
      show_id INTEGER NOT NULL,
      entry_id INTEGER NOT NULL,
      stage TEXT NOT NULL DEFAULT '',
      pending INTEGER NOT NULL DEFAULT 0,
      PRIMARY KEY(show_id,entry_id))""")
  for table in ('entries','requests','performance_log'):
   if 'song_limit_reset' not in {row[1] for row in c.execute(f'PRAGMA table_info({table})')}:
    c.execute(f'ALTER TABLE {table} ADD COLUMN song_limit_reset INTEGER NOT NULL DEFAULT 0')
  # Upgrade any table created by an earlier cooldown patch without deleting data.
  state_cols={r[1] for r in c.execute('PRAGMA table_info(push_stage_state)')}
  if 'pending' not in state_cols:
   c.execute('ALTER TABLE push_stage_state ADD COLUMN pending INTEGER NOT NULL DEFAULT 0')
  for table in ('entries','requests'):
   if 'show_id' not in [r[1] for r in c.execute(f'PRAGMA table_info({table})')]:c.execute(f'ALTER TABLE {table} ADD COLUMN show_id INTEGER')
  active=c.execute('SELECT id FROM shows WHERE active=1 LIMIT 1').fetchone()
  if not active:
   cur=c.execute('INSERT INTO shows(name,created,active) VALUES(?,?,1)',('Imported show',stamp()))
   active=(cur.lastrowid,)
  for table in ('entries','requests'):c.execute(f'UPDATE {table} SET show_id=? WHERE show_id IS NULL',(active[0],))
  # Request IDs are reused when requests are deleted. History IDs must be independent.
  cols={r[1] for r in c.execute("PRAGMA table_info(guest_request_history)")}
  if 'mc_message' not in cols:
   c.execute("ALTER TABLE guest_request_history ADD COLUMN mc_message TEXT NOT NULL DEFAULT ''")
  if 'request_id' not in cols:
   c.execute("ALTER TABLE guest_request_history ADD COLUMN request_id INTEGER")
   # Preserve historical records; only still-pending records can be tied to live requests.
   c.execute("UPDATE guest_request_history SET request_id=id WHERE status='Pending' AND EXISTS (SELECT 1 FROM requests r WHERE r.id=guest_request_history.id AND r.show_id=guest_request_history.show_id)")
  c.execute("""INSERT INTO guest_request_history(show_id,guest_token,singer,song,status,updated,request_id)
               SELECT r.show_id,COALESCE(r.guest_token,''),r.singer,r.song,'Pending',r.created,r.id FROM requests r
               WHERE NOT EXISTS(SELECT 1 FROM guest_request_history h WHERE h.show_id=r.show_id AND h.request_id=r.id AND h.status='Pending')""")
  guest_priority.ensure_columns(c)
  guest_conversations.initialize(c)
  priority_clock.initialize(c)
  # Existing completed performances are migrated into an immutable performance ledger.
  c.execute("INSERT INTO performance_log(show_id,singer,song,started,entry_id,song_limit_reset) SELECT e.show_id,e.singer,e.song,COALESCE(e.completed,e.created),e.id,e.song_limit_reset FROM entries e WHERE e.status='completed' AND NOT EXISTS (SELECT 1 FROM performance_log p WHERE p.show_id=e.show_id AND p.entry_id=e.id)")
  if c.execute('SELECT COUNT(*) FROM songs').fetchone()[0]==0:
   c.executemany('INSERT OR IGNORE INTO songs(title) VALUES(?)',[(s,) for s in json.loads((DATA/'songs.json').read_text(encoding='utf8'))])

def setting(c,key,default=''):
 r=c.execute('SELECT value FROM settings WHERE key=?',(key,)).fetchone()
 return r['value'] if r else default

def password_hash(password,salt=None):
 salt=salt or secrets.token_hex(16)
 return salt+':'+hashlib.pbkdf2_hmac('sha256',password.encode(),bytes.fromhex(salt),250000).hex()

def verify_password(password,stored):
 try:return hmac.compare_digest(password_hash(password,stored.split(':')[0]),stored)
 except (ValueError,IndexError):return False

def kiosk_password_encrypt(password):
 # An installation-local encryption key. Keep this file private and back it up.
 from cryptography.fernet import Fernet
 key_path=DATA/'.kiosk_secret.key'
 if not key_path.exists():
  key_path.write_bytes(Fernet.generate_key())
  try:os.chmod(key_path,0o600)
  except OSError:pass
 return Fernet(key_path.read_bytes()).encrypt(password.encode('utf8')).decode('ascii')

def kiosk_password_decrypt(ciphertext):
 from cryptography.fernet import Fernet
 return Fernet((DATA/'.kiosk_secret.key').read_bytes()).decrypt(ciphertext.encode('ascii')).decode('utf8')

def kiosk_session(cookie):
 token=''
 for part in cookie.split(';'):
  if part.strip().startswith('bandaoke_kiosk='):token=part.strip().split('=',1)[1]
 return bool(token and KIOSK_SESSIONS.get(token,0)>time.time())

def mc_session(cookie):
 token=''
 for part in cookie.split(';'):
  if part.strip().startswith('bandaoke_mc='):token=part.strip().split('=',1)[1]
 return bool(token and MC_SESSIONS.get(token,0)>time.time())

def rate_check(key):
 now=time.time();recent=[x for x in LOGIN_ATTEMPTS.get(key,[]) if now-x<900]
 if len(recent)>=10:raise ValueError('Too many login attempts. Wait 15 minutes.')
 recent.append(now);LOGIN_ATTEMPTS[key]=recent

def cookie_header(name,value,max_age,secure=False):
 return f'{name}={value}; HttpOnly; SameSite=Strict; Path=/; Max-Age={max_age}'+('; Secure' if secure else '')

def stamp():return datetime.datetime.now().isoformat(timespec='seconds')
def rows(c,sql,args=()):return [dict(r) for r in c.execute(sql,args).fetchall()]
def renumber(c):
 for i,r in enumerate(c.execute("SELECT id FROM entries WHERE show_id=(SELECT id FROM shows WHERE active=1) AND status='waiting' AND show_id=(SELECT id FROM shows WHERE active=1) ORDER BY position,id").fetchall()):c.execute('UPDATE entries SET position=? WHERE id=?',(i,r['id']))
def current_show(c):
 r=c.execute('SELECT id FROM shows WHERE active=1').fetchone()
 return r['id']

def allocations(c,song,exclude_request=None,exclude_entry=None):
 sid=current_show(c);norm=song.strip().casefold()
 entries=rows(c,"SELECT id,song FROM entries WHERE show_id=? AND song_limit_reset=0 AND status IN ('waiting','performing') AND id NOT IN (SELECT entry_id FROM performance_log WHERE show_id=? AND entry_id IS NOT NULL)",(sid,sid))
 requests=rows(c,'SELECT id,song FROM requests WHERE show_id=? AND song_limit_reset=0',(sid,))
 ledger=rows(c,'SELECT song FROM performance_log WHERE show_id=? AND song_limit_reset=0',(sid,))
 return sum(x['song'].strip().casefold()==norm and x['id']!=exclude_entry for x in entries)+sum(x['song'].strip().casefold()==norm and x['id']!=exclude_request for x in requests)+sum(x['song'].strip().casefold()==norm for x in ledger)

class SongLimitReached(ValueError):
 pass

def check_song_limit(c,song,exclude_request=None,exclude_entry=None):
 limit=int(setting(c,'max_song_plays','2'))
 if limit>0 and allocations(c,song,exclude_request,exclude_entry)>=limit:
  error=SongLimitReached(f'"{song}" has reached its show limit of {limit} allocation(s), including requests, queue and performances.')
  error.show_id=current_show(c)
  raise error

def show_list():
 with connect() as c:
  return rows(c,"SELECT s.id,s.name,s.created,s.archived,s.active,(SELECT COUNT(*) FROM performance_log p WHERE p.show_id=s.id) AS performed,(SELECT COUNT(*) FROM entries e WHERE e.show_id=s.id AND e.status='waiting') AS waiting FROM shows s ORDER BY s.active DESC,s.id DESC")

def show_detail(show_id):
 with connect() as c:
  sh=c.execute('SELECT * FROM shows WHERE id=?',(show_id,)).fetchone()
  if not sh:raise ValueError('Show not found')
  return {'show':dict(sh),'performances':rows(c,'SELECT singer,song,started,priority_singer FROM performance_log WHERE show_id=? ORDER BY id',(show_id,)),'waiting':rows(c,"SELECT singer,song,position,created FROM entries WHERE show_id=? AND status='waiting' ORDER BY position,id",(show_id,)),'performing':rows(c,"SELECT singer,song,created FROM entries WHERE show_id=? AND status='performing'",(show_id,)),'completed':rows(c,"SELECT singer,song,created,completed FROM entries WHERE show_id=? AND status='completed'",(show_id,)),'requests':rows(c,'SELECT singer,song,created FROM requests WHERE show_id=?',(show_id,))}

def switch_show(action,show_id=None,name=None):
 # Archive by changing active flag; rows and ledger remain attached to the same Show ID.
 with LOCK,connect() as c:
  sid=current_show(c)
  if action=='new':
   c.execute('UPDATE shows SET active=0,archived=? WHERE id=?',(stamp(),sid))
   label=(name or '').strip()[:120] or 'Show '+datetime.datetime.now().strftime('%Y-%m-%d %H:%M')
   cur=c.execute('INSERT INTO shows(name,created,active) VALUES(?,?,1)',(label,stamp()))
   c.execute("INSERT OR REPLACE INTO settings(key,value) VALUES('show_code',?)",(f'{secrets.randbelow(10000):04d}',))
   runtime_v53.clear_chat(c)
   return {'ok':True,'show_id':cur.lastrowid}
  if action=='restore':
   target=c.execute('SELECT id FROM shows WHERE id=?',(show_id,)).fetchone()
   if not target:raise ValueError('Archived show not found')
   if target['id']==sid:raise ValueError('This show is already active')
   c.execute('UPDATE shows SET active=0,archived=? WHERE id=?',(stamp(),sid))
   c.execute('UPDATE shows SET active=1,archived=NULL WHERE id=?',(target['id'],))
   c.execute("INSERT OR REPLACE INTO settings(key,value) VALUES('show_code',?)",(f'{secrets.randbelow(10000):04d}',))
   return {'ok':True,'show_id':target['id']}
  raise ValueError('Invalid show action')

def push_key_path():
 return DATA/'push_vapid_private.pem'

def push_keys():
 """Generate and persist VAPID key once; changing it invalidates subscriptions."""
 if not PUSH_AVAILABLE:return None
 path=push_key_path()
 if path.exists():
  key=serialization.load_pem_private_key(path.read_bytes(),password=None)
 else:
  key=ec.generate_private_key(ec.SECP256R1())
  pem=key.private_bytes(serialization.Encoding.PEM,serialization.PrivateFormat.PKCS8,serialization.NoEncryption())
  fd=os.open(str(path),os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600)
  with os.fdopen(fd,'wb') as out:out.write(pem)
 pub=key.public_key().public_bytes(serialization.Encoding.X962,serialization.PublicFormat.UncompressedPoint)
 return base64.urlsafe_b64encode(pub).decode().rstrip('=')

def push_public_config():
 try:key=push_keys()
 except Exception as exc:
  print('Push key error:',exc);key=None
 return {'available':bool(key),'public_key':key or ''}

def register_push(data):
 if not PUSH_AVAILABLE:raise ValueError('Push service is not installed on the server')
 token=str(data.get('guest_token',''))
 sub=data.get('subscription')
 if len(token)<16 or len(token)>100:raise ValueError('Guest device token missing')
 if not isinstance(sub,dict) or not isinstance(sub.get('endpoint'),str) or not sub['endpoint'].startswith('https://') or len(sub['endpoint'])>2048:raise ValueError('Invalid push subscription')
 if not isinstance(sub.get('keys'),dict) or not all(isinstance(sub['keys'].get(k),str) for k in ('p256dh','auth')):raise ValueError('Invalid push keys')
 # Prevent accidental storage of arbitrary extra browser data.
 minimal={'endpoint':sub['endpoint'],'keys':{'p256dh':sub['keys']['p256dh'],'auth':sub['keys']['auth']}}
 with LOCK,connect() as c:
  c.execute('INSERT OR REPLACE INTO push_subscriptions(endpoint,guest_token,subscription_json,created) VALUES(?,?,?,?)',(sub['endpoint'],token,json.dumps(minimal),stamp()))
 return {'ok':True}

def push_unsubscribe(data):
 token=str(data.get('guest_token',''))
 endpoint=str(data.get('endpoint',''))
 with LOCK,connect() as c:c.execute('DELETE FROM push_subscriptions WHERE endpoint=? AND guest_token=?',(endpoint,token))
 return {'ok':True}

PUSH_REPEAT_SECONDS=300

def sync_push_stages(c):
 """Track transitions, including MC edits between dispatcher polls."""
 sid=current_show(c)
 waiting=rows(c,"SELECT id,singer,song,guest_token FROM entries WHERE show_id=? AND status='waiting' ORDER BY position,id",(sid,))
 performing=c.execute("SELECT COUNT(*) FROM entries WHERE show_id=? AND status='performing'",(sid,)).fetchone()[0]
 current={}
 for index,entry in enumerate(waiting):
  ahead=index+int(bool(performing))
  stage='next' if index==0 else 'two' if ahead==2 else ''
  current[entry['id']]=stage
 for entry_id,stage in current.items():
  previous=c.execute('SELECT stage FROM push_stage_state WHERE show_id=? AND entry_id=?',(sid,entry_id)).fetchone()
  if previous is None:
   c.execute('INSERT INTO push_stage_state(show_id,entry_id,stage,pending) VALUES(?,?,?,?)',(sid,entry_id,stage,int(bool(stage))))
  elif previous['stage']!=stage:
   c.execute('UPDATE push_stage_state SET stage=?,pending=? WHERE show_id=? AND entry_id=?',(stage,int(bool(stage)),sid,entry_id))
 # Completed/deleted singers leave the stage; a later restoration can rearm it.
 for old in rows(c,'SELECT entry_id FROM push_stage_state WHERE show_id=?',(sid,)):
  if old['entry_id'] not in current:
   c.execute("UPDATE push_stage_state SET stage='',pending=0 WHERE show_id=? AND entry_id=?",(sid,old['entry_id']))

def push_stage_jobs(c):
 sync_push_stages(c)
 sid=current_show(c)
 jobs=[]
 for entry in rows(c,"SELECT e.id,e.singer,e.song,e.guest_token,s.stage FROM entries e JOIN push_stage_state s ON s.show_id=e.show_id AND s.entry_id=e.id WHERE e.show_id=? AND e.status='waiting' AND s.pending=1 AND s.stage IN ('two','next')",(sid,)):
  if not entry['guest_token']:continue
  stage=entry['stage']
  last=c.execute('SELECT sent_at FROM push_alerts WHERE show_id=? AND entry_id=? AND stage=?',(sid,entry['id'],stage)).fetchone()
  if last:
   try:
    age=(datetime.datetime.now()-datetime.datetime.fromisoformat(last['sent_at'])).total_seconds()
    if age<PUSH_REPEAT_SECONDS:continue
   except ValueError:pass
  jobs.append((sid,entry,stage))
 return jobs

def push_diagnostics():
 """Localhost-only, read-only diagnostics; never expose device tokens or endpoints."""
 with connect() as c:
  sid=current_show(c)
  waiting=rows(c,"SELECT id,position,guest_token FROM entries WHERE show_id=? AND status='waiting' ORDER BY position,id",(sid,))
  performing=c.execute("SELECT COUNT(*) FROM entries WHERE show_id=? AND status='performing'",(sid,)).fetchone()[0]
  items=[]
  for index,entry in enumerate(waiting):
   ahead=index+int(bool(performing))
   stage='next' if index==0 else 'two' if ahead==2 else None
   token=entry['guest_token'] or ''
   count=c.execute('SELECT COUNT(*) FROM push_subscriptions WHERE guest_token=?',(token,)).fetchone()[0] if token else 0
   alerts=rows(c,'SELECT stage,sent_at FROM push_alerts WHERE show_id=? AND entry_id=? ORDER BY sent_at',(sid,entry['id']))
   items.append({'queue_position':index+1,'entry_id':entry['id'],'has_guest_token':bool(token),'matching_subscriptions':count,'eligible_stage':stage,'recorded_alerts':alerts,'pending_repeat':bool((c.execute('SELECT pending FROM push_stage_state WHERE show_id=? AND entry_id=?',(sid,entry['id'])).fetchone() or {'pending':0})['pending'])})
  return {'push_available':PUSH_AVAILABLE,'registered_subscriptions':c.execute('SELECT COUNT(*) FROM push_subscriptions').fetchone()[0],
   'active_show_id':sid,'performing_count':performing,'waiting':items,
   'recent_alerts':rows(c,'SELECT entry_id,stage,sent_at FROM push_alerts WHERE show_id=? ORDER BY sent_at DESC LIMIT 10',(sid,))}

def dispatch_push():
 if not PUSH_AVAILABLE:return
 if not PUSH_DISPATCH_LOCK.acquire(blocking=False):return
 try:
  with LOCK,connect() as c:
   jobs=push_stage_jobs(c)
   for sid,entry,stage in jobs:
    subs=rows(c,'SELECT endpoint,subscription_json FROM push_subscriptions WHERE guest_token=?',(entry['guest_token'],))
    if not subs:
     print(f'Push diagnostic: entry={entry["id"]} stage={stage} no matching subscription',flush=True)
     continue
    print(f'Push diagnostic: entry={entry["id"]} stage={stage} attempting {len(subs)} subscription(s)',flush=True)
    title='Bandaoke: You are NEXT!' if stage=='next' else 'Bandaoke: 2 songs away'
    body='You’re up next! Please make your way to the stage.' if stage=='next' else 'You’re coming up soon! Get ready to rock.'
    payload=json.dumps({'title':title,'body':body,'stage':stage,'entry_id':entry['id'],'show_id':sid,'url':'/guest'})
    delivered=False
    for sub in subs:
     try:
      webpush(subscription_info=json.loads(sub['subscription_json']),data=payload,
       vapid_private_key=str(push_key_path()),vapid_claims={'sub':'mailto:notifications@rockstar-experience.com'},ttl=300)
      delivered=True
      print(f'Push diagnostic: entry={entry["id"]} stage={stage} accepted by push service (not proof of iPhone display)',flush=True)
     except WebPushException as exc:
      if getattr(getattr(exc,'response',None),'status_code',None) in (404,410):c.execute('DELETE FROM push_subscriptions WHERE endpoint=?',(sub['endpoint'],))
      else:print('Push delivery error:',str(exc)[:200])
     except Exception as exc:print('Push delivery error:',str(exc)[:200])
    if delivered:
     c.execute('INSERT OR REPLACE INTO push_alerts(show_id,entry_id,guest_token,stage,sent_at) VALUES(?,?,?,?,?)',(sid,entry['id'],entry['guest_token'],stage,stamp()))
     c.execute('UPDATE push_stage_state SET pending=0 WHERE show_id=? AND entry_id=? AND stage=?',(sid,entry['id'],stage))
 finally:PUSH_DISPATCH_LOCK.release()

def push_dispatch_loop():
 while True:
  try:dispatch_push()
  except Exception as exc:print('Push dispatcher error:',str(exc)[:200])
  time.sleep(5)

def snapshot():
 with connect() as c:
  sid=current_show(c)
  show=c.execute('SELECT id,name,created FROM shows WHERE id=?',(sid,)).fetchone()
  return {'priority_late_batch':priority_clock.late_batch_ids(c,sid),'priority_clock':priority_clock.bounds(c,sid),'guest_threads':guest_conversations.threads(c,sid),'show':dict(show),'waiting':song_spacing.flag_waiting(c,sid,rows(c,"SELECT * FROM entries WHERE show_id=? AND status='waiting' ORDER BY position,id",(sid,))),'performing':rows(c,"SELECT * FROM entries WHERE show_id=? AND status='performing' ORDER BY id LIMIT 1",(sid,)),'completed':rows(c,"SELECT * FROM entries WHERE show_id=? AND status='completed' ORDER BY completed DESC,id DESC",(sid,)), 'requests':rows(c,"SELECT r.*, h.id AS history_id,h.mc_message FROM requests r LEFT JOIN guest_request_history h ON h.show_id=r.show_id AND h.request_id=r.id AND h.id=(SELECT MAX(h2.id) FROM guest_request_history h2 WHERE h2.show_id=r.show_id AND h2.request_id=r.id AND h2.status='Pending') WHERE r.show_id=? ORDER BY r.id",(sid,)), 'resolved_requests':rows(c,"SELECT id AS history_id,request_id AS id,singer,song,status,mc_message FROM guest_request_history WHERE show_id=? AND status IN ('Approved','Declined') ORDER BY id DESC",(sid,)),'songs_count':c.execute('SELECT COUNT(*) FROM songs').fetchone()[0],'max_requests':int(setting(c,'max_requests','2')),'max_song_plays':int(setting(c,'max_song_plays','2')),'song_plays':rows(c,'SELECT song,COUNT(*) AS plays FROM performance_log WHERE show_id=? GROUP BY LOWER(TRIM(song)) ORDER BY song',(sid,)),'song_allocations':rows(c,"SELECT song,COUNT(*) AS allocations FROM (SELECT song FROM entries WHERE show_id=? AND song_limit_reset=0 AND status IN ('waiting','performing') AND id NOT IN (SELECT entry_id FROM performance_log WHERE show_id=? AND entry_id IS NOT NULL) UNION ALL SELECT song FROM requests WHERE show_id=? AND song_limit_reset=0 UNION ALL SELECT song FROM performance_log WHERE show_id=? AND song_limit_reset=0) GROUP BY LOWER(TRIM(song)) ORDER BY song",(sid,sid,sid,sid)),'kiosk_locked':setting(c,'kiosk_locked','0')=='1','crowd_requests_open':setting(c,'kiosk_locked','0')!='1','show_code':setting(c,'show_code','')}

def process(data,kiosk=False):
 action=data.get('action');id=data.get('id')
 with LOCK,connect() as c:
  if action in ('priority_shuffle','priority_lock') or (action=='reorder' and data.get('priority_time_check') is True):c.execute('BEGIN IMMEDIATE')
  sid=current_show(c)
  override=data.get('override_song_limit') is True and action in ('add','approve','edit')
  if override and data.get('limit_show_id')!=sid:raise ValueError('The active show changed. Try scheduling again.')
  if action=='request_message' or (action in ('approve','reject') and 'history_id' in data):
   note=data.get('mc_message','')
   if not isinstance(note,str) or len(note)>500:raise ValueError('Message must be 500 characters or fewer')
   if data.get('show_id')!=sid:raise ValueError('The active show has changed')
   record=c.execute('SELECT request_id,status,mc_message FROM guest_request_history WHERE id=? AND show_id=?',(data.get('history_id'),sid)).fetchone()
   if not record or record['request_id']!=id or (action!='request_message' and record['status']!='Pending'):
    raise ValueError('Request has changed. Refresh the queue.')
   if note.strip():
    c.execute("INSERT INTO guest_messages(history_id,role,body) VALUES(?,'MC',?)",(data['history_id'],note.strip()))
   elif action!='request_message':
    note=record['mc_message']
   c.execute('UPDATE guest_request_history SET mc_message=?,updated=? WHERE id=? AND show_id=?',(note.strip(),stamp(),data['history_id'],sid))
  if action=='request_message':return {'ok':True}
  if action in ('add','request'):
   singer=str(data.get('singer','')).strip()[:100];song=str(data.get('song','')).strip()[:250]
   if not singer or not song:raise ValueError('Singer and song are required')
   if not override:check_song_limit(c,song)
   if action=='request':
    match=c.execute('SELECT 1 FROM songs WHERE active=1 AND LOWER(TRIM(title))=LOWER(?)',(song,)).fetchone()
    if not match:raise ValueError('Please choose a song from the available catalogue.')
    if setting(c,'kiosk_locked','0')=='1':raise ValueError('Song requests are currently closed by the MC.')
    token='kiosk' if kiosk else str(data.get('guest_token',''))[:100]
    if kiosk:
     limit=int(setting(c,'max_requests','2'))
     pending=c.execute('SELECT COUNT(*) FROM requests WHERE show_id=? AND LOWER(singer)=LOWER(?)',(sid,singer)).fetchone()[0]
     active=c.execute("SELECT COUNT(*) FROM entries WHERE show_id=? AND status IN ('waiting','performing') AND LOWER(singer)=LOWER(?)",(sid,singer)).fetchone()[0]
     if pending+active>=limit:raise ValueError(f'Maximum {limit} active requests per singer name.')
     if c.execute('SELECT 1 FROM requests WHERE show_id=? AND LOWER(singer)=LOWER(?) AND LOWER(song)=LOWER(?)',(sid,singer,song)).fetchone():
      raise ValueError('You already requested that song.')
    else:
     if len(token)<16: raise ValueError('Guest session required. Reload the guest page.')
     limit=int(setting(c,'max_requests','2'))
     # Pending + waiting + performing count; completed songs no longer count.
     # Name matching is case-insensitive; device token adds another restriction.
     for key,val in [('singer',singer),('guest_token',token)]:
      pending=c.execute('SELECT COUNT(*) FROM requests WHERE show_id=? AND LOWER('+key+')=LOWER(?)',(sid,val)).fetchone()[0] if key=='singer' else c.execute('SELECT COUNT(*) FROM requests WHERE show_id=? AND guest_token=?',(sid,token)).fetchone()[0]
      active=c.execute("SELECT COUNT(*) FROM entries WHERE show_id=? AND status IN ('waiting','performing') AND LOWER(singer)=LOWER(?)",(sid,singer,)).fetchone()[0] if key=='singer' else c.execute("SELECT COUNT(*) FROM entries WHERE show_id=? AND status IN ('waiting','performing') AND guest_token=?",(sid,token)).fetchone()[0]
      if pending+active>=limit:raise ValueError(f'Maximum {limit} active requests per '+('singer name' if key=='singer' else 'device')+'. Complete a song before requesting another.')
     duplicate=c.execute('SELECT 1 FROM requests WHERE show_id=? AND guest_token=? AND LOWER(song)=LOWER(?)',(sid,token,song)).fetchone()
     if duplicate:raise ValueError('You already requested that song.')
    cur=c.execute('INSERT INTO requests(singer,song,created,guest_token,show_id) VALUES(?,?,?,?,?)',(singer,song,stamp(),token,sid))
    c.execute('INSERT INTO guest_request_history(show_id,guest_token,singer,song,status,updated,request_id) VALUES(?,?,?,?,?,?,?)',(sid,token,singer,song,'Pending',stamp(),cur.lastrowid))
   else:
    pos=c.execute("SELECT COALESCE(MAX(position),-1)+1 FROM entries WHERE show_id=(SELECT id FROM shows WHERE active=1) AND status='waiting'").fetchone()[0]
    c.execute('INSERT INTO entries(singer,song,status,position,created,show_id) VALUES(?,?,?,?,?,?)',(singer,song,'waiting',pos,stamp(),sid))
  elif action=='approve':
   req=c.execute('SELECT * FROM requests WHERE id=? AND show_id=(SELECT id FROM shows WHERE active=1)',(id,)).fetchone()
   if not req:raise ValueError('Request not found')
   if not override and not req['song_limit_reset']:check_song_limit(c,req['song'],exclude_request=req['id'])
   pos=c.execute("SELECT COALESCE(MAX(position),-1)+1 FROM entries WHERE show_id=(SELECT id FROM shows WHERE active=1) AND status='waiting'").fetchone()[0]
   history=c.execute("SELECT MAX(id) FROM guest_request_history WHERE show_id=? AND request_id=? AND status='Pending'",(sid,id)).fetchone()[0]
   c.execute('INSERT INTO entries(singer,song,status,position,created,guest_token,show_id,guest_history_id,song_limit_reset,booking_created) VALUES(?,?,?,?,?,?,?,?,?,?)',(req['singer'],req['song'],'waiting',pos,stamp(),req['guest_token'],sid,history,req['song_limit_reset'],req['created']))
   c.execute('UPDATE guest_request_history SET status=?,updated=? WHERE request_id=? AND show_id=? AND status="Pending"',('Approved',stamp(),id,sid))
   c.execute('DELETE FROM requests WHERE id=? AND show_id=?',(id,sid))
  elif action=='reject':
   c.execute('UPDATE guest_request_history SET status=?,updated=? WHERE request_id=? AND show_id=? AND status="Pending"',('Declined',stamp(),id,sid))
   c.execute('DELETE FROM requests WHERE id=? AND show_id=?',(id,sid))
  elif action in ('priority_shuffle','priority_lock'):
   guest_priority.change(c,sid,data)
  elif action=='move':
   direction=int(data.get('direction',0));queue=rows(c,"SELECT id FROM entries WHERE show_id=(SELECT id FROM shows WHERE active=1) AND status='waiting' AND show_id=(SELECT id FROM shows WHERE active=1) ORDER BY position,id")
   ids=[x['id'] for x in queue]
   if id not in ids:raise ValueError('Singer is not waiting')
   idx=ids.index(id);target=idx+direction
   if 0<=target<len(ids):
    ids[idx],ids[target]=ids[target],ids[idx]
    for i,k in enumerate(ids):c.execute('UPDATE entries SET position=? WHERE id=?',(i,k))
  elif action=='reorder':
   ids=data.get('ids',[])
   existing=[r['id'] for r in c.execute("SELECT id FROM entries WHERE show_id=(SELECT id FROM shows WHERE active=1) AND status='waiting' AND show_id=(SELECT id FROM shows WHERE active=1) ORDER BY position,id")]
   if 'priority_expected' in data and (data.get('show_id')!=sid or data['priority_expected']!=existing):raise ValueError('Queue changed. Press shuffle again.')
   if data.get('priority_time_check') is True:priority_clock.validate(c,sid,ids)
   if len(ids)!=len(existing) or set(ids)!=set(existing):raise ValueError('Queue changed. Refresh and try again.')
   if data.get('priority_time_check') is True:song_spacing.check_queue(c,sid,ids)
   for i,k in enumerate(ids):c.execute('UPDATE entries SET position=? WHERE id=?',(i,k))
  elif action=='tag_song':
   title=str(data.get('title',''))
   tags={k:str(data.get(k,'')).strip()[:80] for k in ('genre','decade','vocal','difficulty')}
   if not c.execute('SELECT 1 FROM songs WHERE title=?',(title,)).fetchone():raise ValueError('Song not found')
   c.execute('UPDATE songs SET genre=?,decade=?,vocal=?,difficulty=? WHERE title=?',(*tags.values(),title))
  elif action=='start':
   current=c.execute("SELECT id FROM entries WHERE status='performing' AND show_id=(SELECT id FROM shows WHERE active=1)").fetchone()
   if current:raise ValueError('Complete the current performer first')
   target=c.execute("SELECT id FROM entries WHERE show_id=(SELECT id FROM shows WHERE active=1) AND status='waiting' AND show_id=(SELECT id FROM shows WHERE active=1) AND id=?",(id,)).fetchone() if id else c.execute("SELECT id FROM entries WHERE show_id=(SELECT id FROM shows WHERE active=1) AND status='waiting' AND show_id=(SELECT id FROM shows WHERE active=1) ORDER BY position,id LIMIT 1").fetchone()
   if not target:raise ValueError('No waiting singer')
   song=c.execute('SELECT song FROM entries WHERE id=? AND show_id=?',(target['id'],sid)).fetchone()['song']
   song_spacing.check(c,sid,[song])
   c.execute("UPDATE entries SET status='performing' WHERE id=?",(target['id'],))
   r=c.execute('SELECT singer,song,song_limit_reset FROM entries WHERE id=?',(target['id'],)).fetchone()
   c.execute('INSERT INTO performance_log(show_id,singer,song,started,entry_id,song_limit_reset) VALUES(?,?,?,?,?,?)',(sid,r['singer'],r['song'],stamp(),target['id'],r['song_limit_reset']))
   renumber(c)
  elif action=='return_waiting':
   current=c.execute("SELECT id FROM entries WHERE status='performing' AND show_id=(SELECT id FROM shows WHERE active=1)").fetchone()
   if not current:raise ValueError('No current performer')
   pos=c.execute("SELECT COALESCE(MAX(position),-1)+1 FROM entries WHERE show_id=(SELECT id FROM shows WHERE active=1) AND status='waiting'").fetchone()[0]
   c.execute("UPDATE entries SET status='waiting',position=? WHERE id=?",(pos,current['id']))
  elif action=='complete':
   target=c.execute("SELECT id FROM entries WHERE status='performing' AND show_id=(SELECT id FROM shows WHERE active=1) LIMIT 1").fetchone()
   if not target:raise ValueError('No current performer')
   if data.get('expected_entry_id') is not None and data['expected_entry_id']!=target['id']:raise ValueError('MC has changed the performer')
   c.execute("UPDATE entries SET status='completed',completed=? WHERE id=?",(stamp(),target['id']))
  elif action=='restore':
   pos=c.execute("SELECT COALESCE(MAX(position),-1)+1 FROM entries WHERE show_id=(SELECT id FROM shows WHERE active=1) AND status='waiting'").fetchone()[0]
   c.execute("UPDATE entries SET status='waiting',completed=NULL,position=? WHERE id=? AND show_id=(SELECT id FROM shows WHERE active=1) AND status='completed'",(pos,id))
  elif action=='delete':c.execute('DELETE FROM entries WHERE id=? AND show_id=?',(id,sid));renumber(c)
  elif action=='edit':
   singer=str(data.get('singer','')).strip()[:100];song=str(data.get('song','')).strip()[:250]
   if not singer or not song:raise ValueError('Singer and song are required')
   existing=c.execute('SELECT song,status FROM entries WHERE id=? AND show_id=(SELECT id FROM shows WHERE active=1)',(id,)).fetchone()
   if not existing:raise ValueError('Singer not found')
   if existing['song'].strip().casefold()!=song.casefold() and existing['status']=='waiting':
    if not override:check_song_limit(c,song,exclude_entry=id)
    c.execute('UPDATE entries SET song_limit_reset=0 WHERE id=? AND show_id=?',(id,sid))
   c.execute('UPDATE entries SET singer=?,song=? WHERE id=? AND show_id=?',(singer,song,id,sid))
  elif action=='clear':
   if data.get('confirm')!='CLEAR':raise ValueError('Confirmation required')
   c.execute("UPDATE guest_request_history SET status='Cancelled',updated=? WHERE show_id=? AND status='Pending'",(stamp(),sid))
   c.execute('DELETE FROM entries WHERE show_id=?',(sid,));c.execute('DELETE FROM requests WHERE show_id=?',(sid,))
  else:raise ValueError('Unknown action')
  sync_push_stages(c)
 return {'ok':True} if action=='request' else snapshot()


BACKUP_LOCK=threading.RLock()

def backup_database():
 with BACKUP_LOCK:
  return write_database_backup()

def write_database_backup():
 name='bandaoke-'+datetime.datetime.now().strftime('%Y%m%d-%H%M%S-%f')+'.db'
 target=BACKUP_DIR/name
 with connect() as c,sqlite3.connect(target) as out:c.backup(out)
 # Optional additional copy into an already configured, synced OneDrive folder.
 folder=os.getenv('BANDAOKE_ONEDRIVE_BACKUP','').strip()
 if folder:
  dest=Path(folder).expanduser()
  if not dest.is_dir():raise ValueError('OneDrive backup folder does not exist; local backup was saved')
  shutil.copy2(target,dest/name)
 return str(target)

def library_action(data):
 action=data.get('action')
 if action=='backup':return {'ok':True,'local_backup':backup_database()}
 if action not in ('save','archive','restore','delete'):raise ValueError('Unknown library action')
 with LOCK,connect() as c:
  if action=='save':
   title=str(data.get('title','')).strip()[:250]
   if not title:raise ValueError('Song title required')
   tags=[str(data.get(k,'')).strip()[:80] for k in ('genre','decade','vocal','difficulty')]
   id=data.get('id')
   if id is None:
    c.execute('INSERT INTO songs(title,genre,decade,vocal,difficulty,active) VALUES(?,?,?,?,?,1)',(title,*tags))
   else:
    cur=c.execute('UPDATE songs SET title=?,genre=?,decade=?,vocal=?,difficulty=? WHERE id=?',(title,*tags,id))
    if cur.rowcount!=1:raise ValueError('Song not found')
  elif action=='delete':
   record=c.execute('SELECT title,active FROM songs WHERE id=?',(data.get('id'),)).fetchone()
   if not record:raise ValueError('Song not found')
   if record['active']:raise ValueError('Archive the song before permanently deleting it')
   c.execute('DELETE FROM songs WHERE id=?',(data.get('id'),))
  else:
   cur=c.execute('UPDATE songs SET active=? WHERE id=?',(0 if action=='archive' else 1,data.get('id')))
   if cur.rowcount!=1:raise ValueError('Song not found')
 return {'ok':True}

def band_leader_ffmpeg():
 config=native_audio_bridge.config_path()
 if config.is_file():
  try:
   custom=json.loads(config.read_text(encoding='utf-8-sig')).get('ffmpeg')
   if custom and Path(custom).is_file():return custom
  except (OSError,ValueError,TypeError,AttributeError):pass
 system=shutil.which('ffmpeg')
 if system:return system
 candidates=[ROOT/'FFmpeg'/'bin'/'ffmpeg.exe',ROOT.parent/'FFmpeg'/'bin'/'ffmpeg.exe',STAGE_FFMPEG,Path(r'C:\ffmpeg\bin\ffmpeg.exe')]
 return next((path for path in candidates if path.is_file()),None)

# Output files are derived from the saved original and keyed by its disk identity.
# The original remains the source for Song Manager, audio and song exports.
OUTPUT_VIDEO_LOCKS=tuple(threading.Lock() for _ in range(16))
OUTPUT_VIDEO_WORKERS=threading.BoundedSemaphore(2)

def output_video_file(original, prepare=False):
 info=original.stat()
 key=hashlib.sha256(f'{original}|{info.st_size}|{info.st_mtime_ns}|{info.st_ctime_ns}'.encode()).hexdigest()
 cache=DATA/'cache'/'song-output-video'
 converted=cache/(key+'.mp4')
 original_ready=cache/(key+'.original')
 if converted.is_file():return converted
 if original_ready.is_file():return original
 lock=OUTPUT_VIDEO_LOCKS[int(key[:4],16)%len(OUTPUT_VIDEO_LOCKS)]
 if not lock.acquire(blocking=prepare):return None
 try:
  if converted.is_file():return converted
  if original_ready.is_file():return original
  ffmpeg=band_leader_ffmpeg()
  if not ffmpeg:raise RuntimeError('FFmpeg is required to prepare Song Output video')
  probe_name='ffprobe.exe' if os.name=='nt' else 'ffprobe'
  adjacent=Path(ffmpeg).with_name(probe_name)
  probe=str(adjacent) if adjacent.is_file() else shutil.which(probe_name)
  flags=getattr(subprocess,'CREATE_NO_WINDOW',0)
  if probe and original.suffix.lower() in ('.mp4','.m4v'):
   result=subprocess.run([probe,'-v','error','-select_streams','v:0','-show_entries',
    'stream=codec_name,pix_fmt,codec_tag_string','-of','json',str(original)],
    capture_output=True,text=True,timeout=20,creationflags=flags)
   if result.returncode==0:
    streams=json.loads(result.stdout).get('streams',[])
    if any(s.get('codec_name')=='h264' and s.get('pix_fmt')=='yuv420p' and
           s.get('codec_tag_string')=='avc1' for s in streams):
     cache.mkdir(parents=True,exist_ok=True)
     original_ready.touch()
     return original
  if not prepare:return None
  cache.mkdir(parents=True,exist_ok=True)
  temporary=cache/(key+'.'+uuid.uuid4().hex+'.tmp')
  try:
   with OUTPUT_VIDEO_WORKERS:
    result=subprocess.run([str(ffmpeg),'-hide_banner','-loglevel','error','-nostdin','-i',str(original),
     '-map','0:v:0','-an','-vf','scale=trunc(iw/2)*2:trunc(ih/2)*2','-c:v','libx264',
     '-threads','2','-fps_mode','passthrough','-preset','veryfast','-crf','19','-pix_fmt','yuv420p','-movflags','+faststart',
     '-f','mp4',str(temporary)],capture_output=True,text=True,timeout=300,creationflags=flags)
   if result.returncode:
    raise RuntimeError('Could not prepare Song Output video: '+result.stderr.strip()[-300:])
   os.replace(temporary,converted)
   return converted
  finally:
   temporary.unlink(missing_ok=True)
 finally:
  lock.release()

# MC requests transport from the active Band Leader, which owns the real audio clock.
SHOW_REMOTE={'owner':None,'seen':0.,'command':None,'result':'','last':None}
SHOW_REMOTE_LOCK=threading.Lock()

MUSICIAN_WAVE = {}

# V70 operator streams
SHOW_WAKE = threading.Condition()
SHOW_SEQUENCE = 0

def anchor_valid(flow, age, online):
 if not online or not flow:
  return False
 moving=flow.get('playing') or (flow.get('output') or {}).get('playing')
 return not moving or age<2

def wake_show_clients():
 global SHOW_SEQUENCE
 with SHOW_WAKE:
  SHOW_SEQUENCE += 1
  SHOW_WAKE.notify_all()

def stream_operator_events(handler, query):
 from contextlib import closing
 topic=query.get('topic',[''])[0]
 pad_clock=getattr(handler,'pad_role',None)=='musician' and topic=='clock'
 if topic not in ('state','clock','native'):
  return handler.send(400,{'error':'Unknown stream'})
 if not pad_clock and (handler.guest_host() or not handler.mc_authorized()):
  return handler.send(403,{'error':'MC login required'})
 owner=query.get('owner',[''])[0]
 if topic=='native' and (not handler.local_admin() or not re.fullmatch('[0-9a-f]{32}',owner)):
  return handler.send(403,{'error':'Local playback owner required'})
 handler.send_response(200)
 handler.send_header('Content-Type','text/event-stream')
 handler.send_header('Cache-Control','no-store')
 handler.send_header('X-Accel-Buffering','no')
 handler.send_header('Connection','close')
 handler.end_headers()
 handler.close_connection=True
 previous=None
 previous_lineup=None
 version=None
 last_write=0
 try:
  with closing(connect()) as db:
   while pad_clock or handler.mc_authorized():
    sequence=SHOW_SEQUENCE
    now=time.monotonic()
    message=None
    if topic=='native':
     status=native_audio_bridge.request(owner=native_audio_bridge.SERVER_OWNER)
     message=json.dumps(status,separators=(',',':'))
    elif topic=='state':
     current=db.execute('PRAGMA data_version').fetchone()[0]
     if current!=version:
      version=current
      message=json.dumps(snapshot(),separators=(',',':'))
    else:
     current=db.execute('PRAGMA data_version').fetchone()[0]
     if current!=version:
      version=current
      sid=current_show(db)
      code=setting(db,'show_code','')
      lineup={'show_code':code,'performing':rows(db,"SELECT id,singer,song FROM entries WHERE show_id=? AND status='performing' ORDER BY id LIMIT 1",(sid,)),'waiting':rows(db,"SELECT id,singer,song FROM entries WHERE show_id=? AND status='waiting' ORDER BY position,id LIMIT 5",(sid,))}
     with SHOW_REMOTE_LOCK:
      remote=SHOW_REMOTE
      stamp,flow=remote.get('flow_sample') or (0,None)
      online=bool(remote['owner']) and now-remote['seen']<12 and player_console.active(str(remote['owner']).replace('-',''))
      current_flow=flow if anchor_valid(flow,now-stamp,online) else None
      command=remote.get('command') if online else None
      status={'online':online,'result':remote['result'],'controls':(current_flow or {}).get('controls',{}),'pending':bool(command)}
      identity=(stamp if current_flow else None,lineup,online,remote['result'],command and command['token'])
     if previous!=identity:
      packet={'flow':pad_access.musician_flow(current_flow) if pad_clock else current_flow,
              'age':max(0,time.monotonic()-stamp) if current_flow else 0,
              'status':{'pending':False} if pad_clock else status}
      if not pad_clock and lineup!=previous_lineup:
       packet['lineup']=lineup
       previous_lineup=lineup
      message=json.dumps(packet,separators=(',',':'))
    if message is not None and (topic!='state' or previous!=message):
     handler.wfile.write(('data: '+message+'\n\n').encode())
     handler.wfile.flush()
     previous=identity if topic=='clock' else message
     last_write=now
    elif now-last_write>=4:
     handler.wfile.write(b'event: alive\ndata: {}\n\n')
     handler.wfile.flush()
     last_write=now
    if topic=='native':
     time.sleep(.4)
    elif topic=='state':
     time.sleep(.45)
    else:
     with SHOW_WAKE:
      SHOW_WAKE.wait_for(lambda: SHOW_SEQUENCE!=sequence,timeout=.45)
 except (OSError,RuntimeError,ValueError,sqlite3.Error):
  return


def leader_remote(handler):
 musician_pad=getattr(handler,'pad_role',None)=='musician'
 if not musician_pad and (handler.guest_host() or not handler.mc_authorized()):return handler.send(403,{'error':'MC login required'})
 origin=urlsplit(handler.headers.get('Origin',''))
 if origin.netloc.lower()!=handler.headers.get('Host','').lower() or origin.scheme not in ('http','https'):return handler.send(403,{'error':'Open the operator page on this server'})
 try:
  size=int(handler.headers.get('Content-Length',0))
  if not 0<size<=16384:raise ValueError('Invalid request')
  data=json.loads(handler.rfile.read(size))
  with SHOW_REMOTE_LOCK:
   st=SHOW_REMOTE;now=time.monotonic();online=now-st['seen']<12 and player_console.active(str(st['owner']).replace('-',''))
   action=data['action']
   if musician_pad and action!='flow':return handler.send(403,{'error':'Pad access is limited to the musician display'})
   if action=='flow-update':
    if not handler.local_admin() or not online or str(uuid.UUID(data['owner']))!=st['owner']:return handler.send(403,{'error':'Inactive playback owner'})
    v95_pc_timing.align(data['flow'],data.get('sampledAt'))
    data['flow']['serverAt']=round(time.time()*1000)
    st['flow_sample']=(now,data['flow'])
    wake_show_clients()
    return handler.send(200,{'ok':True})
   if action=='flow':
    stamp,flow=st.get('flow_sample') or (0,None)
    if anchor_valid(flow,now-stamp,online):
     fields=pad_access.musician_flow(flow) if musician_pad else flow
     return handler.send(200,{'flow':dict(fields,age=now-stamp)})
    return handler.send(200,{'flow':None})
   if action=='stage-check':
    if not (handler.local_admin() and online and player_console.active(data.get('owner')) and
            str(uuid.UUID(data['owner']))==st['owner']):
     return handler.send(403,{'error':'Inactive show PC playback owner'})
    from contextlib import closing
    with closing(connect()) as db:
     entry=rows(db,"SELECT id,song FROM entries WHERE show_id=? AND status='performing' ORDER BY id LIMIT 1",(current_show(db),))
    return handler.send(200,{'performing':entry})
   if action=='heartbeat':
    if not player_console.active(data.get('owner')):return handler.send(403,{'error':'Inactive player'})
    if not handler.local_admin():return handler.send(403,{'error':'Playback runs on the show PC'})
    owner=str(uuid.UUID(data['owner']))
    if not online or st['owner']==owner:
     if st['owner']!=owner:st.update(command=None,flow_sample=None)
     st.update(owner=owner,seen=now)
     cmd=st['command']
     if cmd and now-cmd['created']>12:st.update(command=None,result='Transport request expired')
     if st['command'] and data.get('ack')==st['command']['token']:
      st.update(command=None,result=str(data.get('result',''))[:160])
     return handler.send(200,{'owner':True,'command':st['command'],'resync':not st.get('flow_sample')})
    return handler.send(200,{'owner':False})
   if action=='play':action='song-play'
   if action in ('status','song-play','song-pause') and not online:
    session=native_audio_bridge.session_status()
    if session.get('performed') and session.get('entry_id') is not None:
     from contextlib import closing
     with closing(connect()) as db:
      current=db.execute("SELECT id,song FROM entries WHERE status='performing' AND show_id=(SELECT id FROM shows WHERE active=1) LIMIT 1").fetchone()
     if current and current[0]==session['entry_id'] and session['position']<session['duration']:
      if action!='status':
       if data.get('entry')!=current[0]:raise ValueError('MC performer changed')
       session=native_audio_bridge.request({'owner':native_audio_bridge.SERVER_OWNER,
        'expected_entry':current[0],'action':'play' if action=='song-play' else 'pause'})
      controls={'stageEntry':current[0],'stageSong':current[1],'stageStatus':'active',
       'song-play':not session['playing'],'song-pause':session['playing']}
      return handler.send(200,{'online':True,'result':'Playing' if session['playing'] else 'Paused','controls':controls,'pending':False})
   if action in ('song-play','song-pause','intro-play','intro-pause','intro-stop'):
    if not online:raise ValueError('Open Band Leader on the show PC first')
    if st['command']:raise ValueError('Wait for the previous transport request')
    entry=None
    if action.startswith('song-'):
     from contextlib import closing
     with closing(connect()) as db:
      current=db.execute("SELECT id,song FROM entries WHERE status='performing' AND show_id=(SELECT id FROM shows WHERE active=1) LIMIT 1").fetchone()
     if not current or current[0]!=data.get('entry'):raise ValueError('MC performer changed')
     entry=current[0]
     if action=='song-play':
      stamp,flow=st.get('flow_sample') or (0,None)
      controls=flow.get('controls',{}) if anchor_valid(flow,now-stamp,online) else {}
      if controls.get('stageEntry')!=entry or controls.get('stageSong')!=current[1] or not controls.get('song-play'):
       raise ValueError('Wait for PC Band Leader to finish preparing the on-stage song')
    st.update(command=dict(token=uuid.uuid4().hex,action=action,entry=entry,created=now),result=action.replace('-',' ').capitalize()+' requested')
    wake_show_clients()
   elif action!='status':raise ValueError('Unknown transport action')
   stamp,flow=st.get('flow_sample') or (0,None)
   controls=flow.get('controls',{}) if anchor_valid(flow,now-stamp,online) else {}
   return handler.send(200,{'online':online,'result':st['result'],'controls':controls,'pending':bool(st['command'] and online)})
 except (TypeError,ValueError,KeyError,AttributeError,OSError,RuntimeError) as e:return handler.send(400,{'error':str(e)})


def project_sq_routes(tracks, channels):
    destinations = {}
    used = set()
    for channel in channels:
        port = channel['usb']
        if type(port) is not int or not 0 <= port <= 32 or port and port in used:
            raise ValueError('Choose a unique SQ USB output for each routed channel')
        if port:
            destinations[channel['id']] = port
            used.add(port)
    routed = []
    for track in tracks:
        ports = sorted({destinations[key] for key in track.get('output_ids', []) if key in destinations})
        if ports:
            routed.append({**track,'outputs':ports})
    if not routed:
        raise ValueError('In Song Manager, assign a stem to a channel with an SQ USB output.')
    return routed, max(used)

def live_mask(tracks, muted):
    if not isinstance(muted,list) or len(muted)>32 or any(type(i) is not int or not 0<=i<len(tracks) for i in muted):
        raise ValueError('Invalid playback channel selection')
    return [{**t,'volume':0} if i in muted else t for i,t in enumerate(tracks)]

def operator_team_chat(handler, write=False):
    from contextlib import closing
    import json
    import uuid
    from urllib.parse import urlsplit
    if getattr(handler,'pad_role',None)!='musician' and (handler.guest_host() or not handler.mc_authorized()):
        return handler.send(403, {'error': 'MC sign-in required'})
    entry = None
    if write:
        origin = urlsplit(handler.headers.get('Origin', ''))
        if origin.netloc.lower() != handler.headers.get('Host', '').lower() or origin.scheme not in ('http', 'https'):
            return handler.send(403, {'error': 'Use the Bandaoke operator page'})
        try:
            size = int(handler.headers.get('Content-Length', 0))
            if not 0 < size <= 4096: raise ValueError()
            data = json.loads(handler.rfile.read(size))
            name, message = data['sender'].strip(), data['text'].strip()
            if not (0 < len(name) <= 32 and 0 < len(message) <= 240): raise ValueError()
            entry = (str(uuid.UUID(data['token'])), name, message, int(data.get('problem') is True))
        except (ValueError, KeyError, AttributeError, TypeError):
            return handler.send(400, {'error': 'Invalid chat message'})
    with LOCK, closing(connect()) as db, db:
        generation=runtime_v53.chat_generation(db)
        db.execute('CREATE TABLE IF NOT EXISTS operator_team_messages(id INTEGER PRIMARY KEY, token TEXT UNIQUE NOT NULL, sender TEXT NOT NULL, message TEXT NOT NULL, problem INTEGER NOT NULL)')
        if entry:
            if data.get('generation') != generation:
                return handler.send(409, {'error': 'Chat was cleared. Refresh and send again.'})
            db.execute('BEGIN IMMEDIATE')
            if data.get('toggle_problem') is True:
                old=db.execute('SELECT message FROM operator_team_messages WHERE problem=1 ORDER BY id DESC LIMIT 1').fetchone()
                active=old and old[0]!='Problem cleared'
                entry=(entry[0],entry[1],'Problem cleared' if active else 'Assistance needed',1)
            db.execute('INSERT OR IGNORE INTO operator_team_messages(token,sender,message,problem) VALUES (?,?,?,?)', entry)
        latest=db.execute('SELECT message FROM operator_team_messages WHERE problem=1 ORDER BY id DESC LIMIT 1').fetchone()
        rows = db.execute('SELECT id,sender,message,problem FROM operator_team_messages ORDER BY id DESC LIMIT 100').fetchall()
    return handler.send(200, {'generation':generation,'problem_active':bool(latest and latest[0]!='Problem cleared'),'messages':[{'id':r[0], 'sender':r[1], 'text':r[2], 'problem':bool(r[3])} for r in reversed(rows)]})

import player_console

def sync_player_show(token, report):
 with SHOW_REMOTE_LOCK:
  if not player_console.active(token):
   return {'owner':False}
  st=SHOW_REMOTE
  owner=str(uuid.UUID(token))
  now=time.monotonic()
  if st['owner']!=owner:
   st.update(owner=owner,command=None,flow_sample=None,result='')
  st['seen']=now
  cmd=st.get('command')
  if cmd and report.get('ack')==cmd['token']:
   st.update(command=None,result=str(report.get('result',''))[:160])
  elif cmd and now-cmd['created']>12 and report.get('executing')!=cmd['token']:
   st.update(command=None,result='Transport request expired')
  return {'owner':True,'command':st['command'],'resync':not st.get('flow_sample')}

player_console.show_sync=sync_player_show

import bandaoke_show_pc

# BANDAOKE_SUPERVISOR_INTEGRATION_V1
import bandaoke_supervisor_bridge

class Handler(BaseHTTPRequestHandler):
 def handle(self):
  try:
   return super().handle()
  except (BrokenPipeError,ConnectionResetError,ConnectionAbortedError):
   return

 def send(self,code,obj):
  raw=json.dumps(obj,ensure_ascii=False).encode('utf8');self.send_response(code);self.send_header('Content-Type','application/json; charset=utf-8');self.send_header('Cache-Control','no-store');self.send_header('Content-Length',str(len(raw)));self.end_headers();self.wfile.write(raw)
 def do_GET(self):
  if bandaoke_supervisor_bridge.matches(self.path):
   return bandaoke_supervisor_bridge.serve(self, ROOT, globals())
  if bandaoke_show_pc.matches(self.path):
   return bandaoke_show_pc.serve(self, ROOT, lambda: bandaoke_show_pc.playback_warning(connect, globals().get('TRANSPORT_TELEMETRY', {})))
  if self.path.partition('?')[0]=='/api/settings/software-versions':
   return bv_recovery.handle(self,ROOT)
  if self.path.partition('?')[0]=='/api/settings/sq-aux2':
   return pad_access.aux2_settings(self,DATA)
  if player_console.handle(self, SONG_STORAGE):return
  if self.path.partition('?')[0]=='/api/operator/events':
   return stream_operator_events(self,parse_qs(urlsplit(self.path).query))
  if self.path.partition('?')[0]=='/api/obs/auto-scenes':
   if self.guest_host() or not self.mc_authorized():return self.send(403,{'error':'MC login required'})
   with connect() as db:value=setting(db,'auto_obs_scenes','no')
   return self.send(200,{'enabled':None if value=='' else value=='yes'})
  if self.path.partition('?')[0]=='/api/operator/team-chat': return operator_team_chat(self,False)
  path=urlsplit(self.path).path
  if path.startswith('/api/song-assignments/') or path in ('/song-assignments','/static/song_assignments.html','/static/song_assignments.js'):
   return self.song_assignment_request(path)
  if path in ('/api/info/photos','/api/info/photos/file'):
   if self.guest_host() or not self.mc_authorized():return self.send(403,{'error':'MC login required'})
   roots=[DATA/'Pictures',DATA/'pictures']
   folder=next((item.resolve() for item in roots if item.is_dir()),roots[0].resolve())
   allowed={'.jpg','.jpeg','.png','.webp','.gif'}
   if path=='/api/info/photos':
    photos=[]
    if folder.is_dir():
     for item in sorted(folder.rglob('*'),key=lambda x:str(x).casefold()):
      try:
       rel=item.relative_to(folder)
       if item.is_file() and item.resolve().is_relative_to(folder) and item.suffix.lower() in allowed and item.stat().st_size<=20*1024*1024:
        photos.append({'name':rel.as_posix()})
        if len(photos)>=500:break
      except (OSError,ValueError):continue
    return self.send(200,{'photos':photos})
   rel=parse_qs(urlsplit(self.path).query).get('name',[''])[0]
   candidate=(folder/rel).resolve()
   if not rel or not candidate.is_relative_to(folder) or candidate.suffix.lower() not in allowed or not candidate.is_file():return self.send(404,{'error':'Picture not found'})
   try:size=candidate.stat().st_size
   except OSError:return self.send(404,{'error':'Picture not found'})
   if size>20*1024*1024:return self.send(413,{'error':'Picture exceeds 20 MB'})
   self.send_response(200);self.send_header('Content-Type',mimetypes.guess_type(candidate.name)[0] or 'application/octet-stream');self.send_header('Content-Length',str(size));self.send_header('Cache-Control','no-store');self.end_headers()
   with candidate.open('rb') as source:shutil.copyfileobj(source,self.wfile)
   return
  if path=='/api/operator/pad-links':
   if self.guest_host() or not self.mc_authorized():return self.send(403,{'error':'Operator login required'})
   return self.send(200,pad_access.links(self))
  if path=='/api/operator/musician-song':
   if getattr(self,'pad_role',None)!='musician' and (self.guest_host() or not self.mc_authorized()):return self.send(403,{'error':'Operator login required'})
   with SHOW_REMOTE_LOCK:
    sample=SHOW_REMOTE.get('flow_sample')
    sid=sample[1].get('song') if sample and anchor_valid(sample[1],time.monotonic()-sample[0],time.monotonic()-SHOW_REMOTE['seen']<12) else None
   requested=parse_qs(urlsplit(self.path).query).get('id',[None])[0]
   if not sid or sid!=requested:return self.send(409,{'error':'The active song changed'})
   wave=MUSICIAN_WAVE.get(sid)
   if 'wave' in parse_qs(urlsplit(self.path).query):return self.send(200,{'wave':wave})
   try:song=SONG_STORAGE.get(sid)
   except (ValueError,OSError):return self.send(404,{'error':'Active song is unavailable'})
   return self.send(200,{'song':{k:song[k] for k in ('id','title','artist','name','duration','revision','project','preparation','details','source_to_stems_semitones','bars','lyrics','chords','notes','meters','key_changes','tempo','default_capo','sync_offsets') if k in song},'wave':wave})
  if path=='/api/operator/guest-links':
   if self.guest_host() or not self.mc_authorized():return self.send(403,{'error':'MC login required'})
   addresses=set()
   if self.local_admin():
    try:
     for address in socket.gethostbyname_ex(socket.gethostname())[2]:
      parsed=ipaddress.ip_address(address)
      if parsed.is_private and not (parsed.is_loopback or parsed.is_link_local):
       addresses.add(address)
    except OSError:pass
   return self.send(200,{'urls':[f'http://{ip}:{self.server.server_port}/guest' for ip in sorted(addresses)]})
  if path in ('/api/operator/direct-output','/api/operator/global-outputs'):
   if self.guest_host() or not self.mc_authorized():return self.send(403,{'error':'MC login required'})
   with connect() as db:
    if path.endswith('global-outputs'):return self.send(200,global_outputs.library_bank(db,SONG_STORAGE))
    return self.send(200,direct_output_config(db))
  if path in ('/api/operator/intro-media','/api/operator/intro-media/file'):
   from contextlib import closing
   if self.guest_host() or not self.mc_authorized():return self.send(403,{'error':'MC login required'})
   with closing(connect()) as db:
    if path.endswith('/file'):
     identity=parse_qs(urlsplit(self.path).query).get('id',[''])[0]
     return intro_media.send_file(self,db,DB.parent/'intro_media',identity)
    if parse_qs(urlsplit(self.path).query).get('defaults')==['1']:
     return self.send(200,{'default_channel':intro_media.default_intro_channel95(db)})
    return self.send(200,intro_media.playlist(db))
  if path=='/api/song-output/state':
   if self.guest_host() or not self.mc_authorized():return self.send(403,{'error':'MC login required'})
   sample=self.live_output()
   with connect() as db:code=setting(db,'show_code','')
   return self.send(200,{'output':sample,'show_code':code})
  if path.startswith('/api/song-packages'):
   if self.guest_host() or not self.mc_authorized():return self.send(403,{'error':'MC login required'})
   if not self.local_admin() and not (path=='/api/song-packages/file' and self.is_live_video()):
    return self.send(403,{'error':'Local MC authorization required'})
   try:
    q=parse_qs(urlsplit(self.path).query)
    if path=='/api/song-packages':return self.send(200,{'songs':SONG_STORAGE.list()})
    if path=='/api/song-packages/song':return self.send(200,song_with_global_outputs(SONG_STORAGE.get(q['id'][0])))
    if path=='/api/song-packages/file':
     sid=SONG_STORAGE._id(q['id'][0]); rel=q['path'][0]
     parts=Path(rel).parts
     if len(parts)!=2 or parts[0] not in ('audio','video','music','other') or parts[1] in ('','.','..') or '/' in parts[1] or '\\' in parts[1]:raise ValueError('Invalid media path')
     song=SONG_STORAGE.get(sid)
     record=next((x for x in song.get('files',[]) if x['path']==rel),None)
     if not record:raise ValueError('Media not found')
     file=SONG_STORAGE.songs/sid/rel
     if not file.is_file():raise ValueError('Media missing from disk')
     output_video=rel.startswith('video/') and q.get('output')==['1']
     if output_video:
      if q.get('v') and record.get('sha256')!=q['v'][0]:
       return self.send(409,{'error':'Karaoke video has changed. Reload the song in Band Leader.'})
      preparing=q.get('prepare')==['1']
      if preparing and not self.local_admin():
       return self.send(403,{'error':'Local Song Manager access required to prepare video'})
      try:file=output_video_file(file,prepare=preparing)
      except (OSError,RuntimeError,ValueError,subprocess.TimeoutExpired) as exc:
       return self.send(503,{'error':str(exc)})
      if file is None:
       return self.send(409,{'error':'Karaoke video is not ready. Open the song in Song Manager to prepare it before the show.'})
      if preparing or q.get('check')==['1']:return self.send(200,{'ready':True})
     if rel.startswith('video/') and self.headers.get('Range'):
      import re as range_re
      size=file.stat().st_size
      m=range_re.fullmatch(r'bytes=(\d*)-(\d*)',self.headers['Range'].strip())
      start,end=0,-1
      if m and (m[1] or m[2]) and max(len(m[1]),len(m[2]))<20:
       if m[1]:
        start=int(m[1]);end=min(size-1,int(m[2])) if m[2] else size-1
       else:
        start=max(0,size-int(m[2]));end=size-1
      if not 0<=start<=end<size:
       self.send_response(416);self.send_header('Content-Range',f'bytes */{size}');self.end_headers();return
      self.send_response(206);self.send_header('Accept-Ranges','bytes');self.send_header('Content-Range',f'bytes {start}-{end}/{size}');self.send_header('Content-Length',str(end-start+1));self.send_header('Content-Type','video/mp4' if output_video else mimetypes.guess_type(file.name)[0] or 'application/octet-stream');self.end_headers()
      with file.open('rb') as stream:
       stream.seek(start);remaining=end-start+1
       while remaining:
        block=stream.read(min(remaining,1024*1024))
        if not block:break
        self.wfile.write(block);remaining-=len(block)
      return
     self.send_response(200)
     self.send_header('Content-Type','video/mp4' if output_video else 'application/octet-stream')
     if output_video:self.send_header('Accept-Ranges','bytes')
     self.send_header('Content-Length',str(file.stat().st_size));self.send_header('Cache-Control','no-store');self.end_headers()
     with file.open('rb') as src:shutil.copyfileobj(src,self.wfile,1024*1024)
     return

    if path=='/api/song-packages/export':
     sid=q.get('id',[None])[0]
     # Resolve the download name BEFORE streaming the ZIP. If a song title
     # cannot be read, preserve the original ID-based download behaviour.
     export_name='Bandaoke_All_Songs.zip'
     if sid:
      safe_title='Song'
      try:
       meta=SONG_STORAGE.get(sid)
       safe_title=__import__('re').sub(r'[^A-Za-z0-9 _-]+','',str(meta.get('title') or '')).strip().replace(' ','_')[:80] or 'Song'
      except (OSError,KeyError,ValueError,TypeError):
       pass
      export_name=f'Bandaoke_{safe_title}_{sid}.zip'
     with SONG_STORAGE.export(sid) as archive:
      archive.seek(0,2);length=archive.tell();archive.seek(0)
      self.send_response(200);self.send_header('Content-Type','application/zip');self.send_header('Content-Disposition',f'attachment; filename="{export_name}"');self.send_header('Content-Length',str(length));self.send_header('Cache-Control','no-store');self.end_headers()
      shutil.copyfileobj(archive,self.wfile,1024*1024)
     return
   except (ValueError,KeyError,zipfile.BadZipFile) as exc:return self.send(400,{'error':str(exc)})
  if path in ('/api/band-leader/mix','/api/band-leader/mix/audio'):
   if self.guest_host() or not self.mc_authorized() or not self.local_admin():return self.send(403,{'error':'Local MC authorization required'})
   try:
    query=parse_qs(urlsplit(self.path).query)
    sid=SONG_STORAGE._id(query['id'][0]);song=SONG_STORAGE.get(sid)
    ffmpeg=band_leader_ffmpeg()
    if not ffmpeg:raise ValueError('FFmpeg is required for aligned preview and waveform')
    key=int(query.get('key',['0'])[0])
    if not -6<=key<=6:raise ValueError('Key outside ±6 semitones')
    rate=round(float(query.get('rate',['1'])[0]),9)
    if not .5<=rate<=2:raise ValueError('Invalid preview tempo ratio')
    tracks=band_leader_mix.project_audio(song,SONG_STORAGE.songs/sid)
    with band_leader_mix.LOCK:
     mix=band_leader_mix.get_mix(ffmpeg,tracks)
     MUSICIAN_WAVE.clear()
     MUSICIAN_WAVE[sid]={'peaks':mix.peaks,'origin':mix.origin,'duration':mix.duration,'bucket':band_leader_mix.PEAK_STEP/band_leader_mix.RATE}
     if path.endswith('/audio'):
      if query.get('signature',[None])[0]!=mix.signature:return self.send(409,{'error':'Song audio changed. Reload the song.'})
      stream=(band_leader_mix.headphone_stem(ffmpeg,mix,tracks,int(query["stem"][0]),key,rate).open("rb")
              if "stem" in query else band_leader_mix.open_audio(ffmpeg,mix,key,rate))
    if path.endswith('/audio'):
     with stream:
      self.send_response(200);self.send_header('Content-Type','audio/flac')
      self.send_header('Content-Length',str(os.fstat(stream.fileno()).st_size))
      self.send_header('Cache-Control','no-store');self.end_headers();shutil.copyfileobj(stream,self.wfile)
     return
    return self.send(200,{'signature':mix.signature,'duration':mix.duration,'origin':mix.origin,'peaks':mix.peaks,'bucket':band_leader_mix.PEAK_STEP/band_leader_mix.RATE,'has_click':mix.has_click})
   except (ValueError,KeyError,TypeError,subprocess.TimeoutExpired) as exc:return self.send(400,{'error':str(exc)})
   except (BrokenPipeError,ConnectionResetError):return
   except OSError:return self.send(503,{'error':'Could not access the song mix'})
  if path=='/api/band-leader/native':
   if self.guest_host() or not self.mc_authorized() or not self.local_admin():return self.send(403,{'error':'Local MC authorization required'})
   try:
    query=parse_qs(urlsplit(self.path).query)
    if query.get('attach')==['1']:
     return self.send(200,native_audio_bridge.session_status())
    return self.send(200,native_audio_bridge.request(owner=native_audio_bridge.SERVER_OWNER))
   except (ValueError,RuntimeError,OSError) as exc:return self.send(503,{'error':str(exc)})
  if path=='/api/band-leader/settings':
    if self.guest_host() or not self.mc_authorized() or not self.local_admin():return self.send(403,{'error':'Local MC authorization required'})
    try:
     sid=SONG_STORAGE._id(parse_qs(urlsplit(self.path).query)['id'][0]);SONG_STORAGE.get(sid)
     with connect() as c:record=c.execute('SELECT bpm,key_semitones FROM song_performance_settings WHERE song_id=?',(sid,)).fetchone()
     return self.send(200,{'song_id':sid,'settings':dict(record) if record else None})
    except (ValueError,KeyError,TypeError) as exc:return self.send(400,{'error':str(exc)})
  if path=='/api/performance/state':
   # Read-only; clients cannot pretend to be an audio engine.
   if self.guest_host() or not self.mc_authorized():return self.send(403,{'error':'MC login required'})
   with SHOW_COORDINATOR_LOCK:
    state=SHOW_COORDINATOR.flow_snapshot(parse_qs(urlsplit(self.path).query).get('musician_id',[None])[0])
   age=None if TRANSPORT_TELEMETRY['received_monotonic'] is None else round(time.monotonic()-TRANSPORT_TELEMETRY['received_monotonic'],2)
   state['transport_bridge']={'fresh':age is not None and age<2,'age_seconds':age,'position_ms':TRANSPORT_TELEMETRY['position_ms'],'playing':TRANSPORT_TELEMETRY['playing'],'clock_source':'browser-webaudio','verified_audio_sync':False}
   state['audio_engine_connected']=False
   state['realtime_pitch_shift_available']=False
   state['audio_sync_verified']=False
   return self.send(200,state)
  if path.startswith('/api/song-manager/frames/'):return self.song_frame_get(path)
  if self.guest_host() and not getattr(self,'pad_role',None) and path not in ('/','/guest','/api/songs','/api/lineup','/api/crowd/status','/api/guest/requests','/api/action','/api/push/config','/push-sw.js','/manifest.webmanifest','/static/push-sw.js','/static/guest.html','/static/style.css','/static/common.js','/static/catalog.js','/static/apple-touch-icon.png','/static/icon-192.png','/static/icon-512.png'):
   return self.send(404,{'error':'Not found'})
  if path=='/api/routing/status':
   if not self.mc_authorized():return self.send(403,{'error':'MC login required'})
   try:return self.send(200,routing_call())
   except ValueError as exc:return self.send(503,{'error':str(exc)})
  if path=='/api/push/config':return self.send(200,push_public_config())
  if path=='/api/push/diagnostics':
   if not self.local_admin():return self.send(403,{'error':'Local PC only'})
   return self.send(200,push_diagnostics())
  if path=='/api/state':
   if not self.mc_authorized():return self.send(401,{'error':'MC login required'})
   return self.send(200,snapshot())
  if path=='/api/shows':
   if not self.mc_authorized():return self.send(401,{'error':'MC login required'})
   return self.send(200,show_list())
  if path=='/api/shows/detail':
   if not self.mc_authorized():return self.send(401,{'error':'MC login required'})
   try:return self.send(200,show_detail(int(parse_qs(urlsplit(self.path).query).get('id',['0'])[0])))
   except (ValueError,TypeError) as exc:return self.send(400,{'error':str(exc)})
  if path=='/api/stage/status':
   if not self.mc_authorized():return self.send(403,{'error':'MC login required'})
   return self.send(200,stage_publisher_status())
  if path=='/api/obs/config':
   if not self.mc_authorized():return self.send(403,{'error':'MC login required'})
   cfg=obs_config()
   return self.send(200,{'host':cfg['host'],'port':cfg['port'],'password_set':bool(cfg['password'])})
  if path=='/api/obs/preview':
   if not self.mc_authorized():return self.send(403,{'error':'MC login required'})
   scene=parse_qs(urlsplit(self.path).query).get('scene',[''])[0]
   try:
    raw=obs_scene_screenshot(scene)
    self.send_response(200)
    self.send_header('Content-Type','image/png')
    self.send_header('Cache-Control','no-store')
    self.send_header('Content-Length',str(len(raw)))
    self.end_headers()
    self.wfile.write(raw)
    return
   except ValueError as exc:return self.send(400,{'error':str(exc)})
   except Exception as exc:return self.send(503,{'error':str(exc)})
  if path=='/api/stage/stream':
   if not self.mc_authorized():return self.send(403,{'error':'MC login required'})
   return self.stage_stream()
  if path=='/api/obs/program-frame':
   if not self.mc_authorized():return self.send(403,{'error':'MC login required'})
   try:
    current=obs_request()['scene']
    raw=obs_scene_screenshot(current)
    self.send_response(200)
    self.send_header('Content-Type','image/png')
    self.send_header('Cache-Control','no-store')
    self.send_header('X-OBS-Program-Scene',current)
    self.send_header('Content-Length',str(len(raw)))
    self.end_headers();self.wfile.write(raw);return
   except Exception as exc:return self.send(503,{'error':str(exc)})
  if path=='/api/obs/status':
   if not self.mc_authorized():return self.send(403,{'error':'MC login required'})
   try:return self.send(200,obs_request())
   except Exception as exc:return self.send(503,{'connected':False,'error':str(exc)})
  if path=='/api/mc/status':
   with connect() as c:configured=bool(setting(c,'mc_password_hash'))
   return self.send(200,{'authenticated':self.mc_authorized(),'configured':configured,'local_admin':self.local_admin()})
  if path=='/api/settings/kiosk-password':
   forwarded = any(self.headers.get(name) for name in ('Forwarded', 'X-Forwarded-For', 'X-Forwarded-Host', 'CF-Connecting-IP'))
   local_settings = self.local_admin() and not forwarded
   if not local_settings and not mc_session(self.headers.get('Cookie','')):return self.send(403,{'error':'MC login required'})
   with connect() as c: encrypted=setting(c,'kiosk_password_encrypted')
   if not encrypted:return self.send(404,{'error':'Existing password cannot be recovered. Set a new kiosk password once to enable viewing it later.'})
   try:return self.send(200,{'password':kiosk_password_decrypt(encrypted)})
   except Exception:return self.send(500,{'error':'Password recovery key unavailable'})
  if path=='/api/settings':
   if not self.local_admin() and not self.mc_authorized():return self.send(401,{'error':'MC login required'})
   with connect() as c:return self.send(200,{'max_requests':int(setting(c,'max_requests','2')),'kiosk_password_set':bool(setting(c,'kiosk_password_hash')),'kiosk_password_revealable':bool(setting(c,'kiosk_password_encrypted')),'max_song_plays':int(setting(c,'max_song_plays','2')),'kiosk_locked':setting(c,'kiosk_locked','0')=='1','crowd_requests_open':setting(c,'kiosk_locked','0')!='1','show_code':setting(c,'show_code','')})
  if path=='/api/guest/requests':
   token=parse_qs(urlsplit(self.path).query).get('guest_token',[''])[0][:100]
   if len(token)<16:return self.send(200,{'requests':[]})
   with connect() as c:
    sid=current_show(c)
    # Show the latest attempt for each song; earlier declined attempts remain in the audit history.
    items=rows(c,"""SELECT id AS history_id,singer,song,status,updated,mc_message FROM (
      SELECT singer,song,status,updated,mc_message,id,
      ROW_NUMBER() OVER (PARTITION BY LOWER(TRIM(song)) ORDER BY id DESC) AS attempt_rank
      FROM guest_request_history WHERE show_id=? AND guest_token=?
    ) AS ranked WHERE attempt_rank=1 OR EXISTS(SELECT 1 FROM guest_messages m WHERE m.history_id=ranked.id) ORDER BY id DESC""",(sid,token))
    threads=guest_conversations.threads(c,sid,token)
    for item in items:item['messages']=threads.get(item['history_id'],[])
   return self.send(200,{'requests':items})
  if path=='/api/crowd/status':
   with connect() as c:open_now=setting(c,'kiosk_locked','0')!='1'
   return self.send(200,{'crowd_requests_open':open_now})
  if path=='/api/kiosk/status':
   with connect() as c:return self.send(200,{'authenticated':kiosk_session(self.headers.get('Cookie','')),'locked':setting(c,'kiosk_locked','0')=='1','max_requests':int(setting(c,'max_requests','2'))})
  if path=='/api/lineup':
   with connect() as c:
    sid=current_show(c)
    result={'performing':rows(c,"SELECT id,singer,song FROM entries WHERE show_id=? AND status='performing' ORDER BY id LIMIT 1",(sid,)),'waiting':rows(c,"SELECT id,singer,song FROM entries WHERE show_id=? AND status='waiting' ORDER BY position,id LIMIT 5",(sid,))}
    # Keep the code on local OBS/output; never expose it on the public guest hostname.
    if not self.guest_host() and not getattr(self,'pad_role',None):result['show_code']=setting(c,'show_code','')
    return self.send(200,result)
  if path=='/api/songs':
   q=parse_qs(urlsplit(self.path).query).get('q',[''])[0][:100]
   filters=parse_qs(urlsplit(self.path).query)
   clauses=['title LIKE ?','active=1'];args=['%'+q+'%']
   for col in ('genre','decade','vocal','difficulty'):
    value=filters.get(col,[''])[0][:80]
    if value:clauses.append(col+'=?');args.append(value)
   with connect() as c: result=rows(c,'SELECT title,genre,decade,vocal,difficulty FROM songs WHERE '+' AND '.join(clauses)+' ORDER BY title LIMIT 500',args)
   return self.send(200,result)
  if path=='/api/library':
   if not self.local_admin() and (self.guest_host() or getattr(self,'pad_role',None) or not self.mc_authorized()):
    return self.send(403,{'error':'Operator login required'})
   with connect() as c:return self.send(200,rows(c,'SELECT id,title,genre,decade,vocal,difficulty,active FROM songs ORDER BY title'))
  if path=='/api/library/export':
   if not self.local_admin():return self.send(403,{'error':'Admin only'})
   with connect() as c:records=rows(c,'SELECT title,genre,decade,vocal,difficulty FROM songs WHERE active=1 ORDER BY title')
   buf=io.StringIO();w=csv.DictWriter(buf,fieldnames=['title','genre','decade','vocal','difficulty']);w.writeheader();w.writerows(records)
   raw=('\ufeff'+buf.getvalue()).encode('utf-8');self.send_response(200);self.send_header('Content-Type','text/csv; charset=utf-8');self.send_header('Content-Disposition','attachment; filename="Bandaoke_Public_Song_List.csv"');self.send_header('Content-Length',str(len(raw)));self.end_headers();self.wfile.write(raw);return
  if path.rstrip('/').lower()=='/mc' and self.mc_authorized() and not self.guest_host():path='/workspace/mc'
  if path.rstrip('/').lower() in ('/mc','/static/mc.html') or (path=='/' and not self.guest_host()):
   self.send_response(302)
   self.send_header('Location','/workspace#mc')
   self.send_header('Cache-Control','no-store')
   self.end_headers()
   return
  if path in ('/static/musician_new.html','/workspace','/static/workspace.html','/song-storage','/live-song-bridge','/band-leader','/musician','/song-import','/prototype','/static/prototype.html','/workspace/mc','/song-output','/static/song_output.html','/direct-output','/direct-info','/static/direct_output.html','/static/direct_info.html','/stage-output','/static/stage-output.html') and not self.mc_authorized() and not (path=='/static/musician_new.html' and getattr(self,'pad_role',None)=='musician'):self.send_response(302);self.send_header('Location','/mc-login');self.end_headers();return
  if path=='/mc-login' and self.local_admin() and self.mc_authorized():
   self.send_response(302);self.send_header('Location','/workspace#mc');self.end_headers();return
  if path in ('/mc-setup','/static/mc-setup.html') and not self.local_admin():self.send_error(403,'MC setup requires localhost on host PC');return
  if path=='/kiosk' and not kiosk_session(self.headers.get('Cookie','')):self.send_response(302);self.send_header('Location','/kiosk-login');self.end_headers();return
  if path in ('/mc-recovery','/static/mc-recovery.html') and not self.local_admin():return self.send(403,{'error':'Recovery only available on the host PC'})
  if path in ('/settings','/static/settings.html') and not self.local_admin() and not self.mc_authorized():self.send_response(302);self.send_header('Location','/mc-login');self.end_headers();return
  # V83 remote consoles
  if path in ('/library','/static/library.html') and not self.local_admin():
   if self.guest_host() or getattr(self,'pad_role',None) or not self.mc_authorized():
    return self.send(403,{'error':'Operator login required'})
   return player_console.html(self,(ROOT/'static/library83.html').read_bytes())
  if path=='/static/musician_new.html':path='/static/band_leader_new.html'
  if path=='/workspace':path='/static/workspace.html'
  if path=='/song-storage':path='/static/song-storage.html'
  if path in ('/band-leader','/static/band-leader.html','/musician'):
   tab='musician-new' if path=='/musician' else 'band-leader-new'
   self.send_response(302);self.send_header('Location','/workspace#'+tab);self.end_headers();return
  if path=='/live-song-bridge':path='/static/live_song_bridge.html'
  if path in ('/song-import','/prototype','/static/prototype.html'):
   self.send_response(302)
   self.send_header('Location','/workspace#song-import')
   self.send_header('Cache-Control','no-store')
   self.end_headers()
   return
  if path=='/workspace/mc':path='/static/mc.html'
  if path=='/song-output':path='/static/song_output.html'
  if path=='/direct-output':path='/static/direct_output.html'
  if path=='/direct-info':path='/static/direct_info.html'
  if path=='/':path='/guest'
  if path in ('/mc-login','/mc-setup','/mc-recovery','/guest','/output','/stage-output','/library','/kiosk','/kiosk-login','/settings'):path='/static/'+path[1:]+'.html'
  if path=='/push-sw.js':path='/static/push-sw.js'
  if path=='/manifest.webmanifest':path='/static/manifest.webmanifest'
  if path=='/static/song_multitrack.html' and not (ROOT/'static/song_multitrack.html').is_file():
   path='/static/Song_Multitrack.html'
  file=(ROOT/path.lstrip('/')).resolve()
  if not file.is_relative_to(ROOT/'static') or not file.is_file():self.send_error(404);return
  if file.name.lower()=='band_leader_new.html' and getattr(self,'pad_role',None)!='musician' and (self.guest_host() or not self.mc_authorized()):
   return self.send(403,{'error':'Operator login required'})
  if file.name.lower()=='band_leader_new.html' and urlsplit(self.path).path!='/static/musician_new.html' and 'musician-pad' not in parse_qs(urlsplit(self.path).query,keep_blank_values=True):
   if self.guest_host() or not self.mc_authorized():return self.send(403,{'error':'Operator login required'})
   return player_console.html(self,(ROOT/'static/console79.html').read_bytes())
  raw=file.read_bytes()
  if file.name.lower()=='workspace.html' and self.mc_authorized() and not self.guest_host():
   raw=raw.replace(b'</body>', b'<script src="/static/sq_workspace.js"></script></body>')
  if file.name.lower()=='band_leader_new.html':
   request=urlsplit(self.path)
   if getattr(self,'pad_role',None)=='musician' or request.path=='/static/musician_new.html' or 'musician-pad' in parse_qs(request.query,keep_blank_values=True):
    import musician_page_v86
    if musician_page_v86.legacy(request,self.headers.get('User-Agent','')):
     raw=(ROOT/'static/musician_legacy.html').read_bytes()
    else:
     raw=musician_page_v86.render(raw)
  if file.name.lower()=='settings.html' and self.mc_authorized() and not self.guest_host():
   raw=raw.replace(b'</body>',b'<script src="/static/settings83.js"></script></body>',1) if b'</body>' in raw else raw+b'<script src="/static/settings83.js"></script>'

  if file.name.lower()=='settings.html' and self.local_admin() and self.mc_authorized() and not self.guest_host():
   panel=(ROOT/'versions-panel.html').read_bytes()
   raw=raw.replace(b'</main>',panel+b'</main>',1) if b'</main>' in raw else raw+panel
   raw=raw.replace(b'</main>',pad_access.MY_MIX_SETTINGS+b'</main>',1)
  if file.name.lower() in ('workspace.html','settings.html') and self.local_admin() and self.mc_authorized() and not self.guest_host():
   raw=raw.replace(b'</body>',b'<script src="/static/workspace79.js"></script></body>')
  if getattr(self,'pad_role',None)=='musician' and file.name=='band_leader_new.html':
   raw=re.sub(br'<script\b[^>]*src="[^"]*/(?:operator_workspace_tabs_v7|leader_show)\.js[^"]*"[^>]*>\s*</script>',b'',raw)
   raw=raw.replace(b'data-role="leader"',b'data-role="musician"')
   if b'/static/operator_stream_v70.js' not in raw:
    head=re.search(br'<head(?:\s[^>]*)?>',raw,re.I)
    if head:raw=raw[:head.end()]+b'<script src="/static/operator_stream_v70.js"></script>'+raw[head.end():]
  if file.name.lower() in ('mc.html','workspace.html','song_output.html','band_leader_new.html','direct_output.html'):
   head=re.search(br'<head(?:\s[^>]*)?>',raw,re.I)
   if head and b'/static/operator_stream_v70.js' not in raw and not self.guest_host() and self.mc_authorized():
    raw=raw[:head.end()]+b'<script src="/static/operator_stream_v70.js"></script>'+raw[head.end():]
  self.send_response(200);self.send_header('Cache-Control','no-store');self.send_header('Content-Type',('application/manifest+json' if path.endswith('.webmanifest') else 'text/javascript' if path.endswith('.js') else mimetypes.guess_type(str(file))[0] or 'application/octet-stream'));self.send_header('Content-Length',str(len(raw)));self.end_headers();self.wfile.write(raw)
 def live_output(self):
  with SHOW_REMOTE_LOCK:
   stamp,flow=SHOW_REMOTE.get('flow_sample') or (0,None)
   age=time.monotonic()-stamp
   output=flow.get('output') if anchor_valid(flow,age,time.monotonic()-SHOW_REMOTE['seen']<12) else None
   return {'view':output,'age':age} if output else None
 def is_live_video(self):
  sample=self.live_output()
  if not sample:return False
  requested=urlsplit(self.path)
  published=urlsplit(sample['view'].get('url') or '')
  query=parse_qs(requested.query)
  return (requested.path==published.path and query==parse_qs(published.query)
          and query.get('path',[''])[0].startswith('video/'))
 def stage_stream(self):
  # One FFmpeg capture process per active viewer. Test-only; no guaranteed latency.
  ffmpeg=shutil.which('ffmpeg')
  if not ffmpeg:return self.send(503,{'error':'FFmpeg not found in PATH; see README'})
  if os.name!='nt':return self.send(503,{'error':'OBS Virtual Camera capture currently requires Windows'})
  # Prevent a large number of encoders from exhausting the show PC.
  if not STAGE_STREAM_SLOTS.acquire(blocking=False):return self.send(429,{'error':'Maximum two stage viewers; close another stage tab'})
  proc=None
  try:
   cmd=[ffmpeg,'-hide_banner','-loglevel','error','-nostdin',
        '-f','dshow','-rtbufsize','128M','-i','video=OBS Virtual Camera',
        '-an','-vf','fps=30,scale=1920:1080:flags=fast_bilinear',
        '-c:v','mjpeg','-q:v','5','-f','image2pipe','pipe:1']
   proc=subprocess.Popen(cmd,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,bufsize=0,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
   self.send_response(200)
   self.send_header('Content-Type','multipart/x-mixed-replace; boundary=bandaframe')
   self.send_header('Cache-Control','no-store, no-cache, must-revalidate')
   self.send_header('X-Content-Type-Options','nosniff')
   self.end_headers()
   buffer=bytearray()
   while True:
    block=proc.stdout.read(65536)
    if not block:break
    buffer.extend(block)
    while True:
     start=buffer.find(b'\xff\xd8')
     if start<0:
      buffer.clear();break
     if start:del buffer[:start]
     end=buffer.find(b'\xff\xd9',2)
     if end<0:break
     frame=bytes(buffer[:end+2]);del buffer[:end+2]
     if len(frame)>4_000_000:continue
     self.wfile.write(b'--bandaframe\r\nContent-Type: image/jpeg\r\nContent-Length: '+str(len(frame)).encode('ascii')+b'\r\n\r\n')
     self.wfile.write(frame+b'\r\n')
     self.wfile.flush()
    if len(buffer)>8_000_000:buffer.clear()
  except (BrokenPipeError,ConnectionResetError,ConnectionAbortedError):pass
  except Exception as exc:
   print('Stage stream error:',str(exc))
  finally:
   if proc is not None:
    try:proc.kill();proc.wait(timeout=2)
    except Exception:pass
   STAGE_STREAM_SLOTS.release()
 def guest_host(self):
  return self.headers.get('Host','').split(':')[0].lower() in ('songs.rockstar-experience.com','bandaoke-origin.rockstar-experience.com')
 def guest_identity(self):
  # Identify clients behind the local Cloudflare connector for rate limiting.
  peer=self.client_address[0]
  try:
   if self.guest_host() and ipaddress.ip_address(peer).is_loopback:
    claimed=self.headers.get('CF-Connecting-IP','').strip()
    try:
     addr=ipaddress.ip_address(claimed)
     if addr.is_global:return str(addr)
    except ValueError:pass
  except ValueError:pass
  return peer
 def is_kiosk_locked(self):
  with connect() as c:return setting(c,'kiosk_locked','0')=='1'
 def local_admin(self):
  # A locally running reverse proxy (including cloudflared) also connects from
  # loopback. Require an explicitly local Host as well as a loopback peer.
  # This is defence-in-depth, not a substitute for MC authentication.
  host=self.headers.get('Host','').lower().strip()
  if host not in ('localhost:8765','127.0.0.1:8765','[::1]:8765','localhost','127.0.0.1','[::1]'):return False
  try:return ipaddress.ip_address(self.client_address[0]).is_loopback
  except ValueError:return False
 def mc_authorized(self):
  forwarded=any(k in self.headers for k in ('Forwarded','X-Forwarded-For','X-Forwarded-Host','CF-Connecting-IP','CF-Ray'))
  origin=self.headers.get('Origin')
  if (self.local_admin() and not forwarded and not getattr(self,'pad_role',None)
      and self.headers.get('Sec-Fetch-Site','none') in ('same-origin','none')
      and (not origin or origin.lower()=='http://'+self.headers.get('Host','').lower())):
   return True
  return mc_session(self.headers.get('Cookie',''))
 def extract_video_audio(self):
  # Restricted to the operator on the show PC. Input is never retained.
  if not self.local_admin() or not self.mc_authorized():return self.send(403,{'error':'MC login on localhost required'})
  origin=self.headers.get('Origin','')
  if origin and urlsplit(origin).netloc.lower()!=self.headers.get('Host','').lower():return self.send(403,{'error':'Cross-site request blocked'})
  if self.headers.get('Content-Type','').split(';')[0] not in ('video/mp4','video/webm','video/quicktime','application/octet-stream'):
   return self.send(415,{'error':'Unsupported video upload type'})
  try:size=int(self.headers.get('Content-Length','0'))
  except ValueError:return self.send(400,{'error':'Invalid file size'})
  if size<=0 or size>750*1024*1024:return self.send(413,{'error':'Video must be 750 MB or smaller'})
  ffmpeg=str(STAGE_FFMPEG) if STAGE_FFMPEG.is_file() else shutil.which('ffmpeg')
  if not ffmpeg:return self.send(503,{'error':'FFmpeg not found in Program Files/Bandaoke/FFmpeg/bin or PATH'})
  video_path=None
  try:
   with tempfile.NamedTemporaryFile(prefix='bandaoke_video_',suffix='.mp4',delete=False) as tmp:
    video_path=tmp.name
    remaining=size
    while remaining:
     chunk=self.rfile.read(min(1024*1024,remaining))
     if not chunk:raise ValueError('Incomplete video upload')
     tmp.write(chunk);remaining-=len(chunk)
   # Stereo 48 kHz PCM supports actual playback and accurate waveform rendering.
   cmd=[ffmpeg,'-hide_banner','-loglevel','error','-nostdin','-i',video_path,'-map','0:a:0','-vn','-ac','2','-ar','48000','-c:a','pcm_s16le','-f','s16le','pipe:1']
   result=subprocess.run(cmd,stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=120,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
   if result.returncode or not result.stdout:
    detail=result.stderr.decode('utf-8',errors='replace')[-350:]
    return self.send(422,{'error':'Video audio extraction failed: '+(detail or 'No audio stream found')})
   wav_buf=io.BytesIO()
   with wave.open(wav_buf,'wb') as wav_out:
    wav_out.setnchannels(2);wav_out.setsampwidth(2);wav_out.setframerate(48000);wav_out.writeframes(result.stdout)
   raw=wav_buf.getvalue()
   self.send_response(200);self.send_header('Content-Type','audio/wav');self.send_header('Cache-Control','no-store');self.send_header('Content-Length',str(len(raw)));self.end_headers();self.wfile.write(raw)
  except subprocess.TimeoutExpired:return self.send(504,{'error':'Video extraction exceeded 120 seconds'})
  except (ValueError,OSError) as exc:return self.send(400,{'error':str(exc)})
  finally:
   if video_path:
    try:os.unlink(video_path)
    except OSError:pass
 def song_frame_upload(self):
  if not self.local_admin() or not self.mc_authorized():return self.send(403,{'error':'Local MC login required'})
  origin=self.headers.get('Origin','')
  if origin and urlsplit(origin).netloc.lower()!=self.headers.get('Host','').lower():return self.send(403,{'error':'Cross-site request blocked'})
  try:size=int(self.headers.get('Content-Length','0'))
  except ValueError:return self.send(400,{'error':'Invalid content length'})
  if size<1 or size>750*1024*1024:return self.send(413,{'error':'Video size must be under 750 MB'})
  job_id=secrets.token_hex(12)
  folder=SONG_FRAME_ROOT/job_id
  folder.mkdir()
  source=folder/'source.mp4'
  try:
   with source.open('wb') as output:
    remaining=size
    while remaining:
     chunk=self.rfile.read(min(1024*1024,remaining))
     if not chunk:raise ValueError('Incomplete upload')
     output.write(chunk);remaining-=len(chunk)
  except Exception as exc:
   shutil.rmtree(folder,ignore_errors=True)
   return self.send(400,{'error':str(exc)})
  with SONG_FRAME_LOCK:SONG_FRAME_JOBS[job_id]={'folder':str(folder),'state':'preparing','created':time.time(),'stage':'probing video','progress':0}
  threading.Thread(target=song_prepare_frames,args=(job_id,source),daemon=True).start()
  return self.send(202,{'id':job_id,'state':'preparing'})
 def song_frame_get(self,path):
  if not self.local_admin() or not self.mc_authorized():return self.send(403,{'error':'Local MC login required'})
  parts=path.split('/')
  if len(parts)<6:return self.send(404,{'error':'Not found'})
  job_id=parts[4]
  with SONG_FRAME_LOCK:job=SONG_FRAME_JOBS.get(job_id)
  if not job:return self.send(404,{'error':'Video session not found'})
  if len(parts)==6 and parts[5]=='status':
   info={k:v for k,v in job.items() if k in ('state','stage','error','pts','count','duration','progress')}
   if job.get('state')=='preparing' and job.get('total_frames'):
    try:info['progress']=min(99,int(100*sum(1 for _ in Path(job['folder']).glob('*.jpg'))/job['total_frames']))
    except OSError:pass
   return self.send(200,info)
  if len(parts)!=7 or parts[5]!='frame' or job['state']!='ready':return self.send(404,{'error':'Frame unavailable'})
  try:index=int(parts[6])
  except ValueError:return self.send(400,{'error':'Invalid frame index'})
  if index<0 or index>=job['count']:return self.send(404,{'error':'Frame out of range'})
  raw=(Path(job['folder'])/f'{index+1:06d}.jpg').read_bytes()
  self.send_response(200);self.send_header('Content-Type','image/jpeg');self.send_header('Cache-Control','private, max-age=3600');self.send_header('Content-Length',str(len(raw)));self.end_headers();self.wfile.write(raw)
 def song_assignment_request(self,path):
  if self.guest_host() or not self.local_admin() or not self.mc_authorized():
   return self.send(403,{'error':'Local MC authorization required'})
  try:
   if self.command=='GET':
    if path in ('/song-assignments','/static/song_assignments.html','/static/song_assignments.js'):
     name='song_assignments.js' if path.endswith('.js') else 'song_assignments.html'
     body=(ROOT/'static'/name).read_bytes()
     self.send_response(200);self.send_header('Cache-Control','no-store')
     self.send_header('Content-Type','text/javascript; charset=utf-8' if name.endswith('.js') else 'text/html; charset=utf-8')
     self.send_header('Content-Length',str(len(body)));self.end_headers();self.wfile.write(body)
     return
    if path=='/api/song-assignments/catalog':
     return self.send(200,{'songs':SONG_STORAGE.list()})
    if path=='/api/song-assignments/song':
     sid=parse_qs(urlsplit(self.path).query)['id'][0]
     return self.send(200,song_assignments.assignment_view(SONG_STORAGE.get(sid)))
    if path=='/api/song-assignments/history':
     sid=parse_qs(urlsplit(self.path).query)['id'][0]
     return self.send(200,{'revisions':song_assignments.song_history(SONG_STORAGE,sid)})
   elif path in ('/api/song-assignments/save','/api/song-assignments/restore'):
    origin=self.headers.get('Origin')
    if origin and urlsplit(origin).netloc.lower()!=self.headers.get('Host','').lower():
     return self.send(403,{'error':'Cross-site request blocked'})
    if self.headers.get_content_type()!='application/json':
     return self.send(415,{'error':'Expected a JSON request'})
    size=int(self.headers.get('Content-Length','0'))
    if not 1<=size<=256*1024:
     raise ValueError('Invalid assignment request size')
    payload=json.loads(self.rfile.read(size))
    action=song_assignments.save_assignments if path.endswith('/save') else song_assignments.restore_song
    return self.send(200,action(SONG_STORAGE,payload))
  except song_assignments.RevisionConflict as exc:
   return self.send(409,{'error':str(exc)})
  except (ValueError,KeyError,TypeError,AttributeError) as exc:
   return self.send(400,{'error':str(exc)})
  return self.send(404,{'error':'Unknown assignment operation'})
 def do_POST(self):
  if bandaoke_supervisor_bridge.matches(self.path):
   return bandaoke_supervisor_bridge.serve(self, ROOT, globals())
  if bandaoke_show_pc.matches(self.path):
   return bandaoke_show_pc.serve(self, ROOT, lambda: bandaoke_show_pc.playback_warning(connect, globals().get('TRANSPORT_TELEMETRY', {})))
  if self.path.partition('?')[0]=='/api/settings/software-versions':
   return bv_recovery.handle(self,ROOT)
  if self.path=='/api/operator/sq-desk':
   import sq_desk
   return sq_desk.handle(self,DATA)
  if self.path.partition('?')[0]=='/api/settings/sq-aux2':
   return pad_access.aux2_settings(self,DATA)
  if player_console.handle(self, SONG_STORAGE):return
  if self.path.partition('?')[0]=='/api/operator/intro-media':
   from contextlib import closing
   if self.guest_host() or not self.mc_authorized() or not self.local_admin():return self.send(403,{'error':'Use Song Manager on the show PC'})
   if urlsplit(self.headers.get('Origin','')).netloc.lower()!=self.headers.get('Host','').lower():return self.send(403,{'error':'Use the operator page'})
   try:
    size=int(self.headers.get('Content-Length',0))
    with closing(connect()) as db:
     if self.headers.get('Content-Type','').split(';')[0]=='application/octet-stream':
      return self.send(201,intro_media.save(db,DB.parent/'intro_media',parse_qs(urlsplit(self.path).query),self.rfile,size))
     if not 0<size<=32768:raise ValueError('Invalid intro media settings/order request')
     data=json.loads(self.rfile.read(size))
     if data.get('action')=='delete':
      return self.send(200,intro_media.remove(db,DB.parent/'intro_media',data['id']))
     if data.get('action')=='reorder':
      return self.send(200,intro_media.reorder(db,data))
     if data.get('action')=='configure':
      return self.send(200,intro_media.configure(db,data))
     return self.send(200,intro_media.rename(db,data))
   except (ValueError,TypeError,KeyError,AttributeError,OSError) as error:return self.send(400,{'error':str(error)})
  if self.path.partition('?')[0] in ('/api/operator/direct-output','/api/operator/global-outputs'):
   from contextlib import closing
   if self.guest_host() or not self.mc_authorized():return self.send(403,{'error':'MC login required'})
   if urlsplit(self.headers.get('Origin','')).netloc.lower()!=self.headers.get('Host','').lower():return self.send(403,{'error':'Use the operator page'})
   try:
    size=int(self.headers.get('Content-Length',0))
    if not 0<size<=32768:raise ValueError('Invalid request size')
    data=json.loads(self.rfile.read(size))
    with LOCK,closing(connect()) as db,db:
     if self.path.partition('?')[0].endswith('global-outputs'):
      if not self.local_admin():return self.send(403,{'error':'Use Song Manager on the show PC'})
      if 'delete_channel' in data:
       return self.send(200,global_outputs.delete_channel(db,data,SONG_STORAGE))
      return self.send(200,global_outputs.write(db,global_outputs.merge_existing(db,data,SONG_STORAGE)))
     if 'monitor' in data:
      if not self.local_admin():return self.send(403,{'error':'Pick the display on the show PC'})
      monitor=data['monitor']
      bounds=[monitor[key] for key in ('left','top','width','height')]
      if not all(type(n) is int and abs(n)<=32768 for n in bounds) or min(bounds[2:])<100:raise ValueError('Invalid monitor bounds')
      monitor={**dict(zip(('left','top','width','height'),bounds)),'label':str(monitor.get('label','Display'))[:120]}
      db.execute("INSERT OR REPLACE INTO settings VALUES('direct_monitor',?)",(json.dumps(monitor),))
     if 'selected' in data:
      global DIRECT_CAMERA_UNTIL
      selected=data['selected']
      if selected not in ('Song','Queue','Intro','Info','Camera'):raise ValueError('Unknown output')
      if selected=='Camera':
       DIRECT_CAMERA_UNTIL=time.monotonic()+10
      else:
       if data.get('manual') is True:DIRECT_CAMERA_UNTIL=0
       db.execute("INSERT OR REPLACE INTO settings VALUES('direct_selected',?)",(selected,))
     return self.send(200,direct_output_config(db))
   except (ValueError,KeyError,TypeError,AttributeError) as error:return self.send(400,{'error':str(error)})
  if self.path.partition('?')[0]=='/api/guest/reply':
   try:
    size=int(self.headers.get('Content-Length',0))
    if not 0<size<=8192:raise ValueError('Invalid reply size')
    data=json.loads(self.rfile.read(size))
    if not isinstance(data,dict):raise ValueError('Invalid reply')
    with LOCK,connect() as c:guest_conversations.reply(c,current_show(c),data)
    return self.send(200,{'ok':True})
   except (ValueError,TypeError,sqlite3.Error) as exc:return self.send(400,{'error':str(exc)})
  if self.path.partition('?')[0]=='/api/obs/auto-scenes':
   if self.guest_host() or not self.mc_authorized():return self.send(403,{'error':'MC login required'})
   if urlsplit(self.headers.get('Origin','')).netloc.lower()!=self.headers.get('Host','').lower():return self.send(403,{'error':'Use the operator page'})
   try:
    length=int(self.headers.get('Content-Length',0))
    if not 0<length<=128:raise ValueError()
    enabled=json.loads(self.rfile.read(length))['enabled']
    if type(enabled)!=bool:raise ValueError()
   except (ValueError,KeyError,TypeError):return self.send(400,{'error':'Invalid setting'})
   with connect() as db:db.execute('INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)',('auto_obs_scenes','yes' if enabled else 'no'))
   return self.send(200,{'enabled':enabled})
  if self.path.partition('?')[0]=='/api/operator/show-remote':return leader_remote(self)
  if self.path.partition('?')[0]=='/api/operator/team-chat': return operator_team_chat(self,True)
  path=urlsplit(self.path).path
  if path.startswith('/api/song-assignments/'):
   return self.song_assignment_request(path)
  if path=='/api/band-leader/native':
   if self.guest_host() or not self.mc_authorized() or not self.local_admin():return self.send(403,{'error':'Local MC authorization required'})
   origin=self.headers.get('Origin','')
   if origin and urlsplit(origin).netloc.lower()!=self.headers.get('Host','').lower():return self.send(403,{'error':'Cross-site request blocked'})
   try:
    size=int(self.headers.get('Content-Length','0'))
    if not 2<=size<=8192:raise ValueError('Invalid request size')
    payload=json.loads(self.rfile.read(size));action=payload.get('action')
    owner=payload.get('owner')
    if not isinstance(owner,str) or not re.fullmatch(r'[0-9a-f]{32}',owner):
     raise ValueError('Invalid Band Leader page session')
    if not isinstance(action,str):raise ValueError('Invalid transport action')
    if action != 'intro-stop' and not player_console.active(owner):return self.send(403,{'error':'Inactive player'})
    if not action.startswith('intro-'):
     owner=native_audio_bridge.SERVER_OWNER
    entry_id=payload.get('entry_id')
    if entry_id is not None and type(entry_id) is not int:raise ValueError('Invalid performer')
    mix_controls=payload.get('mix_controls',{})
    if not isinstance(mix_controls,dict) or len(mix_controls)>128:raise ValueError('Invalid mixer controls')
    if action=='release':
     return self.send(200,native_audio_bridge.request({'action':'release','owner':owner}))
    if action=='intro-start':
     identity=payload.get('id')
     if not isinstance(identity,str) or not re.fullmatch(r'[0-9a-f]{32}',identity):
      raise ValueError('Choose and assign a shared intro in Song Manager')
     with connect() as db:
      row=db.execute('SELECT filename,channel FROM intro_media WHERE id=?',(identity,)).fetchone()
      if row is None:raise ValueError('Shared intro was removed from Song Manager')
      channel_id=row['channel'] or intro_media.default_intro_channel95(db)
      bank=global_outputs.library_bank(db,SONG_STORAGE)
      channel=next((item for item in bank['channels'] if item['id']==channel_id),None)
     if channel is None or not channel['usb']:
      raise ValueError('Assign this intro to an output with an SQ USB destination in Song Manager')
     file=DB.parent/'intro_media'/(identity+Path(row['filename']).suffix.lower())
     if not file.is_file():raise ValueError('Shared intro audio file is missing')
     ffmpeg=band_leader_ffmpeg()
     if not ffmpeg:raise ValueError('FFmpeg is needed for SQ intro playback')
     payload={'action':action,'path':str(file),'ffmpeg':str(ffmpeg),'usb':channel['usb'],
              'position':payload.get('position',0),'gain':payload.get('gain',0),
              'reroute':payload.get('reroute') is True}
     return self.send(200,native_audio_bridge.request({**payload,'owner':owner}))
    if action in ('intro-level','intro-stop'):
     payload={'action':action,'gain':payload.get('gain',0),'owner':owner}
     return self.send(200,native_audio_bridge.request(payload))
    if action in ('load','headphone-settings'):
     sid=SONG_STORAGE._id(payload['song_id']);song=SONG_STORAGE.get(sid)
     song=song_with_global_outputs(song)
     project=song.get('project') or song.get('preparation') or {}
     if isinstance(project,str):project=json.loads(project)
     tempo=project.get('tempo') or {}
     original=max(1,round(float(tempo.get('bpm') or project.get('bpm') or 121)))
     entries={Path(f['path']).name:Path(f['path']) for f in song.get('files',[]) if str(f.get('path','')).startswith('audio/')}
     mode=payload.get('mode','headphones')
     if mode not in ('headphones','sq'):raise ValueError('Unknown native output mode')
     ffmpeg=band_leader_ffmpeg()
     if action=='headphone-settings' and (mode!='headphones' or not ffmpeg):
      raise ValueError('FFmpeg is required to update the rendered headphone mix')
     beats=payload.get('count_beats',[])
     if not isinstance(beats,list) or len(beats) not in (0,4,8) or any(type(t) not in (int,float) or not -86400<t<86400 for t in beats) or beats!=sorted(set(beats)):
      raise ValueError('Invalid count-in timing')
     pre_roll=float(payload.get('pre_roll',0))
     if not -86400<pre_roll<86400:raise ValueError('Invalid pre-roll position')
     count_outputs=[int(r['destination'].split()[-1]) for r in song.get('channel_assignments',[]) if re.fullmatch(r'SQ USB ([1-9]|[12][0-9]|3[0-2])',r.get('destination',''),re.I) and re.search(r'click|metronome',r.get('name','')+' '+r.get('source',''),re.I)]
     outputs=project.get('outputChannels')
     if isinstance(outputs,list):
      click_ids={key for t in project.get('tracks',[]) if re.search(r'click|metronome',str(t.get('name',''))+' '+str(t.get('fileName','')),re.I) for key in t.get('outputIds',[])}
      count_outputs=[c['usb'] for c in outputs if c.get('usb') and (c['id'] in click_ids or re.search(r'click|metronome',c['name'],re.I))]
     if mode=='sq' and beats and payload.get('count_on',True) and not count_outputs:
      raise ValueError('Assign the Click output to an SQ USB channel for the count-in')
     count={'mix_controls':mix_controls,'levels':payload.get('levels',[]),'pre_roll':pre_roll,'count_beats':beats,'count_outputs':count_outputs,'count_on':payload.get('count_on',True)}
     if mode=='headphones' and ffmpeg:
      if action=='load':native_audio_bridge.request()
      bpm=payload.get('bpm',original);key=payload.get('key',0)
      if type(bpm) not in (int,float) or not max(1,original-10)<=bpm<=original+10 or type(key)!=int or not -6<=key<=6:
       raise ValueError('Invalid tempo or key')
      rate=round(bpm/original,9)
      if not .5<=rate<=2:raise ValueError('Invalid headphone tempo ratio')
      prepared=band_leader_mix.project_audio(song,SONG_STORAGE.songs/sid)
      with band_leader_mix.LOCK:
       mix=band_leader_mix.get_mix(ffmpeg,prepared)
       stems=[str(band_leader_mix.headphone_stem(ffmpeg,mix,prepared,i,0,1.0)) for i in range(len(prepared))]
       with band_leader_mix.open_audio(ffmpeg,mix,0,1.0) as audio:
        payload={**count,'action':'replace' if action=='headphone-settings' else 'load','song_id':sid,
         'muted':payload.get('muted',[]),'tracks':[{'stems':stems,'path':audio.name,'offset':mix.origin,'volume':1,'stereo':True}],
         'rendered_rate':None,'original_bpm':original,'bpm':bpm,'key':key,
         'position':float(payload.get('position',0)),'mode':'headphones','channels':2}
        result=native_audio_bridge.request({**payload,'owner':owner})
      return self.send(200,result)
     folder=(SONG_STORAGE.songs/sid).resolve()
     tracks=[]
     for track in (project.get('tracks') or []):
      name=str(track.get('fileName') or '')
      if name not in entries:continue
      rel=entries[name];file=(folder/rel).resolve()
      if not file.is_file() or not file.is_relative_to(folder):raise ValueError('Invalid song audio file')
      side=track.get('channel') if track.get('split') else None
      if side not in ('L','R'):side=None
      source=split_source(rel.as_posix(),side) if side else rel.as_posix()
      tracks.append({'output_ids':track.get('outputIds',[]),'path':str(file),'source':source,'side':side,'offset':float(track.get('offset',0))/1000,'volume':max(0,min(1,float(track.get('volume',100))/100)) if not track.get('mute') else 0})
     if not tracks or (mode=='sq' and outputs is None):
      # A file-level assignment uses the entire uploaded stem. Add that option
      # even when the preparation also has explicit left/right split tracks.
      for rel in entries.values():
       source=rel.as_posix()
       if any(t['source']==source for t in tracks):continue
       file=(folder/rel).resolve()
       if not file.is_file() or not file.is_relative_to(folder):raise ValueError('Invalid song audio file')
       matching=[t for t in tracks if t['path']==str(file)]
       reference=matching[0] if matching else {}
       tracks.append({'path':str(file),'source':source,'offset':reference.get('offset',0),'volume':reference.get('volume',1)})
     channels=2
     if mode=='sq':
      tracks,channels=project_sq_routes(tracks,outputs) if isinstance(outputs,list) else apply_sq_routes(tracks,song.get('channel_assignments',[]))
      if outputs is None and len({t['source'] for t in tracks})!=len(tracks):
       raise ValueError('A routed source has duplicate tracks in Song Manager')
     if not 1<=len(tracks)<=(32 if mode=='sq' else 8):raise ValueError('Invalid native stem count')
     payload={**count,'action':'load','muted':payload.get('muted',[]),'song_id':sid,'tracks':tracks,'original_bpm':original,'bpm':payload.get('bpm',original),'key':payload.get('key',0),'position':float(payload.get('position',0)),'mode':mode,'channels':channels}
    elif action=='live-levels':
     payload={k:payload[k] for k in ('action','song_id','levels')}
    elif action=='live-mutes':
     payload={k:payload[k] for k in ('action','song_id','muted','count_on') if k in payload}
    elif action=='devices':
     payload={'action':'devices'}
    elif action=='settings':
     if type(payload.get('bpm')) not in (int,float) or type(payload.get('key'))!=int:raise ValueError('Invalid tempo/key types')
     payload={k:payload[k] for k in ('action','bpm','key')}
    elif action=='seek':payload={'action':'seek','position':float(payload['position'])}
    elif action in ('play','live-delay'):
     delay=payload.get('delay_ms',0)
     if type(delay)!=int or not 0<=delay<=1000:raise ValueError('Invalid stem delay')
     payload={'action':action,'delay_ms':delay,'song_id':payload.get('song_id')}
    elif action in ('pause','stop'):payload={'action':action,'fade':action=='pause' and payload.get('fade') is True}
    else:raise ValueError('Invalid native action')
    if action=='play' and entry_id is not None:
     with connect() as db:
      current=db.execute("SELECT id FROM entries WHERE status='performing' AND show_id=(SELECT id FROM shows WHERE active=1) LIMIT 1").fetchone()
     if not current or current[0]!=entry_id:raise ValueError('MC performer changed')
    if action=='play':payload['entry_id']=entry_id
    if action in ('live-mutes','live-levels'):payload['mix_controls']=mix_controls
    return self.send(200,native_audio_bridge.request({**payload,'owner':owner}))
   except (ValueError,RuntimeError,OSError,KeyError,TypeError,subprocess.TimeoutExpired) as exc:return self.send(400,{'error':str(exc)})
  if path=='/api/band-leader/settings':
   if self.guest_host() or not self.mc_authorized() or not self.local_admin():return self.send(403,{'error':'Local MC authorization required'})
   origin=self.headers.get('Origin','')
   if origin and urlsplit(origin).netloc.lower()!=self.headers.get('Host','').lower():return self.send(403,{'error':'Cross-site request blocked'})
   try:
    size=int(self.headers.get('Content-Length','0'))
    if not 1<=size<=4096:raise ValueError('Invalid settings size')
    payload=json.loads(self.rfile.read(size))
    sid=SONG_STORAGE._id(payload['song_id']);package=song_with_global_outputs(SONG_STORAGE.get(sid))
    project=package.get('project') or package.get('preparation') or {}
    if isinstance(project,str):project=json.loads(project)
    tempo=project.get('tempo') or {}
    original=round(float(tempo.get('bpm') or project.get('bpm') or 121))
    bpm=payload['bpm'];key=payload['key_semitones']
    if type(bpm)!=int or not max(1,original-10)<=bpm<=original+10:raise ValueError('BPM outside song ±10 range')
    if type(key)!=int or not -6<=key<=6:raise ValueError('Key outside ±6 semitones')
    with LOCK,connect() as c:c.execute('INSERT INTO song_performance_settings(song_id,bpm,key_semitones,updated) VALUES(?,?,?,?) ON CONFLICT(song_id) DO UPDATE SET bpm=excluded.bpm,key_semitones=excluded.key_semitones,updated=excluded.updated',(sid,bpm,key,stamp()))
    return self.send(200,{'ok':True,'song_id':sid,'bpm':bpm,'key_semitones':key})
   except (ValueError,KeyError,TypeError,AttributeError,json.JSONDecodeError) as exc:return self.send(400,{'error':str(exc)})
  if path=='/api/song-manager/gp-import':
   if self.guest_host() or not self.mc_authorized() or not self.local_admin():return self.send(403,{'error':'Local MC authorization required'})
   origin=self.headers.get('Origin','')
   if origin and urlsplit(origin).netloc.lower()!=self.headers.get('Host','').lower():return self.send(403,{'error':'Cross-site request blocked'})
   try:
    size=int(self.headers.get('Content-Length','0'))
    if not 1<=size<=30*1024*1024:raise ValueError('GP file must be under 30 MB')
    from bandaoke_gp_import import parse_gp
    from drum_import95 import parse_gp95
    return self.send(200,parse_gp95(self.rfile.read(size),parse_gp))
   except (ValueError,KeyError,TypeError) as exc:return self.send(400,{'error':str(exc)})
  if path=='/api/song-manager/chord-pdf':
   if self.guest_host() or not self.mc_authorized() or not self.local_admin():return self.send(403,{'error':'Local MC authorization required'})
   origin=self.headers.get('Origin','')
   if origin and urlsplit(origin).netloc.lower()!=self.headers.get('Host','').lower():return self.send(403,{'error':'Cross-site request blocked'})
   try:
    size=int(self.headers.get('Content-Length','0'))
    if size<1 or size>20*1024*1024:raise ValueError('PDF must be under 20 MB')
    from bandaoke_chord_pdf import extract_pdf
    return self.send(200,extract_pdf(self.rfile.read(size)))
   except Exception as exc:return self.send(400,{'error':str(exc)})
  if path.startswith('/api/song-packages/'):
   if self.guest_host() or not self.mc_authorized() or not self.local_admin():return self.send(403,{'error':'Local MC authorization required'})
   origin=self.headers.get('Origin','')
   if origin and urlsplit(origin).netloc.lower()!=self.headers.get('Host','').lower():return self.send(403,{'error':'Cross-site request blocked'})
   try:
    size=int(self.headers.get('Content-Length','0'))
    if size<1 or size>2*1024**3:raise ValueError('Invalid upload size (2 GB limit per request)')
    q=parse_qs(urlsplit(self.path).query)
    if path=='/api/song-packages/delete':
     if size>65536:raise ValueError('Delete request too large')
     payload=json.loads(self.rfile.read(size))
     return self.send(200,SONG_STORAGE.delete(payload['id'],payload.get('expected_revision')))
    if path=='/api/song-packages/save':
     if size>32*1024**2:raise ValueError('Song metadata exceeds 32 MB')
     return self.send(200,SONG_STORAGE.save(json.loads(self.rfile.read(size))))
    if path=='/api/song-packages/file-delete':
     if size>65536:raise ValueError('Delete request too large')
     payload=json.loads(self.rfile.read(size))
     if payload.get('confirm')!='DELETE_STEM_FILE':raise ValueError('Stem deletion confirmation required')
     return self.send(200,SONG_STORAGE.remove_file(payload['id'],payload['path'],payload.get('expected_revision')))
    if path=='/api/song-packages/media':
     if size>1024**3:raise ValueError('Media file too large (1 GB limit)')
     return self.send(200,SONG_STORAGE.add_file(q['id'][0],q['filename'][0],self.rfile.read(size),q['category'][0]))
    if path=='/api/song-packages/import':
     with tempfile.SpooledTemporaryFile(max_size=8*1024**2) as f:
      remaining=size
      while remaining:
       block=self.rfile.read(min(1024*1024,remaining))
       if not block:raise ValueError('Incomplete upload')
       f.write(block);remaining-=len(block)
      f.seek(0)
      return self.send(200,SONG_STORAGE.import_zip(f,replace=q.get('replace',['false'])[0]=='true'))
    return self.send(404,{'error':'Unknown package operation'})
   except (ValueError,KeyError,TypeError,zipfile.BadZipFile,json.JSONDecodeError) as exc:return self.send(400,{'error':str(exc)})
  if path=='/api/performance/action':
   if not self.mc_authorized() or not self.local_admin():return self.send(403,{'error':'Local MC authorization required'})
   try:
    size=int(self.headers.get('Content-Length','0'))
    if size<1 or size>65536:raise ValueError('Invalid payload size')
    origin=self.headers.get('Origin','')
    if origin and urlsplit(origin).netloc.lower()!=self.headers.get('Host','').lower():return self.send(403,{'error':'Cross-site request blocked'})
    return self.send(200,coordinator_action(json.loads(self.rfile.read(size))))
   except (ValueError,TypeError,KeyError) as exc:return self.send(400,{'error':str(exc)})
  if path=='/api/song-manager/frames':return self.song_frame_upload()
  if path=='/api/song-manager/video-waveform':
   if self.guest_host():return self.send(404,{'error':'Not found'})
   return self.extract_video_audio()
  if self.guest_host() and path not in ('/api/action','/api/push/subscribe','/api/push/unsubscribe','/api/obs/scene'):return self.send(404,{'error':'Not found'})
  if path not in ('/api/action','/api/library/action','/api/settings','/api/kiosk/login','/api/kiosk/logout','/api/kiosk/lock','/api/mc/login','/api/mc/logout','/api/mc/setup','/api/mc/recover','/api/shows/action','/api/kiosk/unlock','/api/push/subscribe','/api/push/unsubscribe','/api/obs/scene','/api/obs/config','/api/stage/control','/api/stage/calibration','/api/routing/mode'):return self.send(404,{'error':'Not found'})
  if path in ('/api/shows/action','/api/kiosk/unlock') and not self.mc_authorized():return self.send(403,{'error':'MC login required'})
  if path=='/api/settings' and self.guest_host():return self.send(403,{'error':'MC login required'})
  if path=='/api/routing/mode' and not self.mc_authorized():return self.send(403,{'error':'MC login required'})
  if path=='/api/settings' and not self.local_admin() and not self.mc_authorized():return self.send(403,{'error':'MC login required'})
  if path=='/api/library/action' and not self.local_admin():return self.send(403,{'error':'Library editing is restricted to the mini PC'})
  if path=='/api/mc/setup' and not self.local_admin():return self.send(403,{'error':'Set up MC password on localhost'})
  if path in ('/api/stage/control','/api/stage/calibration') and (not self.mc_authorized() or not self.local_admin()):return self.send(403,{'error':'Stage control requires MC login on the host PC'})
  if path=='/api/obs/config' and not self.mc_authorized():return self.send(403,{'error':'MC login required'})
  if path=='/api/obs/scene' and not self.mc_authorized():return self.send(403,{'error':'MC login required'})
  if path=='/api/kiosk/lock' and not self.mc_authorized():return self.send(403,{'error':'MC login required'})
  try:
   size=int(self.headers.get('Content-Length','0'))
   if size<0 or size>16000:raise ValueError('Request too large')
   origin=self.headers.get('Origin','')
   if origin and urlsplit(origin).netloc.lower()!=self.headers.get('Host','').lower():return self.send(403,{'error':'Cross-site request blocked'})
   data=json.loads(self.rfile.read(size)) if size else {}
   if getattr(self,'pad_role',None) and not isinstance(data,dict):return self.send(400,{'error':'Expected a JSON object'})
   if path=='/api/settings' and data.get('action') in ('clear_backups','save_routing'):
    if not self.local_admin() or not origin:
     return self.send(403,{'error':'Open Settings on localhost on the show PC'})
    try:
     if data['action']=='save_routing':
      runtime_v53.save_routing(data)
      return self.send(200,{'ok':True})
     if data.get('confirm')!='CLEAR_BACKUPS':raise ValueError('Confirmation required')
     with LOCK,SONG_STORAGE.lock,BACKUP_LOCK:
      return self.send(200,{'ok':True,'removed':runtime_v53.clear_backups(DATA)})
    except OSError as exc:
     return self.send(400,{'error':str(exc)})
   if path=='/api/routing/mode':
    try:return self.send(200,routing_call(data.get('mode')))
    except ValueError as exc:return self.send(503,{'error':str(exc)})
   if path=='/api/stage/calibration':
    try:
     value=int(data.get('hollyland_lead_ms'))
     if not 0<=value<=500:raise ValueError('Calibration must be 0–500 ms')
     STAGE_CALIBRATION.write_text(json.dumps({'hollyland_lead_ms':value},indent=2),encoding='utf-8')
     return self.send(200,{'ok':True,'hollyland_lead_ms':value,'applied':False})
    except (ValueError,TypeError) as exc:return self.send(400,{'error':str(exc)})
   if path=='/api/stage/control':
    try:return self.send(200,stage_publisher_action(data.get('action')))
    except ValueError as exc:return self.send(400,{'error':str(exc)})
   if path=='/api/obs/config':
    try:return self.send(200,save_obs_config(data))
    except (ValueError,TypeError) as exc:return self.send(400,{'error':str(exc)})
   if path=='/api/obs/scene':
    try:return self.send(200,obs_request(data.get('scene')))
    except ValueError as exc:return self.send(400,{'error':str(exc)})
    except Exception as exc:return self.send(503,{'error':str(exc)})
   if path=='/api/push/subscribe':
    if not self.guest_host():return self.send(403,{'error':'Guest hostname required'})
    if not guest_rate_limit(self.guest_identity(),'push_subscribe',10,3600):return self.send(429,{'error':'Too many subscriptions'})
    return self.send(200,register_push(data))
   if path=='/api/push/unsubscribe':
    if not self.guest_host():return self.send(403,{'error':'Guest hostname required'})
    return self.send(200,push_unsubscribe(data))
   if path=='/api/shows/action':
    action=data.get('action')
    if action=='reset_song_limits':
     if not origin or data.get('confirm')!='RESET_SONG_LIMITS':raise ValueError('Confirmation required')
     with LOCK,connect() as db:
      sid=current_show(db)
      if sid!=data.get('show_id'):raise ValueError('The current show changed. Try again.')
      for table in ('entries','requests','performance_log'):
       db.execute(f'UPDATE {table} SET song_limit_reset=1 WHERE show_id=?',(sid,))
     return self.send(200,{'ok':True})
    if action in ('clear_current','clear_chat'):
     if not origin:raise ValueError('Use the MC workspace')
     tokens={'clear_current':'CLEAR_CURRENT_SHOW','clear_chat':'CLEAR_TEAM_CHAT'}
     if data.get('confirm')!=tokens[action]:raise ValueError('Confirmation required')
     with LOCK,connect() as db:
      if action=='clear_chat':
       runtime_v53.clear_chat(db)
      else:
       show_id=current_show(db)
       if data.get('show_id')!=show_id:raise ValueError('The current show changed. Review it and retry.')
       runtime_v53.clear_show(db,show_id)
     return self.send(200,{'ok':True})
    if action=='clear_archived':
     if not origin or data.get('confirm')!='CLEAR_ARCHIVED_SHOWS':raise ValueError('Confirmation required')
     with LOCK:
      backup_database()
      with connect() as db:
       ids=[row[0] for row in db.execute('SELECT id FROM shows WHERE active=0')]
       for sid in ids:
        runtime_v53.clear_show(db,sid)
        db.execute('DELETE FROM shows WHERE id=? AND active=0',(sid,))
     return self.send(200,{'ok':True,'deleted_shows':len(ids)})
    if action not in ('new','restore') or data.get('confirm')!='CONFIRM':raise ValueError('Show change requires confirmation')
    backup_database()
    return self.send(200,switch_show(action,data.get('id'),data.get('name')))
   if path=='/api/kiosk/unlock':
    with LOCK,connect() as c:c.execute("INSERT OR REPLACE INTO settings VALUES('kiosk_locked','0')")
    return self.send(200,{'ok':True})
   if path=='/api/mc/recover':
    if not self.local_admin():return self.send(403,{'error':'Password recovery is available only on the Bandaoke PC'})
    if str(data.get('confirm',''))!='RESET MC PASSWORD':return self.send(400,{'error':'Confirmation required'})
    # A physical host recovery is intentionally never exposed on the public guest hostname.
    with LOCK,connect() as c:c.execute("DELETE FROM settings WHERE key='mc_password_hash'")
    MC_SESSIONS.clear()
    return self.send(200,{'ok':True})
   if path=='/api/mc/setup':
    password=str(data.get('password',''))
    if len(password)<12:raise ValueError('MC password must be at least 12 characters')
    with LOCK,connect() as c:
     existing=setting(c,'mc_password_hash')
     if existing and not verify_password(str(data.get('old_password','')),existing):raise ValueError('Current MC password required')
     c.execute("INSERT OR REPLACE INTO settings VALUES('mc_password_hash',?)",(password_hash(password),))
    MC_SESSIONS.clear()
    return self.send(200,{'ok':True})
   if path=='/api/mc/login':
    rate_check('mc:'+self.client_address[0])
    with connect() as c:stored=setting(c,'mc_password_hash')
    if not stored or not verify_password(str(data.get('password','')),stored):return self.send(403,{'error':'Incorrect MC password or setup incomplete'})
    LOGIN_ATTEMPTS.pop('mc:'+self.client_address[0],None)
    token=secrets.token_urlsafe(32);MC_SESSIONS[token]=time.time()+8*3600
    raw=b'{"ok":true}';self.send_response(200)
    self.send_header('Set-Cookie',cookie_header('bandaoke_mc',token,28800,self.headers.get('X-Forwarded-Proto','').lower()=='https'))
    self.send_header('Content-Type','application/json');self.send_header('Cache-Control','no-store');self.send_header('Content-Length',str(len(raw)));self.end_headers();self.wfile.write(raw);return
   if path=='/api/mc/logout':
    for part in self.headers.get('Cookie','').split(';'):
     if part.strip().startswith('bandaoke_mc='):MC_SESSIONS.pop(part.strip().split('=',1)[1],None)
    raw=b'{"ok":true}';self.send_response(200);self.send_header('Set-Cookie',cookie_header('bandaoke_mc','',0));self.send_header('Content-Length',str(len(raw)));self.end_headers();self.wfile.write(raw);return
   if path=='/api/settings':
    with LOCK,connect() as c:
     if 'max_song_plays' in data:
      n=int(data['max_song_plays'])
      if n<0 or n>30:raise ValueError('Song play limit must be 0 (unlimited) to 30')
      c.execute("INSERT OR REPLACE INTO settings VALUES('max_song_plays',?)",(str(n),))
     if 'max_requests' in data:
      n=int(data['max_requests'])
      if n<1 or n>20:raise ValueError('Limit must be between 1 and 20')
      c.execute("INSERT OR REPLACE INTO settings VALUES('max_requests',?)",(str(n),))
     if 'show_code' in data or data.get('generate_show_code'):
      code=(f'{secrets.randbelow(10000):04d}' if data.get('generate_show_code') else str(data['show_code']).strip())
      if not (len(code)==4 and code.isdigit()):raise ValueError('Show code must be exactly four digits')
      c.execute("INSERT OR REPLACE INTO settings VALUES('show_code',?)",(code,))
     if 'kiosk_password' in data:
      pw=str(data['kiosk_password'])
      if len(pw)<8:raise ValueError('Kiosk password must be at least 8 characters')
      c.execute("INSERT OR REPLACE INTO settings VALUES('kiosk_password_hash',?)",(password_hash(pw),))
      c.execute("INSERT OR REPLACE INTO settings VALUES('kiosk_password_encrypted',?)",(kiosk_password_encrypt(pw),))
    return self.send(200,{'ok':True})
   if path=='/api/kiosk/lock':
    # MC authentication is already required for this route.
    with LOCK,connect() as c:
     c.execute("INSERT OR REPLACE INTO settings VALUES('kiosk_locked','1')")
     # Preserve kiosk login while closed; MC reopening restores kiosk automatically.
    return self.send(200,{'ok':True})
   if path=='/api/kiosk/login':
    with connect() as c:stored=setting(c,'kiosk_password_hash')
    if not stored or not verify_password(str(data.get('password','')),stored):return self.send(403,{'error':'Incorrect password or kiosk password not configured'})
    with LOCK,connect() as c:c.execute("INSERT OR REPLACE INTO settings VALUES('kiosk_locked','0')")
    token=secrets.token_urlsafe(32);KIOSK_SESSIONS[token]=time.time()+12*3600
    raw=b'{"ok":true}';self.send_response(200);self.send_header('Set-Cookie',f'bandaoke_kiosk={token}; HttpOnly; SameSite=Strict; Path=/; Max-Age=43200');self.send_header('Content-Type','application/json');self.send_header('Content-Length',str(len(raw)));self.end_headers();self.wfile.write(raw);return
   if path=='/api/kiosk/logout':
    cookie=self.headers.get('Cookie','')
    for part in cookie.split(';'):
     if part.strip().startswith('bandaoke_kiosk='):KIOSK_SESSIONS.pop(part.strip().split('=',1)[1],None)
    raw=b'{"ok":true}';self.send_response(200);self.send_header('Set-Cookie','bandaoke_kiosk=; HttpOnly; SameSite=Strict; Path=/; Max-Age=0');self.send_header('Content-Type','application/json');self.send_header('Content-Length',str(len(raw)));self.end_headers();self.wfile.write(raw);return
   if data.get('action') in ('request_message','approve','reject') and (path!='/api/action' or self.guest_host() or not self.mc_authorized()):
    return self.send(403,{'error':'MC login required'})
   if path=='/api/action':
    if self.guest_host() and data.get('action')!='request':return self.send(403,{'error':'Guest access only'})
    if getattr(self,'pad_role',None)=='kiosk' and (data.get('action')!='request' or data.get('kiosk_request') is not True):
     return self.send(403,{'error':'Use the kiosk to submit a song request'})
    if data.get('action')=='request':
     if data.get('kiosk_request') is True and not (not self.guest_host() and kiosk_session(self.headers.get('Cookie',''))):return self.send(403,{'error':'Kiosk login required'})
     if self.is_kiosk_locked():return self.send(403,{'error':'Song requests are currently closed by the MC.'})
     is_kiosk=(not self.guest_host() and data.get('kiosk_request') is True and kiosk_session(self.headers.get('Cookie','')))
     if not is_kiosk:
      identity=self.guest_identity()
      # Limit guessing and request floods independently of singer names/device tokens.
      with GUEST_RATE_LOCK:
       failed=[t for t in GUEST_RATE_EVENTS.get((identity,'failed_codes'),[]) if t>time.monotonic()-900]
      if len(failed)>=8:return self.send(429,{'error':'Too many incorrect codes. Please wait 15 minutes or ask the MC.'})
      with connect() as c:correct=setting(c,'show_code','')
      supplied=str(data.get('show_code',''))
      if not hmac.compare_digest(supplied,correct):
       if not guest_rate_limit(identity,'failed_codes',8,900):
        return self.send(429,{'error':'Too many incorrect codes. Please wait 15 minutes or ask the MC.'})
       return self.send(403,{'error':'Incorrect show code. Check the projector screen.'})
      if not guest_rate_limit(identity,'submissions_minute',5,60) or not guest_rate_limit(identity,'submissions_hour',20,3600):
       return self.send(429,{'error':'Too many requests. Please wait before submitting another song.'})
    elif not self.mc_authorized():return self.send(403,{'error':'MC login required'})
    elif data.get('override_song_limit') is True and not origin:return self.send(403,{'error':'Use the MC workspace'})
   return self.send(200,library_action(data) if path=='/api/library/action' else process(data,kiosk=(not self.guest_host() and data.get('kiosk_request') is True and kiosk_session(self.headers.get('Cookie','')) and not self.is_kiosk_locked())))
  except SongLimitReached as exc:
   if path=='/api/action' and data.get('action') in ('add','approve','edit'):
    return self.send(409,{'error':str(exc),'code':'song_limit','show_id':exc.show_id})
   return self.send(400,{'error':str(exc)})
  except (ValueError,TypeError,sqlite3.Error) as exc:return self.send(400,{'error':str(exc)})
 def log_message(self,fmt,*args):pass

if __name__=='__main__':
 init();port=int(os.getenv('PORT','8765'))
 print(f'Bandaoke running: http://localhost:{port}/mc | /guest | /output')
 print('MC password required. For remote access use authenticated Cloudflare Access plus TLS; do not expose the port directly.')
 if PUSH_AVAILABLE:
  push_keys()
  threading.Thread(target=push_dispatch_loop,daemon=True,name='bandaoke-push').start()
 with ThreadingHTTPServer(('0.0.0.0',port),Handler) as server:
  threading.Thread(target=lambda: (time.sleep(1),bandaoke_supervisor_bridge.open_mc_window(runtime_v53.open_mc_window, port)),daemon=True,name='bandaoke-open-mc').start()
  v95_pc_timing.start(port, player_console, leader_remote, mc_session)
  with pad_access.serve_pads(server,Handler):
   bv_recovery.register(server,ROOT)
   server.serve_forever()
# Bandaoke transport V13
# Bandaoke transport V14
# Bandaoke transport V16
# Bandaoke transport V17

# Bandaoke MC update V20

# Bandaoke MC update V21

# Bandaoke MC update V22

# Bandaoke workspace update V23

# Bandaoke workspace update V24

# Bandaoke workspace update V25

# Bandaoke workspace update V26

# Bandaoke workspace update V28

# Bandaoke workspace update V31

# Bandaoke workspace update V34

# Bandaoke workspace update V35

# Bandaoke workspace update V38

# Bandaoke workspace update V39

# Bandaoke workspace update V46

# Bandaoke workspace update V52

# Bandaoke workspace update V53

# Bandaoke workspace update V54

# Bandaoke V56 confirmed stem deletion and MC startup

# Bandaoke V57 native audio config lookup

# Bandaoke V62 graceful client disconnects
# v95-pc-transport-control-v1
