"""Software archives for the Bandaoke show PC (Python 3.10+)."""
from contextlib import contextmanager
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path, PureWindowsPath
import re
import stat
import sys
import tempfile
import uuid
from zipfile import ZipFile, ZIP_DEFLATED

STORE = '.bandaoke-versions'
ROOT_EXT = {'.py', '.pyw', '.cmd', '.bat', '.ps1'}
STATIC_EXT = {'.html', '.htm', '.js', '.mjs', '.css', '.svg', '.woff', '.woff2', '.ttf',
              '.otf', '.png', '.ico', '.jpg', '.jpeg', '.webp', '.gif', '.webmanifest',
              '.wasm', '.map', '.json'}
ID = re.compile(r'\d{8}-\d{6}-[0-9a-f]{12}')
REQUIRED = {'server.py', 'static/settings.html'}


def linked(p):
    s = p.lstat()
    return stat.S_ISLNK(s.st_mode) or bool(getattr(s, 'st_file_attributes', 0) & 1024)


def store(root):
    d = root / STORE
    if not d.is_dir():
        d.mkdir(exist_ok=True)
    if linked(d):
        raise ValueError('Recovery folder is a link')
    return d


@contextmanager
def exclusive(path):
    if path.is_symlink() or (path.exists() and linked(path)):
        raise ValueError('Unexpected linked lock file')
    # Installation provisions these two empty files. A normal show launch
    # only needs read access. Share mode zero also excludes older writers.
    if os.name == 'nt':
        import ctypes
        from ctypes import wintypes as wt
        kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        create = kernel.CreateFileW
        create.argtypes = [wt.LPCWSTR, wt.DWORD, wt.DWORD, wt.LPVOID,
                           wt.DWORD, wt.DWORD, wt.HANDLE]
        create.restype = wt.HANDLE
        close = kernel.CloseHandle
        close.argtypes = [wt.HANDLE]
        handle = create(str(path), 0x80000000, 0, None, 3, 0x80, None)
        if handle == ctypes.c_void_p(-1).value:
            code = ctypes.get_last_error()
            if code in (32, 33):
                raise ValueError('Bandaoke or another recovery operation is running.')
            raise ctypes.WinError(code)
        try:
            yield
        finally:
            close(handle)
    else:
        import fcntl
        with path.open('rb') as f:
            try:
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as e:
                raise ValueError('Bandaoke or another recovery operation is running.') from e
            yield


def atomic(path, data):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        tmp = Path(f.name)
    try:
        with tmp.open('wb') as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def eligible(name):
    parts = name.split('/')
    for s in parts:
        if (not s or s.startswith('.') or s.endswith((' ', '.')) or PureWindowsPath(s).is_reserved()
            or re.search(r'[<>:"\\|?*\x00-\x1f]', s)
            or re.search(r'(^|[._ -])(backup|backups|bak|old|orig|data|uploads|logs|cache)([._ -]|$)', s, re.I)):
            return False
    ext = Path(parts[-1]).suffix.lower()
    return name == 'versions-panel.html' or (len(parts) == 1 and ext in ROOT_EXT) or (parts[0] == 'static' and ext in STATIC_EXT)


def inventory(root):
    files = {}
    def visit(folder):
        for p in folder.iterdir():
            name = p.relative_to(root).as_posix()
            if linked(p):
                if eligible(name) or name == 'static' or name.startswith('static/'):
                    raise ValueError('Linked application path: ' + name)
                continue
            if p.is_dir():
                if name == 'static' or (name.startswith('static/') and eligible(name + '/asset.js')):
                    visit(p)
            elif p.is_file() and eligible(name):
                files[name] = p
    visit(root)
    if not REQUIRED <= files.keys():
        raise ValueError('Select the Bandaoke folder containing server.py and static/settings.html.')
    return files


def digest(data):
    return hashlib.sha256(data).hexdigest()


def path_for(d, key):
    if not isinstance(key, str) or not ID.fullmatch(key):
        raise ValueError('Select an archived version.')
    p = d / (key + '.zip')
    if not p.is_file() or linked(p):
        raise ValueError('Archive unavailable: ' + key)
    return p


def index(z):
    m = json.loads(z.read('manifest.json'))
    files = m['files']
    names = z.namelist()
    if (not isinstance(files, dict) or not REQUIRED <= files.keys()
        or any(not eligible(n) for n in files)
        or set(names) != set(files) | {'manifest.json'}
        or len(names) != len({n.casefold() for n in names})):
        raise ValueError('Invalid archive manifest')
    return m


