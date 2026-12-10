"""Loopback-only timing input for the local Bandaoke playback owner."""
import io
import json
import math
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

port = 0

def align(flow, sampled_ms):
    """Advance a playing position from PC sample time to server receipt time."""
    if not flow.get('playing') or not isinstance(sampled_ms, (int, float)):
        return
    age = time.time() - sampled_ms / 1000
    pos, rate = flow.get('position'), flow.get('rate')
    if (0 <= age <= 10 and isinstance(pos,(int,float)) and isinstance(rate,(int,float))
            and math.isfinite(pos) and 0 < rate < 8):
        flow['position'] = pos + age * rate

def start(main_port, console, publish, authorized):
    global port
    class Timing(BaseHTTPRequestHandler):
        pad_role = None
        def local_admin(self): return True
        def guest_host(self): return False
        def mc_authorized(self):
            # The loopback timing endpoint has already validated the exact
            # local Origin and Host. Each operation also checks playback owner.
            return bool(getattr(self, 'approved_origin', None))
        def log_message(self,*args): pass
        def send(self, code, obj):
            body = json.dumps(obj).encode()
            self.send_response(code)
            if getattr(self,'approved_origin',None):
                self.send_header('Access-Control-Allow-Origin',self.approved_origin)
                self.send_header('Access-Control-Allow-Credentials','true')
            self.send_header('Cache-Control','no-store')
            self.send_header('Content-Type','application/json')
            self.send_header('Content-Length',str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        def do_POST(self):
            origin = self.headers.get('Origin','')
            main_hosts = {f'http://localhost:{main_port}',f'http://127.0.0.1:{main_port}'}
            if origin not in main_hosts:
                return self.send(403,{})
            host = urlsplit(origin).hostname
            if self.headers.get('Host') != f'{host}:{self.server.server_port}':
                return self.send(403,{})
            if any(k in self.headers for k in ('Forwarded','X-Forwarded-For','X-Forwarded-Host','CF-Connecting-IP','CF-Ray')):
                return self.send(403,{})
            self.approved_origin = origin
            if not self.mc_authorized(): return self.send(403,{})
            if self.path not in ('/sync','/flow'): return self.send(404,{})
            try:
                size = int(self.headers.get('Content-Length','0'))
                limit = 2000000 if self.path=='/sync' else 16384
                if not 0<size<=limit: return self.send(400,{})
                raw=self.rfile.read(size)
                data=json.loads(raw)
                if self.path=='/sync':
                    code,reply=console.accept_update('sync',data)
                    return self.send(code,reply)
                if data.get('action') not in ('flow-update', 'heartbeat', 'stage-check'): return self.send(400,{})
                # Delegate owner checking, flow storage and wakeup to the main handler.
                self.headers.replace_header('Host',urlsplit(origin).netloc)
                self.rfile, old_reader = io.BytesIO(raw), self.rfile
                try: return publish(self)
                finally: self.rfile=old_reader
            except (TypeError,ValueError,KeyError,AttributeError):
                return self.send(400,{})
    try:
        listener=ThreadingHTTPServer(('127.0.0.1',0),Timing)
    except OSError:
        return
    port=listener.server_port
    threading.Thread(target=listener.serve_forever,daemon=True,name='PC-timing').start()
# v95-pc-transport-control-v1