def verify(z):
    m = index(z)
    for n, checksum in m['files'].items():
        if digest(z.read(n)) != checksum:
            raise ValueError('Archive checksum failed: ' + n)
    return m


def archive(root, label):
    d = store(root)
    now = datetime.now().astimezone()
    key = now.strftime('%Y%m%d-%H%M%S-') + uuid.uuid4().hex[:12]
    with tempfile.NamedTemporaryFile(dir=d, delete=False) as f:
        tmp = Path(f.name)
    try:
        files = inventory(root)
        hashes = {}
        with ZipFile(tmp, 'w', ZIP_DEFLATED, compresslevel=3) as z:
            for n, p in sorted(files.items()):
                data = p.read_bytes()
                hashes[n] = digest(data)
                z.writestr(n, data)
            z.writestr('manifest.json', json.dumps(dict(label=label, created=now.isoformat(), files=hashes)))
        with ZipFile(tmp) as z:
            verify(z)
        if inventory(root).keys() != files.keys() or any(digest(p.read_bytes()) != hashes[n] for n,p in files.items()):
            raise ValueError('Software changed during archiving. Retry after the patch finishes.')
        tmp.replace(d / (key + '.zip'))
        return key
    finally:
        tmp.unlink(missing_ok=True)


def status(root):
    d = store(root)
    rows = []
    for p in sorted(d.glob('*.zip'), reverse=True):
        try:
            with ZipFile(path_for(d,p.stem)) as z:
                m = index(z)
                rows.append(dict(id=p.stem,label=m['label'],created=m['created'],count=len(m['files'])))
        except Exception:
            rows.append(dict(id=p.stem,label='Unreadable archive',invalid=True))
    return dict(archives=rows, pending=read_plan(d))


def read_plan(d):
    p = d / 'pending.json'
    return json.loads(p.read_text()) if p.exists() else None


def queue(root, key):
    d = store(root)
    if read_plan(d):
        raise ValueError('A rollback is already queued.')
    with ZipFile(path_for(d,key)) as z:
        verify(z)
    atomic(d/'pending.json', json.dumps(dict(target=key)).encode())


def settings_page(original, panel):
    start = b'<!-- Bandaoke software versions begin -->'
    end = b'<!-- Bandaoke software versions end -->'
    if start in original or end in original:
        if original.count(start) != 1 or original.count(end) != 1 or original.index(end) < original.index(start):
            raise ValueError('Incomplete backup section in Settings.')
        original = original[:original.index(start)] + original[original.index(end)+len(end):]
    main = re.search(br'<main\b[^>]*>', original, re.I)
    if main is None:
        raise ValueError('Cannot locate Settings main content.')
    return original[:main.end()] + start + panel + end + original[main.end():]


def apply(root, key):
    current = inventory(root)
    with ZipFile(path_for(store(root),key)) as z:
        # The maintenance engine must remain capable of reading older archives.
        tools = {'bandaoke_versions.py', 'versions-panel.html'}
        hashes = {n:h for n,h in verify(z)['files'].items() if n not in tools}
        current = {n:p for n,p in current.items() if n not in tools}
        page_name = 'static/settings.html'
        page = settings_page(z.read(page_name), (root/'versions-settings.inc').read_bytes())
        restored_server = bind_main_server(z.read('server.py'))
        changes = {page_name:page, 'server.py':restored_server}
        hashes.update({n:digest(data) for n,data in changes.items()})
        for n, h in hashes.items():
            p = root / n
            if p.resolve() != p or not p.resolve().is_relative_to(root):
                raise ValueError('Linked destination: ' + n)
            if n not in current or digest(p.read_bytes()) != h:
                p.parent.mkdir(parents=True,exist_ok=True)
                atomic(p, changes[n] if n in changes else z.read(n))
        for n in current.keys() - hashes.keys():
            current[n].unlink()
        after = {n:p for n,p in inventory(root).items() if n not in tools}
        if after.keys() != hashes.keys() or any(digest(p.read_bytes()) != hashes[n] for n,p in after.items()):
            raise ValueError('Restored files failed verification')
    for p in (root/'__pycache__').glob('*.pyc'):
        p.unlink(missing_ok=True)


def finish(root):
    d = store(root)
    plan = read_plan(d)
    if not plan:
        return False
    if 'undo' not in plan:
        with ZipFile(path_for(d,plan['target'])) as z:
            verify(z)
        plan['undo'] = archive(root, 'Automatic copy before rollback')
        atomic(d/'pending.json', json.dumps(plan).encode())
    try:
        apply(root,plan['target'])
    except Exception:
        apply(root,plan['undo'])
        (d/'pending.json').unlink()
        raise
    (d/'pending.json').unlink()
    return True


class ApprovalCancelled(ValueError):
    pass


def startup(root):
    global _running
    d = store(root)
    _running = exclusive(d/'running.lock')
    _running.__enter__()
    if not read_plan(d):
        start_settings_listener(root)
        return
    try:
        changed = maintenance(root, 'finish', '')
    except ApprovalCancelled:
        if (read_plan(d) or {}).get('undo'):
            raise
        start_settings_listener(root)
        print('Rollback is still queued. Starting the current software.')
        return
    if changed:
        _running.__exit__(None,None,None)
        os.execv(sys.executable,[sys.executable,*sys.argv])
    start_settings_listener(root)


def run_action(root, action, value):
    d = store(root)
    with exclusive(d/'operation.lock'):
        if action == 'archive':
            archive(root,value[:100].strip() or 'Manual archive')
        elif action == 'restore':
            queue(root,value)
        elif action == 'cancel':
            if (read_plan(d) or {}).get('undo'):
                raise ValueError('Recovery already started.')
            (d/'pending.json').unlink(missing_ok=True)
        elif action == 'finish':
            return finish(root)
        else:
            raise ValueError('Unknown action')
    return True


def protected_install(root):
    return os.name == 'nt' and any(root.is_relative_to(Path(value).resolve())
        for key in ('ProgramFiles','ProgramFiles(x86)','ProgramW6432')
        if (value := os.environ.get(key)))


def maintenance(root, action, value):
    if not protected_install(root):
        return run_action(root,action,value)
    import ctypes
    if ctypes.windll.shell32.IsUserAnAdmin():
        return run_action(root,action,value)
    # Run only the installed helper for this one operation. The web server
    # keeps its ordinary token. Arguments are passed directly to Python.
    from ctypes import wintypes as wt
    from subprocess import list2cmdline
    class ExecuteInfo(ctypes.Structure):
        _fields_ = [('size',wt.DWORD),('mask',wt.ULONG),('window',wt.HWND),
                    ('verb',wt.LPCWSTR),('file',wt.LPCWSTR),('params',wt.LPCWSTR),
                    ('directory',wt.LPCWSTR),('show',ctypes.c_int),('instance',wt.HINSTANCE),
                    ('idlist',wt.LPVOID),('classname',wt.LPCWSTR),('key',wt.HKEY),
                    ('hotkey',wt.DWORD),('icon',wt.HANDLE),('process',wt.HANDLE)]
    helper = root/'bandaoke_versions.py'
    args = list2cmdline(['-I','-S','-B',str(helper),'--maintenance',action,value])
    info = ExecuteInfo(size=ctypes.sizeof(ExecuteInfo),mask=0x40|0x100,
                       verb='runas',file=sys.executable,params=args,directory=str(root),show=1)
    shell = ctypes.WinDLL('shell32',use_last_error=True)
    kernel = ctypes.WinDLL('kernel32',use_last_error=True)
    shell.ShellExecuteExW.argtypes=[ctypes.POINTER(ExecuteInfo)]
    kernel.WaitForSingleObject.argtypes=[wt.HANDLE,wt.DWORD]
    kernel.WaitForSingleObject.restype=wt.DWORD
    kernel.GetExitCodeProcess.argtypes=[wt.HANDLE,ctypes.POINTER(wt.DWORD)]
    kernel.CloseHandle.argtypes=[wt.HANDLE]
    if not shell.ShellExecuteExW(ctypes.byref(info)):
        code=ctypes.get_last_error()
        if code == 1223:
            raise ApprovalCancelled('Windows approval cancelled. No maintenance action was started.')
        raise ctypes.WinError(code)
    try:
        if kernel.WaitForSingleObject(info.process,0xffffffff) != 0:
            raise ctypes.WinError(ctypes.get_last_error())
        result=wt.DWORD()
        if not kernel.GetExitCodeProcess(info.process,ctypes.byref(result)):
            raise ctypes.WinError(ctypes.get_last_error())
        if result.value:
            raise ValueError('Maintenance failed. See the error shown on the show PC.')
    finally:
        kernel.CloseHandle(info.process)
    return True


SERVICE = 'bandaoke-settings-backup/3'
LOCAL_PORT = 18765
API = '/api/settings/software-versions'


def start_settings_listener(root):
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    import threading
    port = int(os.environ.get('PORT','8765'))
    origins = {f'http://localhost:{port}', f'http://127.0.0.1:{port}', f'http://[::1]:{port}'}

    class LocalSettings(BaseHTTPRequestHandler):
        def permitted(self):
            return (self.path.partition('?')[0] == API and
                    self.headers.get('Host') == f'127.0.0.1:{LOCAL_PORT}' and
                    self.headers.get('Origin') in origins and
                    not any(k in self.headers for k in ('Forwarded','X-Forwarded-For',
                        'X-Forwarded-Host','X-Real-IP','CF-Connecting-IP','CF-Ray')))

        def end_headers(self):
            if self.permitted():
                self.send_header('Access-Control-Allow-Origin',self.headers['Origin'])
                self.send_header('Vary','Origin')
            super().end_headers()

        def do_OPTIONS(self):
            if not self.permitted() or self.headers.get('Access-Control-Request-Method') not in ('GET','POST'):
                return self.send_error(403)
            self.send_response(204)
            self.send_header('Access-Control-Allow-Methods','GET, POST')
            self.send_header('Access-Control-Allow-Headers','Content-Type')
            self.send_header('Content-Length','0')
            self.end_headers()

        def serve(self):
            if not self.permitted():
                return self.send_error(403)
            return request(self, root)

        do_GET = serve
        do_POST = serve

        def send(self, code, obj):
            body = json.dumps(obj).encode()
            self.send_response(code)
            self.send_header('Content-Type','application/json')
            self.send_header('Cache-Control','no-store')
            self.send_header('Content-Length',str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self,*args):
            pass

    try:
        listener = ThreadingHTTPServer(('127.0.0.1',LOCAL_PORT), LocalSettings)
        threading.Thread(target=listener.serve_forever,daemon=True,name='Bandaoke-settings-backup').start()
        print(f'Settings backup ready on 127.0.0.1:{LOCAL_PORT}',flush=True)
        return listener
    except OSError as exc:
        print(f'Settings backup unavailable on port {LOCAL_PORT}: {exc}',flush=True)



def register(server, root):
    base = server.RequestHandlerClass
    class BackupHandler(base):
        def do_GET(self):
            if self.path.partition('?')[0] == '/api/settings/software-versions':
                return handle(self, root)
            return super().do_GET()

        def do_POST(self):
            if self.path.partition('?')[0] == '/api/settings/software-versions':
                return handle(self, root)
            return super().do_POST()
    server.RequestHandlerClass = BackupHandler


def bind_main_server(source):
    marker = b'bv_recovery.register(server,ROOT)'
    if marker in source:
        return source
    anchor = re.compile(br'(?m)^( +)server\.serve_forever\(\)[ \t]*(\r?)$')
    if len(anchor.findall(source)) != 1:
        raise ValueError('Cannot identify the main show server. No files changed.')
    return anchor.sub(lambda m: m[1]+marker+m[2]+b'\n'+m.group(0),source)


def handle(h, root):
    if (not h.local_admin() or not h.mc_authorized() or h.guest_host()
        or getattr(h,'pad_role',None) or any(k in h.headers for k in
        ('Forwarded','X-Forwarded-For','X-Forwarded-Host','CF-Connecting-IP','CF-Ray'))):
        return h.send(403,dict(error='Open Settings on the show PC using localhost.'))
    if h.command == 'POST' and h.headers.get('Origin','').lower() != 'http://' + h.headers.get('Host','').lower():
        return h.send(403,dict(error='Use the Settings page on the show PC.'))
    return request(h, root)


def request(h, root):
    try:
        if h.command == 'POST':
            if h.headers.get('Content-Type','').split(';')[0] != 'application/json':
                return h.send(415,dict(error='Expected a JSON request.'))
            size=int(h.headers.get('Content-Length',0))
            if not 0 < size <= 4096:
                raise ValueError('Invalid request size')
            req=json.loads(h.rfile.read(size))
            action=req['action']
            if action == 'check':
                return h.send(200,dict(service=SERVICE,root=str(root)))
            if action not in ('archive','restore','cancel'):
                raise ValueError('Unknown action')
            value = str(req.get('label',''))[:100] if action == 'archive' else str(req.get('id',''))
            maintenance(root,action,value)
        result=dict(status(root),service=SERVICE,root=str(root))
    except Exception as e:
        return h.send(409, dict(error=str(e)))
    return h.send(200,result)

if __name__ == '__main__' and sys.argv[1:2] == ['--maintenance']:
    try:
        run_action(Path(__file__).resolve().parent, sys.argv[2], sys.argv[3])
    except Exception as exc:
        import ctypes
        ctypes.windll.user32.MessageBoxW(None,str(exc),'Bandaoke maintenance failed',0x10)
        sys.exit(1)
