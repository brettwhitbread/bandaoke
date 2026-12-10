"""Standalone LAN listeners for the Musician, Guest and Kiosk pages."""
from contextlib import ExitStack, contextmanager
from http.server import ThreadingHTTPServer
import hmac
import ipaddress
import json
from pathlib import Path
import socket
import tempfile
import threading
import time
from urllib.parse import parse_qs, urlsplit


PAGES = {'musician': '/musician', 'guest': '/guest', 'kiosk': '/kiosk'}
PORT_OFFSETS = {'musician': 10, 'guest': 11, 'kiosk': 12}
CATALOG_ASSETS = {
    '/static/style.css', '/static/common.js', '/static/catalog.js',
    '/static/operator_v24.css',
}
CATALOG_READS = {'/api/songs', '/api/lineup', '/api/crowd/status'}
GET_ROUTES = {
    'guest': CATALOG_ASSETS | CATALOG_READS | {
        '/guest', '/static/guest.html', '/api/guest/requests', '/api/push/config',
        '/manifest.webmanifest', '/push-sw.js', '/static/push-sw.js',
        '/static/apple-touch-icon.png', '/static/icon-192.png', '/static/icon-512.png',
    },
    'kiosk': CATALOG_ASSETS | CATALOG_READS | {
        '/kiosk', '/kiosk-login', '/api/kiosk/status',
    },
    'musician': {
        '/musician', '/api/operator/events', '/api/operator/musician-song',
        '/api/operator/team-chat', '/static/team_dock_v13.css',
        '/static/operator_stream_v70.js', '/static/leader_frame.js',
        '/static/headphone_sources_v18.js', '/static/output_channels_v14.js',
        '/static/pad_flow_v18.js', '/static/team_chat_v13.js',
        '/static/leader_loading_v28.css', '/static/layout_v25.css',
        '/static/layout_v26.css', '/static/layout_v27.css',
        '/static/operator_v24.css', '/static/mixer_v36.css',
        '/static/alive-gp-corrected.json', '/static/show_sections.js',
    },
}
POST_ROUTES = {
    'guest': {'/api/action', '/api/guest/reply'},
    'kiosk': {'/api/action', '/api/kiosk/login', '/api/kiosk/logout'},
    'musician': {'/api/operator/show-remote', '/api/operator/team-chat'},
}
FLOW_FIELDS = (
    'song', 'revision', 'position', 'playing', 'rate', 'bpm', 'key',
    'audio', 'pad', 'queue', 'frameAt', 'transport', 'preRoll', 'startAt', 'serverAt',
)
LAN_NETWORKS = tuple(map(ipaddress.IPv4Network, (
    '10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16',
    '169.254.0.0/16', '127.0.0.0/8',
)))


def lan_address(address):
    try:
        parsed = ipaddress.IPv4Address(address)
    except (TypeError, ValueError):
        return False
    return any(parsed in network for network in LAN_NETWORKS)


def musician_flow(flow):
    if flow is None:
        return None
    return {key: flow[key] for key in FLOW_FIELDS if key in flow}


def links(handler):
    addresses = set()
    try:
        addresses.update(socket.gethostbyname_ex(socket.gethostname())[2])
    except OSError:
        pass
    # The OS routing table can identify the active interface without a packet exchange.
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as route:
            route.connect(('192.0.2.1', 9))
            addresses.add(route.getsockname()[0])
    except OSError:
        pass
    addresses = sorted(ip for ip in addresses if lan_address(ip) and not ip.startswith('127.'))
    if lan_address(handler.client_address[0]) and not handler.client_address[0].startswith('127.'):
        host = handler.headers.get('Host', '').partition(':')[0]
        if lan_address(host) and not host.startswith('127.') and host not in addresses:
            addresses.insert(0, host)
    if not addresses:
        addresses = ['127.0.0.1']
    return {
        role: [f'http://{host}:{port}{PAGES[role]}' for host in addresses]
        for role, port in handler.server.pad_ports.items()
    }


def pad_handler(base, role):
    class PadHandler(base):
        pad_role = role

        def mc_authorized(self):
            return False

        def local_admin(self):
            return False

        def guest_host(self):
            return role == 'guest'

        def end_headers(self):
            self.send_header('X-Frame-Options', 'DENY')
            super().end_headers()

        def allowed(self):
            host, separator, port = self.headers.get('Host', '').rpartition(':')
            forwarded = ('Forwarded', 'X-Forwarded-For', 'X-Forwarded-Host',
                         'X-Real-IP', 'CF-Connecting-IP', 'CF-Ray')
            return (
                lan_address(self.client_address[0])
                and bool(separator) and port == str(self.server.server_port)
                and (host == 'localhost' or lan_address(host))
                and not any(header in self.headers for header in forwarded)
            )

        def do_GET(self):
            if not self.allowed():
                return self.send(403, {'error': 'Connect directly to the show PC on the local network'})
            if not self.path.startswith('/') or self.path.startswith('//'):
                return self.send(404, {'error': 'Page unavailable on this pad address'})
            target = urlsplit(self.path)
            path = target.path
            if path == '/':
                self.send_response(302)
                self.send_header('Location', PAGES[role])
                self.send_header('Cache-Control', 'no-store')
                self.end_headers()
                return
            if role == 'musician' and path == '/musician/aux2.js':
                return aux2_script(self)
            if role == 'musician' and path == '/musician/aux2':
                return mix_profiles(self)
            if path not in GET_ROUTES[role] or target.netloc or target.scheme:
                return self.send(404, {'error': 'Page unavailable on this pad address'})
            if path == '/api/operator/events' and parse_qs(target.query).get('topic') != ['clock']:
                return self.send(404, {'error': 'Stream unavailable on this pad address'})
            if role == 'musician' and path == '/musician':
                self.path = '/static/musician_new.html' + ('?' + target.query if target.query else '')
            return super().do_GET()

        def do_POST(self):
            if not self.allowed():
                return self.send(403, {'error': 'Connect directly to the show PC on the local network'})
            is_aux2 = role == 'musician' and self.path == '/musician/aux2'
            if not is_aux2 and self.path not in POST_ROUTES[role]:
                return self.send(404, {'error': 'Action unavailable on this pad address'})
            if self.headers.get('Origin') != 'http://' + self.headers.get('Host'):
                return self.send(403, {'error': 'Use the pad page to submit this action'})
            if is_aux2:
                return mix_adjust(self)
            return super().do_POST()

    return PadHandler


@contextmanager
def serve_pads(main_server, base):
    main_server.pad_ports = {}
    with ExitStack() as stack:
        for role, offset in PORT_OFFSETS.items():
            port = main_server.server_port + offset
            try:
                server = stack.enter_context(
                    ThreadingHTTPServer(('0.0.0.0', port), pad_handler(base, role))
                )
            except (OSError, OverflowError) as error:
                print(f'Bandaoke {role.title()} pad unavailable on port {port}: {error}')
                continue
            thread = threading.Thread(target=server.serve_forever, daemon=True,
                                      name=f'bandaoke-{role}-pad')
            thread.start()
            stack.callback(server.shutdown)
            main_server.pad_ports[role] = port
            print(f'Bandaoke {role.title()} pad on port {port}')
        yield


def aux2_config():
    from runtime_v53 import data_root
    config = json.loads((data_root(Path(__file__).resolve().parent) / 'sq_aux2.json').read_text(encoding='utf-8-sig'))

    return validate_aux2(config)


def validate_aux2(config):
    address = config['ip']
    channel = config.get('midi_channel', 1)
    pin = config['pin']
    inputs = config['inputs']
    if not isinstance(address, str) or not lan_address(address) or ipaddress.ip_address(address).is_loopback:
        raise ValueError('Enter the SQ network IP in sq_aux2.json')
    if type(channel) is not int or not 1 <= channel <= 16:
        raise ValueError('The SQ MIDI channel must be 1–16')
    if not isinstance(pin, str) or not pin.isascii() or not pin.isdecimal() or not 6 <= len(pin) <= 12:
        raise ValueError('Set a 6–12 digit Aux 2 PIN')
    if not isinstance(inputs, dict) or not inputs:
        raise ValueError('Configure at least one SQ input for Aux 2')
    for number, name in inputs.items():
        if number not in {str(i) for i in range(1, 49)} or not isinstance(name, str) or not name.strip():
            raise ValueError('Use SQ input numbers 1–48 and nonempty labels')
    return address, channel, pin, inputs



def aux2_script(handler):
    handler.send_response(200)
    handler.send_header('Content-Type', 'application/javascript; charset=utf-8')
    handler.send_header('Cache-Control', 'no-store')
    handler.send_header('Content-Length', str(len(AUX2_SCRIPT)))
    handler.end_headers()
    handler.wfile.write(AUX2_SCRIPT)


AUX2_SCRIPT = b'(function () {\n  if (location.pathname !== \'/musician\' || document.getElementById(\'myMixToggle\')) return;\n\n  var root = document.createElement(\'div\');\n  root.id = \'myMixDrawer\';\n  root.innerHTML = \'<style>\' + "#myMixToggle{position:absolute!important;right:100%;inset-inline-end:100%;top:50%;transform:translateY(-50%);width:40px;height:72px;padding:0!important;margin:0!important;display:grid!important;place-items:center;background:#202630!important;color:#fff!important;border:1px solid #697281!important;border-right:0!important;border-radius:9px 0 0 9px!important;font:32px/1 system-ui!important;cursor:pointer;touch-action:manipulation}\\n#myMixPanel [hidden]{display:none!important}\\n#myMixPanel button,#myMixPanel select,#myMixPanel input[type=password]{min-height:35px}\\n#myMixPanel button:focus-visible,#myMixToggle:focus-visible,#myMixPanel input:focus-visible{outline:2px solid #77d7fd;outline-offset:2px}\\n#myMixPanel form label{display:block;margin:6px 0}\\n#myMixPanel form label>*{display:block;margin-top:2px}\\n#myMixHeading{display:flex;align-items:center;justify-content:space-between;gap:8px}\\n#myMixTitle{font:700 16px/1.2 system-ui}\\n#myMixStatus,#myMixMeterStatus{color:#b6c4d1;font-size:12px;margin:3px 0}\\n#myMixList:focus-visible{outline:1px solid #77d7fd;outline-offset:-1px}\\n.myMixStrip{flex:0 0 79px;box-sizing:border-box;display:flex;flex-direction:column;align-items:center;gap:4px;background:#242b36;border:1px solid #3e4959;border-radius:6px;padding:5px 3px}\\n.myMixStrip.is-hidden{border-style:dashed}\\n.myMixLabel{display:grid;place-content:center;min-height:28px;width:100%;text-align:center;overflow-wrap:anywhere;color:#f8fbff;font:600 12px/1.08 system-ui}\\n.myMixChannel{font:11px/1.15 system-ui;color:#c3d0dd}\\n.myMixControl{height:var(--travel);width:63px;position:relative;background:#1c222c;border-radius:3px}\\n.myMixScale{position:absolute;top:7px;bottom:7px;left:11px;width:7px;background:repeating-linear-gradient(to bottom,#7a899b 0 1px,transparent 1px calc(12.5% - .2px))}\\n#myMixList .myMixFader{box-sizing:border-box;position:absolute;left:24px;top:50%;width:var(--travel);height:28px;min-height:0;max-width:none;padding:0;margin:0;border:0;border-radius:0;background:transparent;appearance:none;-webkit-appearance:none;transform:translate(-50%,-50%) rotate(-90deg);touch-action:none;cursor:ns-resize}\\n.myMixFader::-webkit-slider-runnable-track{height:5px;background:#090c12;border:1px solid #485261;border-radius:4px}\\n.myMixFader::-moz-range-track{height:4px;background:#090c12;border:1px solid #485261;border-radius:4px}\\n.myMixFader::-webkit-slider-thumb{-webkit-appearance:none;box-sizing:border-box;width:16px;height:27px;margin-top:-12px;border:1px solid #bac5d2;border-radius:3px;background:linear-gradient(90deg,#657282 0%,#c4cfdb 35%,#f8fbff 43%,#131922 47% 55%,#f2f7fc 58%,#758494 100%);box-shadow:0 2px 4px #0009}\\n.myMixFader::-moz-range-thumb{box-sizing:border-box;width:16px;height:27px;border:1px solid #bac5d2;border-radius:3px;background:linear-gradient(90deg,#657282 0%,#c4cfdb 35%,#f8fbff 43%,#131922 47% 55%,#f2f7fc 58%,#758494 100%);box-shadow:0 2px 4px #0009}\\n.myMixFader:disabled{opacity:.42;cursor:default}\\n.myMixMeter{position:absolute;top:3px;bottom:3px;right:7px;width:11px;overflow:hidden;background:#0b1016;border:1px solid #475362;border-radius:2px}\\n.myMixMeterBar{position:absolute;inset:0;background:linear-gradient(to top,#0e9e6d 0%,#69de82 69%,#f9c04d 83%,#ed6258 100%);clip-path:inset(100% 0 0);transition:clip-path .12s linear}\\n.myMixMeter::after{content:\'\';position:absolute;inset:0;background:repeating-linear-gradient(to top,transparent 0 5px,#0b1016 5px 6px);pointer-events:none}\\n#myMixVisibility label{display:block;padding:5px 0}\\n#myMixVisibility input[type=checkbox]{vertical-align:middle;width:18px;height:18px;margin-right:8px}\\n@media(prefers-reduced-motion:reduce){#myMixDrawer,#myMixPanel,.myMixMeterBar{transition:none}}\\n#myMixDrawer{position:fixed;z-index:10030;top:0;right:0;bottom:auto;width:40vw;height:100vh;height:100dvh;color:#f1f3f6;text-align:left;transform:translateX(100%);transition:transform .22s ease}\\n#myMixDrawer.open{transform:translateX(0)}\\n#myMixPanel{box-sizing:border-box;width:100%;height:100%;max-height:none;display:flex;flex-direction:column;overflow:hidden;overscroll-behavior:contain;background:#151922;border:1px solid #515b6b;border-radius:8px 0 0 8px;padding:7px 6px;padding-top:max(7px,env(safe-area-inset-top));padding-bottom:max(7px,env(safe-area-inset-bottom));box-shadow:-8px 0 26px #0009;visibility:hidden;transition:visibility 0s linear .22s}\\n#myMixDrawer.open #myMixPanel{visibility:visible;transition-delay:0s}\\n#myMixPanel [hidden]{display:none!important}\\n#myMixHeading,#myMixStatus,#myMixMeterStatus,#myMixTools{flex:none}\\n#myMixTitle{display:block;width:100%;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}\\n#myMixStatus,#myMixMeterStatus{display:block;min-height:15px;line-height:15px;margin:2px 0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}\\n#myMixStatus:empty,#myMixMeterStatus:empty{display:block}\\n#myMixTools{display:grid;grid-template-columns:minmax(0,1fr) auto;grid-template-rows:32px 30px;grid-template-areas:\\"edit nav\\" \\"reveal reveal\\";gap:3px;margin:2px 0}\\n#myMixEdit{grid-area:edit}\\n#myMixReveal{grid-area:reveal}\\n#myMixScrollTools{grid-area:nav;display:flex;gap:3px;margin:0}\\n#myMixTools button{min-height:0;min-width:0;padding:2px 4px;white-space:normal;line-height:1.05;font-size:11px}\\n#myMixScrollTools button{width:23px;font-size:17px}\\n#myMixPanel form{min-height:0;overflow:auto;overscroll-behavior:contain}\\n#myMixPanel form select,#myMixPanel form input,#myMixPanel form button{box-sizing:border-box;max-width:100%;width:100%}\\n#myMixList{flex:1 1 0;min-height:0;box-sizing:border-box;display:flex;align-items:stretch;gap:5px;overflow-x:auto;overflow-y:hidden;touch-action:pan-x;overscroll-behavior:contain;-webkit-overflow-scrolling:touch;padding:1px 1px 6px;scrollbar-color:#798698 #272e3b}\\n.myMixStrip{min-height:0;max-height:100%;align-self:stretch}\\n.myMixLabel{box-sizing:border-box;flex:0 0 29px;min-height:0;overflow:hidden}\\n.myMixChannel{flex:0 0 12px;font-size:10px;white-space:nowrap;line-height:12px}\\n.myMixControl{flex:1 1 0;min-height:0;height:auto;container-type:size}\\n#myMixList .myMixFader{width:var(--throw,96px)}\\n@supports (width:100cqh){#myMixList .myMixFader{width:100cqh}}\\n#myMixVisibility{min-height:0;flex:1 1 0;display:flex;flex-direction:column;overflow:hidden;gap:3px;padding:0}\\n#myMixChecks{flex:1 1 0;min-height:0;overflow:auto;touch-action:pan-y;overscroll-behavior:contain}\\n#myMixChecks label{overflow-wrap:anywhere}\\n#myMixVisibility button{flex:none;min-height:28px;padding:1px 4px}\\n@media(min-width:850px){#myMixTools{grid-template-columns:auto minmax(0,1fr) auto;grid-template-rows:34px;grid-template-areas:\\"edit reveal nav\\"}#myMixTools button{padding:2px 8px;font-size:12px}#myMixScrollTools button{width:34px;font-size:18px}}\\n@media(max-height:390px){#myMixPanel{padding:4px}#myMixStatus,#myMixMeterStatus{margin:0;font-size:10px;line-height:12px;min-height:12px}#myMixTools button{height:100%}#myMixStrip{gap:2px}}\\n@media(max-height:390px) and (max-width:849px){#myMixTools{grid-template-rows:24px 22px}}\\n@media(max-height:390px) and (min-width:850px){#myMixTools{grid-template-rows:24px}}\\n\\n#myMixHeading{display:block;padding-bottom:3px}\\n#myMixTitle{box-sizing:border-box;width:100%;height:35px;padding:3px 20px 3px 6px;border:1px solid #794361;border-radius:5px;background:#272030;color:#fff;font:700 13px/1.2 system-ui}\\n#myMixLogin{flex:none;padding-bottom:4px}\\n#myMixLogin button{margin-top:3px}\\n#myMixEditHeading{display:flex;align-items:center;justify-content:space-between;gap:3px;flex:none}\\n#myMixEditHeading strong{font:600 12px/1.1 system-ui}\\n#myMixEditHeading button{min-width:38px}\\n.myMixStrip{flex-basis:85px;--cap-height:64px}\\n.myMixLabel{display:-webkit-box;-webkit-box-orient:vertical;-webkit-line-clamp:2;flex-basis:34px;padding:3px 2px;background:#35243a;border:1px solid #70425e;border-radius:4px;color:#ffe8f5;text-align:center;overflow-wrap:anywhere;font:700 12px/1.08 system-ui}\\n.myMixControl{--knob-width:29px}\\n.myMixControl:focus-within{outline:1px solid #ee7db9;outline-offset:2px}\\n#myMixList .myMixFader{opacity:0;z-index:2;width:var(--throw,96px)}\\n@supports(width:100cqh){#myMixList .myMixFader{width:100cqh}}\\n.myMixFader::-webkit-slider-thumb{width:var(--cap-height);height:var(--knob-width);margin-top:-13px}\\n.myMixFader::-moz-range-thumb{width:var(--cap-height);height:var(--knob-width)}\\n.myMixSlot{position:absolute;top:2px;left:21px;bottom:2px;width:6px;background:#0d1018;border:1px solid #555361;border-radius:6px}\\n.myMixCap{position:absolute;z-index:1;top:calc(var(--fader-top,100%) + var(--fader-offset,-.5) * var(--cap-height));left:24px;width:var(--knob-width);height:var(--cap-height);box-sizing:border-box;transform:translate(-50%,-50%);border:1px solid #d7b8cf;border-radius:5px;background:repeating-linear-gradient(to bottom,transparent 0 6px,#30223155 6px 7px,transparent 7px 9px),linear-gradient(to right,#827485,#dfc9dc 19%,#ffe3f3 44%,#f8d1e9 55%,#9e839b 85%,#6a596a);box-shadow:0 2px 5px #0009;pointer-events:none}\\n.myMixCap::after{content:\'\';position:absolute;top:50%;left:2px;right:2px;height:2px;background:#281b2f;transform:translateY(-1px)}\\n.myMixFader:disabled + .myMixCap{opacity:.55}\\n.myMixMeter{right:5px;width:12px;border-color:#794361;background:linear-gradient(to top,#32ce70 0 42.857%,#f1d34d 42.857% 85.714%,#ef435b 85.714% 100%)}\\n.myMixMeterBar{top:0;right:0;bottom:auto;left:0;height:100%;background:#170f1e;clip-path:none;transition:none}\\n.myMixMeter::after{background:repeating-linear-gradient(to top,transparent 0 5px,#170f1e 5px 6px)}\\n@media(max-height:300px){.myMixStrip{--cap-height:43px}.myMixLabel{flex-basis:25px;padding:1px;font-size:11px}}\\n@media(prefers-reduced-motion:reduce){.myMixMeterBar{transition:none}}\\n\\n#myMixDrawer.open{z-index:2147483647}\\n.myMixMeter{right:9px}\\n.myMixInputMeter{position:absolute;top:3px;bottom:3px;right:4px;width:3px;overflow:hidden;border-radius:1px;background:#343544}\\n.myMixInputLine{position:absolute;bottom:0;left:0;width:100%;height:0;background:#e5ecfc}\\n" + \'</style>\' +\n    \'<button id="myMixToggle" type="button" aria-controls="myMixPanel" aria-expanded="false" aria-label="Open My Mix">\xe2\x80\xb9</button>\' +\n    \'<section id="myMixPanel" aria-labelledby="myMixTitle" aria-hidden="true">\' +\n    \'<div id="myMixHeading"><select id="myMixTitle" aria-label="My Mix. Choose a monitor mix."><option value="">Choose mix</option></select></div>\' +\n    \'<form id="myMixLogin" hidden>\' +\n    \'<label>Monitor PIN <input type="password" inputmode="numeric" pattern="[0-9]{6,12}" maxlength="12" required></label>\' +\n    \'<button type="submit">Open mix</button></form>\' +\n    \'<p id="myMixStatus" role="status"></p>\' +\n    \'<div id="myMixTools" hidden><button type="button" id="myMixEdit">Edit channels</button>\' +\n    \'<button type="button" id="myMixReveal" aria-pressed="false" hidden>Show hidden</button>\' +\n    \'<div id="myMixScrollTools"><button type="button" id="myMixLeft" aria-label="Scroll to previous faders">\xe2\x80\xb9</button>\' +\n    \'<button type="button" id="myMixRight" aria-label="Scroll to more faders">\xe2\x80\xba</button></div></div>\' +\n    \'<p id="myMixMeterStatus" title="Aux send estimate and input level."></p>\' +\n    \'<div id="myMixVisibility" hidden><div id="myMixEditHeading"><strong>Edit channels</strong>\' +\n    \'<button type="button" id="myMixEditClose">Close</button></div><div id="myMixChecks"></div>\' +\n    \'<button type="button" id="myMixAll">Show all</button></div>\' +\n    \'<div id="myMixList" tabindex="0" aria-label="Monitor faders. Scroll across for more channels."></div></section>\';\n  document.body.appendChild(root);\n  function get(id) { return document.getElementById(id); }\n  var panel = get(\'myMixPanel\'), login = get(\'myMixLogin\'), title = get(\'myMixTitle\');\n  var select = title, field = login.querySelector(\'input\');\n  var status = get(\'myMixStatus\'), list = get(\'myMixList\');\n  var visibility = get(\'myMixVisibility\'), checks = get(\'myMixChecks\');\n  var edit = get(\'myMixEdit\');\n  var toggle = get(\'myMixToggle\'), tools = get(\'myMixTools\'), reveal = get(\'myMixReveal\');\n  var meterStatus = get(\'myMixMeterStatus\');\n  var profile = \'\', pin = \'\', timer, busy = false, dragging = false, editing = false;\n  var opened = false, showHidden = false, meterToken = \'\', meterTimer, meterBusy = false;\n  var current = null, levels = {}, rows = {}, meters = {}, lastRender = \'\', pendingLevel = null, revision = 0;\n  var faderTimer, nextWrite = 0, activeFader = null, visibilityQueue = {}, visibilityBusy = false;\n  var meterTargets = {}, meterDrawn = {}, meterFrame = 0, meterTime = 0;\n  var overlayObserver;\n  function keepDrawerAboveDiagnostics() {\n    if (!opened) return;\n    for (var peer = root.nextElementSibling; peer; peer = peer.nextElementSibling) {\n      if (window.getComputedStyle(peer).zIndex !== \'2147483647\') continue;\n      var focus = document.activeElement;\n      document.body.appendChild(root);\n      if (focus && root.contains(focus) && document.activeElement !== focus) {\n        focus.focus({preventScroll:true});\n      }\n      break;\n    }\n  }\n  if (typeof MutationObserver === \'function\') {\n    overlayObserver = new MutationObserver(keepDrawerAboveDiagnostics);\n  }\n  var taper = [[0,-90],[125,-40],[250,-30],[375,-20],[500,-10],[625,-5],[780,0],[900,5],[1000,10]];\n\n  function interpolate(value, from, to) {\n    for (var i = 1; i < taper.length; i++) {\n      var low = taper[i - 1], high = taper[i];\n      if (value <= high[from]) {\n        var ratio = Math.max(0, (value - low[from]) / (high[from] - low[from]));\n        return low[to] + ratio * (high[to] - low[to]);\n      }\n    }\n    return taper[taper.length - 1][to];\n  }\n\n  function queueFader(input, fader, final) {\n    var db = Math.round(interpolate(Number(fader.value), 0, 1) * 10) / 10;\n    pendingLevel = {input:input, db:db, revision:revision};\n    scheduleFader(final);\n  }\n\n  function scheduleFader(final) {\n    if (!pendingLevel || busy || !opened || !current) return;\n    clearTimeout(faderTimer);\n    faderTimer = setTimeout(function () {\n      if (busy || !opened || !pendingLevel) return;\n      var change = pendingLevel;\n      pendingLevel = null;\n      if (change.revision !== revision || typeof levels[change.input] !== \'number\') return;\n      if (Math.abs(levels[change.input] - change.db) < .05) { render(); return; }\n      nextWrite = Date.now() + 90;\n      request(\'level\', change);\n    }, final ? 0 : Math.max(0, nextWrite - Date.now()));\n  }\n  function http(method, path, body, callback) {\n    var xhr = new XMLHttpRequest();\n    xhr.open(method, path, true);\n    xhr.timeout = body && body.action === \'meters\' ? 1000 : 17000;\n    xhr.onload = function () {\n      try { var data = JSON.parse(xhr.responseText); }\n      catch (error) { return callback(\'My Mix returned an invalid reply.\', null, xhr.status); }\n      callback(xhr.status === 200 ? \'\' : data.error || \'My Mix unavailable.\', data, xhr.status);\n    };\n    xhr.onerror = xhr.ontimeout = function () { callback(\'My Mix connection unavailable.\'); };\n    if (body) xhr.setRequestHeader(\'Content-Type\', \'application/json\');\n    xhr.send(body ? JSON.stringify(body) : null);\n  }\n\n  function schedule() {\n    clearTimeout(timer);\n    if (opened && pin && !editing) {\n      timer = setTimeout(function () {\n        if (dragging || busy || pendingLevel || visibilityBusy) schedule();\n        else request(\'state\');\n      }, 4200);\n    }\n  }\n\n  function showPin(focus) {\n    login.hidden = !select.value;\n    if (focus && !login.hidden) field.focus();\n  }\n\n  function populate() {\n    var chosen = profile;\n    select.disabled = true;\n    login.hidden = true;\n    status.textContent = \'Loading mixes\xe2\x80\xa6\';\n    http(\'GET\', \'/musician/aux2\', null, function (error, data) {\n      select.disabled = false;\n      if (error) { status.textContent = error; status.title = error; return; }\n      select.textContent = \'\';\n      var placeholder = document.createElement(\'option\');\n      placeholder.value = \'\';\n      placeholder.textContent = \'Choose mix\';\n      select.appendChild(placeholder);\n      if (!data.profiles.length) {\n        status.textContent = \'Add a musician and mix in Bandaoke Settings on the show PC.\';\n        status.title = status.textContent;\n        return;\n      }\n      status.textContent = \'\'; status.title = \'\';\n      data.profiles.forEach(function (item) {\n        var option = document.createElement(\'option\');\n        option.value = item.id;\n        option.textContent = item.name + (item.aux ? \' \xc2\xb7 Aux \' + item.aux : \'\');\n        select.appendChild(option);\n      });\n      select.value = chosen || \'\';\n      showPin(false);\n    });\n  }\n\n  function resizeFaders() {\n    if (window.CSS && window.CSS.supports(\'width\', \'100cqh\')) return;\n    var control = list.querySelector(\'.myMixControl\');\n    if (control && control.clientHeight > 0) {\n      list.style.setProperty(\'--throw\', control.clientHeight + \'px\');\n    }\n  }\n  window.addEventListener(\'resize\', resizeFaders);\n  if (typeof ResizeObserver === \'function\') {\n    var bankObserver = new ResizeObserver(resizeFaders);\n    bankObserver.observe(list);\n  }\n\n  function render() {\n    if (!current || dragging || editing) return;\n    var hiddenCount = current.channels.filter(function (item) {\n      return current.hidden.indexOf(item.input) >= 0;\n    }).length;\n    reveal.hidden = hiddenCount === 0;\n    reveal.textContent = (showHidden ? \'Hide again\' : \'Show hidden\') + \' (\' + hiddenCount + \')\';\n    reveal.setAttribute(\'aria-pressed\', String(showHidden));\n    var visible = current.channels.filter(function (item) {\n      return showHidden || current.hidden.indexOf(item.input) < 0;\n    });\n    var signature = JSON.stringify([visible, current.hidden]);\n    if (signature !== lastRender) {\n      lastRender = signature;\n      var scroll = list.scrollLeft;\n      list.textContent = \'\';\n      rows = {};\n      meters = {};\n      visible.forEach(function (item) {\n        var row = document.createElement(\'div\'), label = document.createElement(\'label\');\n        var channel = document.createElement(\'span\'), control = document.createElement(\'div\');\n        var fader = document.createElement(\'input\'), scale = document.createElement(\'span\');\n        var slot = document.createElement(\'span\'), cap = document.createElement(\'span\');\n        var meter = document.createElement(\'span\'), bar = document.createElement(\'span\');\n        var inputMeter = document.createElement(\'span\'), inputLine = document.createElement(\'span\');\n        var hidden = current.hidden.indexOf(item.input) >= 0;\n        row.className = \'myMixStrip\' + (hidden ? \' is-hidden\' : \'\');\n        label.className = \'myMixLabel\'; label.textContent = item.name; label.title = item.name;\n        label.htmlFor = \'myMixFader\' + item.input;\n        channel.className = \'myMixChannel\'; channel.textContent = \'CH \' + item.input + (hidden ? \' \xc2\xb7 hidden\' : \'\');\n        control.className = \'myMixControl\'; scale.className = \'myMixScale\';\n        slot.className = \'myMixSlot\'; cap.className = \'myMixCap\';\n        slot.setAttribute(\'aria-hidden\',\'true\'); cap.setAttribute(\'aria-hidden\',\'true\');\n        fader.id = label.htmlFor; fader.className = \'myMixFader\';\n        fader.type = \'range\'; fader.min = 0; fader.max = 1000; fader.step = 1; fader.value = 0;\n        fader.disabled = true;\n        fader.setAttribute(\'aria-orientation\', \'vertical\');\n        meter.className = \'myMixMeter\'; meter.setAttribute(\'aria-hidden\', \'true\');\n        bar.className = \'myMixMeterBar\'; meter.appendChild(bar);\n        meter.title = \'Estimated signal sent to your aux\';\n        inputMeter.className = \'myMixInputMeter\'; inputLine.className = \'myMixInputLine\';\n        inputMeter.setAttribute(\'aria-hidden\',\'true\');\n        inputMeter.title = \'Input signal\';\n        inputMeter.appendChild(inputLine);\n        control.appendChild(scale); control.appendChild(slot); control.appendChild(fader);\n        control.appendChild(cap); control.appendChild(meter); control.appendChild(inputMeter);\n        row.appendChild(label); row.appendChild(control); row.appendChild(channel); list.appendChild(row);\n        rows[item.input] = fader;\n        meters[item.input] = {sendMask:bar, inputLine:inputLine};\n        function release() { dragging = false; activeFader = null; }\n        // Tap sets the send. Horizontal travel moves the bank without sending a level.\n        var gesture = null;\n        control.style.touchAction = \'none\';\n        fader.style.pointerEvents = \'none\';\n        function setFromY(y) {\n          var box = control.getBoundingClientRect(), knob = cap.getBoundingClientRect().height;\n          var fraction = (box.bottom - y - knob / 2) / Math.max(1, box.height - knob);\n          fader.value = Math.round(1000 * Math.min(1, Math.max(0, fraction)));\n          fader.oninput();\n        }\n        control.onpointerdown = function(e) {\n          if (e.button !== 0 || gesture) return;\n          e.preventDefault();\n          gesture = {id:e.pointerId, x:e.clientX, y:e.clientY, offset:list.scrollLeft, axis:\'\'};\n          control.setPointerCapture(e.pointerId);\n        };\n        control.onpointermove = function(e) {\n          if (!gesture || e.pointerId !== gesture.id) return;\n          var dx=e.clientX-gesture.x, dy=e.clientY-gesture.y;\n          if (!gesture.axis && Math.max(Math.abs(dx),Math.abs(dy)) >= 6)\n            gesture.axis = Math.abs(dx)>Math.abs(dy) ? \'scroll\' : \'adjust\';\n          if (gesture.axis === \'scroll\') list.scrollLeft = gesture.offset-dx;\n          if (gesture.axis === \'adjust\' && !fader.disabled) {\n            dragging=true; activeFader=item.input; setFromY(e.clientY);\n          }\n        };\n        control.onpointerup = function(e) {\n          if (!gesture || e.pointerId !== gesture.id) return;\n          if (gesture.axis !== \'scroll\' && !fader.disabled) {setFromY(e.clientY);fader.onchange();}\n          gesture=null;release();\n        };\n        control.onpointercancel = control.onlostpointercapture = function(){gesture=null;release();};\n        fader.onpointerdown = function () { dragging = true; activeFader = item.input; };\n        fader.onpointerup = fader.onpointercancel = fader.onblur = release;\n        fader.oninput = function () {\n          positionCap(fader);\n          if (typeof levels[item.input] === \'number\') queueFader(item.input, fader, false);\n        };\n        fader.onchange = function () {\n          release();\n          if (typeof levels[item.input] === \'number\') queueFader(item.input, fader, true);\n        };\n      });\n      list.scrollLeft = scroll;\n      if (!visible.length) list.textContent = current.channels.length ?\n        \'All channels are hidden. Choose Show hidden or edit your saved view.\' : \'No inputs are assigned to this mix.\';\n    }\n    visible.forEach(function (item) {\n      var fader = rows[item.input];\n      var value = levels[item.input];\n      fader.disabled = typeof value !== \'number\';\n      if (typeof value === \'number\' && item.input !== activeFader &&\n          !(pendingLevel && pendingLevel.input === item.input)) {\n        fader.value = Math.round(interpolate(value, 1, 0));\n        var labelDb = value <= -90 ? \'Off\' : value.toFixed(1) + \' dB\';\n        fader.setAttribute(\'aria-valuetext\', labelDb);\n        fader.title = labelDb;\n      }\n      positionCap(fader);\n    });\n    resizeFaders();\n  }\n\n  function positionCap(fader) {\n    var fraction = Number(fader.value) / 1000;\n    fader.parentNode.style.setProperty(\'--fader-top\', ((1 - fraction) * 100) + \'%\');\n    fader.parentNode.style.setProperty(\'--fader-offset\', String(fraction - .5));\n  }\n\n  function clearMeters() {\n    if (meterFrame) window.cancelAnimationFrame(meterFrame);\n    meterFrame = 0; meterTime = 0; meterTargets = {}; meterDrawn = {};\n    Object.keys(meters).forEach(function (number) {\n      meters[number].sendMask.style.height = \'100%\';\n      meters[number].inputLine.style.height = \'0%\';\n    });\n  }\n\n  function meterFraction(db) {\n    return typeof db === \'number\' ? Math.max(0, Math.min(1, (db + 60) / 70)) : 0;\n  }\n\n  function smoothLevel(previous, target, elapsed) {\n    var level = previous + (target - previous) * (1 - Math.exp(-elapsed / (target > previous ? 26 : 130)));\n    return Math.abs(target - level) < .002 ? target : level;\n  }\n\n  function drawMeters(time) {\n    meterFrame = 0;\n    if (!opened || editing) return;\n    var elapsed = meterTime ? Math.min(50, time - meterTime) : 16;\n    var moving = false;\n    meterTime = time;\n    Object.keys(meters).forEach(function (number) {\n      var sample = meterTargets[number], gain = levels[number];\n      var inputTarget = meterFraction(sample);\n      // Mixing Station supplies the channel meter. Apply the confirmed aux\n      // send gain to estimate this channel\'s contribution to the selected mix.\n      var sendTarget = typeof sample === \'number\' && typeof gain === \'number\'\n        && sample > -120 && gain > -90 ? meterFraction(sample + gain) : 0;\n      var previous = meterDrawn[number] || {input:0, send:0};\n      var input = smoothLevel(previous.input, inputTarget, elapsed);\n      var send = smoothLevel(previous.send, sendTarget, elapsed);\n      if (input !== inputTarget || send !== sendTarget) moving = true;\n      meterDrawn[number] = {input:input, send:send};\n      meters[number].sendMask.style.height = ((1 - send) * 100) + \'%\';\n      meters[number].inputLine.style.height = (input * 100) + \'%\';\n    });\n    if (moving) meterFrame = window.requestAnimationFrame(drawMeters);\n  }\n\n  function paintMeters(values, notice) {\n    meterTargets = values;\n    var live = Object.keys(meters).some(function (number) { return typeof values[number] === \'number\'; });\n    meterStatus.textContent = Object.keys(meters).length ?\n      (live ? \'Aux send \xc2\xb7 input line\' : notice || \'Waiting for input meters\xe2\x80\xa6\') : \'\';\n    meterStatus.title = live ?\n      \'Aux-send estimate applies the confirmed send gain to the input meter. Thin line: measured input level.\' :\n      meterStatus.textContent;\n    if (!meterFrame) meterFrame = window.requestAnimationFrame(drawMeters);\n  }\n\n  function scheduleMeters(delay) {\n    clearTimeout(meterTimer);\n    if (!opened || !meterToken || editing || !Object.keys(meters).length) return;\n    meterTimer = setTimeout(function () {\n      if (meterBusy || document.hidden) { scheduleMeters(120); return; }\n      meterBusy = true;\n      var token = meterToken;\n      http(\'POST\', \'/musician/aux2\', {action:\'meters\', profile:profile, token:token}, function (error, data) {\n        meterBusy = false;\n        if (opened && !editing && token === meterToken) {\n          paintMeters(error ? {} : data.meters, error || data.notice);\n        }\n        scheduleMeters(error ? 350 : 75);\n      });\n    }, delay);\n  }\n\n  function rememberChecks() {\n    if (!current) return;\n    var hidden = Array.prototype.map.call(checks.querySelectorAll(\'input:not(:checked)\'), function (item) {\n      return Number(item.value);\n    });\n    current.hidden = hidden;\n    visibilityQueue[profile] = {action:\'visibility\', profile:profile, pin:pin, aux:current.aux, hidden:hidden,\n      inputs:current.channels.map(function (channel) { return channel.input; }), revision:revision};\n    status.textContent = \'Saving channel view\xe2\x80\xa6\';\n    flushVisibility();\n  }\n\n  function flushVisibility() {\n    if (visibilityBusy) return;\n    var key = Object.keys(visibilityQueue)[0];\n    if (!key) return;\n    var update = visibilityQueue[key];\n    delete visibilityQueue[key];\n    visibilityBusy = true;\n    http(\'POST\', \'/musician/aux2\', update, function (error, data) {\n      visibilityBusy = false;\n      if (current && profile === update.profile && revision === update.revision && !visibilityQueue[key]) {\n        if (!error) current.hidden = data.hidden;\n        status.textContent = error || \'Channel view saved\';\n        status.title = status.textContent;\n        if (!editing && opened) {\n          render();\n          request(\'state\');\n        }\n      }\n      flushVisibility();\n    });\n  }\n\n  function request(action, details) {\n    if (busy || !opened || !pin || (action === \'state\' && (editing || visibilityBusy))) return;\n    busy = true;\n    clearTimeout(timer);\n    details = details || {};\n    details.action = action; details.pin = pin; details.profile = profile;\n    details.show_hidden = showHidden;\n    if (current) details.aux = current.aux;\n    select.disabled = action !== \'state\';\n    var requestRevision = revision;\n    http(\'POST\', \'/musician/aux2\', details, function (error, data, code) {\n      if (requestRevision !== revision) return;\n      busy = false; select.disabled = false;\n      if (error) {\n        pendingLevel = null; clearTimeout(faderTimer);\n        if (code === 403 || code === 429 || !current) {\n          current = null; pin = \'\'; levels = {}; lastRender = \'\';\n          meterToken = \'\'; meters = {}; meterStatus.textContent = \'\'; tools.hidden = true;\n          clearTimeout(meterTimer);\n          showPin(false); edit.hidden = true;\n          visibility.hidden = true; list.hidden = false; list.textContent = \'\'; editing = false;\n        } else if (action !== \'visibility\') {\n          if (action === \'state\') levels = {};\n          if (action === \'level\') { dragging = false; activeFader = null; }\n          render();\n        }\n        status.textContent = error; status.title = error;\n        schedule();\n        return;\n      }\n      if (action === \'state\' || !current || current.aux !== data.aux ||\n          JSON.stringify(current.channels) !== JSON.stringify(data.channels)) {\n        levels = {};\n      }\n      current = data;\n      meterToken = data.meter_token || meterToken;\n      data.levels.forEach(function (item) { levels[item.input] = item.db; });\n      login.hidden = true; field.value = \'\'; edit.hidden = false; tools.hidden = false;\n      Array.prototype.forEach.call(select.options, function (option) {\n        if (option.value === profile) option.textContent = data.name + \' \xc2\xb7 Aux \' + data.aux;\n      });\n      var unavailable = current.channels.filter(function (item) {\n        return (showHidden || current.hidden.indexOf(item.input) < 0) && typeof levels[item.input] !== \'number\';\n      });\n      status.textContent = unavailable.length ?\n        \'SQ did not confirm \' + unavailable.length + (unavailable.length === 1 ? \' fader.\' : \' faders.\') : \'\';\n      status.title = status.textContent;\n      render();\n      schedule();\n      scheduleMeters(0);\n      scheduleFader(false);\n    });\n  }\n\n  function setEdit(open) {\n    editing = open;\n    if (open) {\n      clearTimeout(meterTimer); clearMeters(); meterStatus.textContent = \'\';\n    }\n    else scheduleMeters(0);\n    visibility.hidden = !open;\n    if (open) get(\'myMixEditClose\').focus();\n    tools.hidden = open || !current;\n    list.hidden = open;\n    checks.textContent = \'\';\n    if (open) {\n      current.channels.forEach(function (item) {\n        var label = document.createElement(\'label\'), check = document.createElement(\'input\');\n        check.type = \'checkbox\'; check.value = item.input;\n        check.checked = current.hidden.indexOf(item.input) < 0;\n        check.onchange = rememberChecks;\n        label.appendChild(check);\n        label.appendChild(document.createTextNode(item.name + \' \xc2\xb7 \' + item.input));\n        checks.appendChild(label);\n      });\n      if (!current.channels.length) checks.textContent = \'No inputs are assigned to this mix.\';\n    }\n    schedule();\n  }\n\n  function openPanel(open) {\n    opened = open;\n    if (open) {\n      keepDrawerAboveDiagnostics();\n      if (overlayObserver) overlayObserver.observe(document.body, {childList:true});\n    } else if (overlayObserver) {\n      overlayObserver.disconnect();\n    }\n    root.classList.toggle(\'open\', open);\n    panel.setAttribute(\'aria-hidden\', String(!open));\n    toggle.setAttribute(\'aria-expanded\', String(open));\n    toggle.setAttribute(\'aria-label\', open ? \'Close My Mix\' : \'Open My Mix\');\n    toggle.textContent = open ? \'\xe2\x80\xba\' : \'\xe2\x80\xb9\';\n    clearTimeout(timer);\n    clearTimeout(meterTimer);\n    if (open) {\n      if (pin) request(\'state\');\n      else if (!busy) populate();\n    } else {\n      pendingLevel = null; clearTimeout(faderTimer);\n      dragging = false; activeFader = null;\n      if (editing) setEdit(false);\n      clearMeters();\n      toggle.focus();\n    }\n  }\n  toggle.onclick = function () { openPanel(!opened); };\n  root.onkeydown = function (event) {\n    if (event.key !== \'Escape\' || !opened) return;\n    if (editing) closeEdit();\n    else openPanel(false);\n  };\n  reveal.onclick = function () {\n    showHidden = !showHidden;\n    render();\n    if (!busy) request(\'state\');\n  };\n  get(\'myMixLeft\').onclick = function () { list.scrollLeft -= Math.max(79, list.clientWidth - 79); };\n  get(\'myMixRight\').onclick = function () { list.scrollLeft += Math.max(79, list.clientWidth - 79); };\n  edit.onclick = function () { if (current && !busy) setEdit(true); };\n  function closeEdit() {\n    setEdit(false);\n    render();\n    if (!visibilityBusy) request(\'state\');\n    edit.focus();\n  }\n  get(\'myMixEditClose\').onclick = closeEdit;\n  select.onchange = function () {\n    if (select.value === profile && current) { showPin(true); return; }\n    profile = select.value;\n    revision += 1; busy = false; clearTimeout(faderTimer); clearMeters();\n    pin = \'\'; pendingLevel = null; meterToken = \'\'; showHidden = false;\n    current = null; levels = {}; rows = {}; meters = {}; lastRender = \'\';\n    clearTimeout(timer); clearTimeout(meterTimer);\n    if (editing) setEdit(false);\n    list.textContent = \'\'; tools.hidden = true;\n    meterStatus.textContent = \'\'; status.textContent = \'\'; status.title = \'\';\n    field.value = \'\';\n    showPin(true);\n  };\n  get(\'myMixAll\').onclick = function () {\n    Array.prototype.forEach.call(checks.querySelectorAll(\'input\'), function (item) { item.checked = true; });\n    rememberChecks();\n  };\n  login.onsubmit = function (event) {\n    event.preventDefault();\n    if (!select.value) return;\n    profile = select.value; pin = field.value;\n    status.textContent = \'Reading mix\xe2\x80\xa6\';\n    request(\'state\');\n  };\n})();\n'


def aux2_settings(handler, data_dir):
    if not handler.local_admin() or not handler.mc_authorized() or handler.guest_host():
        return handler.send(403, {'error': 'Open Bandaoke Settings on the show PC.'})
    if handler.command == 'POST' and handler.headers.get('Origin') != 'http://' + handler.headers.get('Host', ''):
        return handler.send(403, {'error': 'Open Bandaoke Settings on the show PC using localhost.'})
    if parse_qs(urlsplit(handler.path).query).get('my-mix') == ['1']:
        return mix_admin(handler, data_dir)
    path = data_dir / 'sq_aux2.json'
    try:
        try:
            saved = json.loads(path.read_text(encoding='utf-8-sig'))
        except FileNotFoundError:
            saved = {}
        if not isinstance(saved, dict):
            raise ValueError('Aux 2 settings must be a JSON object.')
        if handler.command == 'POST':
            size = int(handler.headers.get('Content-Length', '0'))
            if not 0 < size <= 8192:
                raise ValueError('Invalid settings request.')
            config = json.loads(handler.rfile.read(size))
            if not isinstance(config, dict):
                raise ValueError('Invalid settings request.')
            config = {
                'ip': config.get('ip'),
                'midi_channel': config.get('midi_channel'),
                'inputs': config.get('inputs'),
                'pin': config.get('pin') or saved.get('pin'),
            }
            validate_aux2(config)
            with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=data_dir,
                                             prefix='.sq-aux2-', delete=False) as file:
                staged = Path(file.name)
                try:
                    json.dump(config, file, indent=2)
                    file.close()
                    staged.replace(path)
                finally:
                    file.close()
                    staged.unlink(missing_ok=True)
            saved = config
        return handler.send(200, {
            'ip': saved.get('ip', '192.168.8.184'),
            'midi_channel': saved.get('midi_channel', 1),
            'inputs': saved.get('inputs', {}),
            'has_pin': bool(saved.get('pin')),
        })
    except (KeyError, TypeError, ValueError) as error:
        return handler.send(400, {'error': str(error)})
    except OSError as error:
        return handler.send(503, {'error': f'Could not read or save Aux 2 settings. {error}'})


# My Mix runs on the LAN-only Musician port. Mixing Station supplies names and
# assignments on loopback. SQ MIDI performs and confirms all level changes.
from concurrent.futures import ThreadPoolExecutor
import hashlib
import secrets
import urllib.error
import urllib.request

MIX_LOCK = threading.RLock()
MIX_SCAN_LOCK = threading.Lock()
MIX_SEND_LOCK = threading.Lock()
MIX_CACHE = {}
MIX_FAILURES = {}
MIX_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


class MixError(ValueError):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def mix_data_dir():
    from runtime_v53 import data_root
    return data_root(Path(__file__).resolve().parent)


def mix_load(data_dir):
    try:
        return json.loads((data_dir / 'sq_my_mix.json').read_text(encoding='utf-8'))
    except FileNotFoundError:
        try:
            pilot = json.loads((data_dir / 'sq_aux2.json').read_text(encoding='utf-8-sig'))
        except FileNotFoundError:
            pilot = {}
        return {'ip': pilot.get('ip', '192.168.8.184'),
                'midi_channel': pilot.get('midi_channel', 1),
                'port': 8080, 'profiles': {}}


def mix_save(data_dir, config):
    with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=data_dir,
                                     prefix='.sq-my-mix-', delete=False) as file:
        temp = Path(file.name)
        try:
            json.dump(config, file, ensure_ascii=False, indent=2)
            file.close()
            temp.replace(data_dir / 'sq_my_mix.json')
        finally:
            file.close()
            temp.unlink(missing_ok=True)


def mix_body(handler):
    size = int(handler.headers.get('Content-Length', 0))
    if not 1 <= size <= 8192:
        raise MixError('Invalid My Mix request.')
    data = json.loads(handler.rfile.read(size))
    if not isinstance(data, dict):
        raise MixError('Invalid My Mix request.')
    return data


def mix_get(port, path):
    try:
        with MIX_OPENER.open(f'http://127.0.0.1:{port}/console/{path}', timeout=1.2) as response:
            return json.load(response)
    except (OSError, ValueError) as error:
        raise MixError('Could not read Mixing Station. Check that it is connected to the SQ and HTTP REST is on.', 503) from error


def mix_value(port, path):
    reply = mix_get(port, f'data/get/{path}/val')
    if not isinstance(reply, dict):
        raise MixError('Mixing Station returned an invalid console value.', 503)
    return reply.get('value')


def mix_targets(port):
    reply = mix_get(port, 'mixTargets')
    targets = []
    for item in reply.get('targets', []):
        bus = item.get('id')
        channel_type = item.get('channelType') or {}
        if (item.get('isChannel') is True and channel_type.get('name') == 'Mix'
                and type(bus) is int and 0 <= bus < 12
                and item.get('channelIndex') == channel_type.get('offset', -100) + bus):
            targets.append({'aux': bus + 1, 'name': item.get('name') or f'Aux {bus + 1}'})
    if not targets:
        raise MixError('No SQ mix buses found. Connect Mixing Station to the SQ first.', 503)
    return sorted(targets, key=lambda target: target['aux'])


def mix_assigned(port, number, aux):
    return mix_value(port, f'ch.{number - 1}.mix.sends.{aux - 1}.on') in (True, 1, 'true', 'on', '1')


def mix_active(port, number):
    try:
        active = mix_value(port, f'ch.{number - 1}.info.isActive')
    except MixError as error:
        # Older API versions may omit this property.
        cause = error.__cause__
        if not isinstance(cause, urllib.error.HTTPError) or cause.code not in (400, 404):
            raise
        return True
    return active not in (False, 0, 'false', 'off', '0')


def mix_scan(port, aux):
    key = (port, aux)
    with MIX_SCAN_LOCK:
        cached = MIX_CACHE.get(key)
        if cached and time.monotonic() - cached[0] < 10:
            return cached[1:]
        name = next((item['name'] for item in mix_targets(port) if item['aux'] == aux), None)
        if name is None:
            raise MixError('This mix is unavailable on the SQ.', 503)

        def inspect(number):
            if not mix_assigned(port, number, aux):
                return None
            if not mix_active(port, number):
                return None
            label = mix_value(port, f'ch.{number - 1}.cfg.name')
            return number, str(label or f'Input {number}')

        with ThreadPoolExecutor(max_workers=6) as workers:
            inputs = dict(row for row in workers.map(inspect, range(1, 49)) if row)
        MIX_CACHE[key] = (time.monotonic(), name, inputs)
        return name, inputs


def mix_pin_digest(pin, salt):
    return hashlib.pbkdf2_hmac('sha256', pin.encode('ascii'), bytes.fromhex(salt), 120_000).hex()


def mix_public(config):
    return {'ip': config['ip'], 'midi_channel': config['midi_channel'], 'port': config['port'],
            'profiles': [{'id': key, 'name': p['name'], 'aux': p['aux']}
                         for key, p in config['profiles'].items()]}


def mix_admin(handler, data_dir):
    try:
        if handler.command != 'POST':
            with MIX_LOCK:
                config = mix_load(data_dir)
            if parse_qs(urlsplit(handler.path).query).get('action') == ['discover']:
                port = int(parse_qs(urlsplit(handler.path).query).get('port', [config['port']])[0])
                if not 1 <= port <= 65535:
                    raise MixError('Enter a valid Mixing Station HTTP REST port.')
                return handler.send(200, {'mixes': mix_targets(port)})
            return handler.send(200, mix_public(config))

        body = mix_body(handler)
        with MIX_LOCK:
            config = mix_load(data_dir)
            profiles = config['profiles']
            key = body.get('id')
            action = body.get('action')
            if action == 'remove':
                if not isinstance(key, str) or key not in profiles:
                    raise MixError('Select a saved musician.')
                del profiles[key]
            else:
                ip, channel, port = body.get('ip'), body.get('midi_channel'), body.get('port')
                if not isinstance(ip, str) or not lan_address(ip) or ipaddress.ip_address(ip).is_loopback:
                    raise MixError('Enter the SQ’s network IP.')
                if type(channel) is not int or not 1 <= channel <= 16 or type(port) is not int or not 1 <= port <= 65535:
                    raise MixError('Check the SQ MIDI channel and REST port.')
                config.update(ip=ip, midi_channel=channel, port=port)
                if action == 'profile':
                    if key and (not isinstance(key, str) or key not in profiles):
                        raise MixError('Select a saved musician or add a new one.')
                    name = str(body.get('name', '')).strip()
                    aux, pin = body.get('aux'), body.get('pin', '')
                    if not name or len(name) > 60 or type(aux) is not int or not 1 <= aux <= 12:
                        raise MixError('Enter a musician name and choose a discovered mix.')
                    if aux not in {item['aux'] for item in mix_targets(port)}:
                        raise MixError('The selected mix is unavailable.')
                    if not isinstance(pin, str) or (pin and
                            (not pin.isascii() or not pin.isdecimal() or not 6 <= len(pin) <= 12)):
                        raise MixError('Use a 6–12 digit PIN.')
                    profile = profiles.get(key, {})
                    if not pin and not profile:
                        raise MixError('Enter a PIN for this musician.')
                    if pin:
                        salt = secrets.token_hex(16)
                        profile.update(salt=salt, pin_hash=mix_pin_digest(pin, salt))
                    profile.update(name=name, aux=aux)
                    profiles[key or secrets.token_hex(12)] = profile
                elif action != 'connection':
                    raise MixError('Unknown My Mix settings action.')
            mix_save(data_dir, config)
        return handler.send(200, mix_public(config))
    except MixError as error:
        return handler.send(error.status, {'error': str(error)})
    except (OSError, ValueError, TypeError, KeyError) as error:
        return handler.send(400, {'error': str(error)})


def mix_login(handler, data_dir, body):
    client = handler.client_address[0]
    key, pin = body.get('profile'), body.get('pin')
    if not isinstance(key, str) or not isinstance(pin, str) or not pin.isascii() or not pin.isdecimal() or not 6 <= len(pin) <= 12:
        raise MixError('Select your name and enter your monitor PIN.', 403)
    with MIX_LOCK:
        now = time.monotonic()
        for address, (expires, _) in list(MIX_FAILURES.items()):
            if expires <= now:
                del MIX_FAILURES[address]
        expires, failures = MIX_FAILURES.get(client, (now + 60, 0))
        if failures >= 8:
            raise MixError('Too many attempts. Try again in a minute.', 429)
        config = mix_load(data_dir)
        profile = config['profiles'].get(key)
        if not profile or not hmac.compare_digest(profile['pin_hash'], mix_pin_digest(pin, profile['salt'])):
            MIX_FAILURES[client] = (expires, failures + 1)
            raise MixError('Check your monitor PIN.', 403)
        MIX_FAILURES.pop(client, None)
        return config, profile


def mix_adjust(handler):
    try:
        data_dir = mix_data_dir()
        body = mix_body(handler)
        if body.get('action') == 'meters':
            return meter_response(handler, data_dir, body)
        config, profile = mix_login(handler, data_dir, body)
        aux, key = profile['aux'], body['profile']
        action = body.get('action', 'state')
        if action in ('visibility', 'level') and body.get('aux') != aux:
            raise MixError('Your monitor mix assignment changed. Reopen My Mix.', 403)
        if action == 'visibility':
            hidden = body.get('hidden')
            visible_inputs = body.get('inputs')
            if not isinstance(hidden, list) or len(hidden) > 48 or any(type(n) is not int or not 1 <= n <= 48 for n in hidden):
                raise MixError('Invalid channel visibility.')
            if (not isinstance(visible_inputs, list) or len(visible_inputs) > 48
                    or any(type(n) is not int or not 1 <= n <= 48 for n in visible_inputs)
                    or not set(hidden).issubset(visible_inputs)):
                raise MixError('Invalid channel visibility list.')
            with MIX_LOCK:
                saved = mix_load(data_dir)
                current = saved['profiles'].get(key)
                if current is None or current['aux'] != aux or current['pin_hash'] != profile['pin_hash']:
                    raise MixError('Open your monitor mix again.', 403)
                hidden_views = current.setdefault('hidden', {})
                outside_view = set(hidden_views.get(str(aux), [])) - set(visible_inputs)
                saved_hidden = sorted(outside_view | set(hidden))
                hidden_views[str(aux)] = saved_hidden
                mix_save(data_dir, saved)
            return handler.send(200, {'hidden': saved_hidden})
        if action not in ('state', 'level'):
            raise MixError('Unknown My Mix action.')
        name, inputs = mix_scan(config['port'], aux)
        hidden = profile.get('hidden', {}).get(str(aux), [])
        if action == 'level':
            number, target = body.get('input'), body.get('db')
            if (type(number) is not int or number not in inputs or type(target) not in (int, float)
                    or not MIN_SEND_DB <= target <= MAX_SEND_DB):
                raise MixError('Choose a valid fader in your mix.')
            with MIX_SEND_LOCK:
                with MIX_LOCK:
                    current = mix_load(data_dir)
                    assigned = current['profiles'].get(key)
                    if (not assigned or assigned['aux'] != aux or assigned['pin_hash'] != profile['pin_hash']
                            or any(current[k] != config[k] for k in ('ip', 'midi_channel', 'port'))):
                        raise MixError('Open your monitor mix again.', 403)
                    if not (mix_assigned(config['port'], number, aux) and mix_active(config['port'], number)):
                        raise MixError('This input is no longer assigned to your mix.')
                    try:
                        db = mix_confirmed_send(current, aux, number, target)
                    except MixError as error:
                        if error.status == 403:
                            raise MixError(str(error), 503) from error
                        raise
            levels = [{'input': number, 'name': inputs[number], 'db': db}]
        else:
            show_hidden = body.get('show_hidden') is True
            wanted = {n: label for n, label in inputs.items() if show_hidden or n not in hidden}
            levels = mix_send_levels(config['port'], aux, wanted)
        return handler.send(200, {'aux': aux, 'name': name, 'hidden': hidden, 'levels': levels,
                                  'meter_token': meter_token(config, profile, inputs),
                                  'channels': [{'input': n, 'name': label} for n, label in inputs.items()]})
    except MixError as error:
        return handler.send(error.status, {'error': str(error)})
    except OSError as error:
        return handler.send(503, {'error': str(error) or 'SQ confirmation unavailable.'})
    except (TypeError, ValueError, KeyError) as error:
        return handler.send(400, {'error': str(error)})


def mix_profiles(handler):
    try:
        with MIX_LOCK:
            profiles = mix_public(mix_load(mix_data_dir()))['profiles']
        return handler.send(200, {'profiles': [{'id': p['id'], 'name': p['name'], 'aux': p['aux']} for p in profiles]})
    except (OSError, ValueError, KeyError) as error:
        return handler.send(503, {'error': str(error)})


MY_MIX_SETTINGS = b'<section class="panel" id="sqMyMixSettings">\n  <h2>Musician monitor mixes</h2>\n  <form id="myMixConnection">\n    <label>SQ IP <input name="sqIp" required></label>\n    <label>SQ MIDI channel <input name="midi" type="number" min="1" max="16" required></label>\n    <label>Mixing Station REST port <input name="port" type="number" min="1" max="65535" required></label>\n    <button type="button" id="myMixDiscovery">Refresh SQ mixes</button>\n    <button type="button" id="myMixSaveConnection">Save connection</button>\n  </form>\n  <hr>\n  <div id="myMixSavedRow" hidden>\n    <label for="myMixSaved">Saved musicians</label>\n    <select id="myMixSaved"></select>\n    <button type="button" id="myMixAdd">Add musician</button>\n  </div>\n  <h3 id="myMixEditorTitle">Add a musician</h3>\n  <form id="myMixSettingsForm" autocomplete="off">\n    <label for="myMixName">Musician name</label>\n    <input id="myMixName" name="musician" type="text" maxlength="60" placeholder="Type a name, e.g. Brett" required>\n    <label>Monitor mix <select name="aux" required><option value="">Choose monitor mix</option></select></label>\n    <label>Monitor PIN <input name="pin" type="password" inputmode="numeric" pattern="[0-9]{6,12}" maxlength="12" autocomplete="new-password" required></label>\n    <button type="submit">Save musician</button>\n    <button type="button" id="myMixRemove" hidden>Remove musician</button>\n  </form>\n  <p id="myMixSettingsStatus" role="status"></p>\n</section>\n<script>\n(() => {\n  const form = document.getElementById(\'myMixSettingsForm\');\n  const status = document.getElementById(\'myMixSettingsStatus\');\n  const remove = document.getElementById(\'myMixRemove\');\n  const fields = form.elements;\n  const connectionFields = document.getElementById(\'myMixConnection\').elements;\n  const savedList = document.getElementById(\'myMixSaved\');\n  const savedRow = document.getElementById(\'myMixSavedRow\');\n  const name = document.getElementById(\'myMixName\');\n  const title = document.getElementById(\'myMixEditorTitle\');\n  const api = \'/api/settings/sq-aux2?my-mix=1\';\n  let profiles = [];\n  let selectedProfile = null;\n  let refreshRequest = 0;\n  function options(select, items, initial) {\n    select.replaceChildren(new Option(initial, \'\'));\n    for (const item of items) select.add(new Option(item.name, item.id));\n  }\n  async function request(url, payload) {\n    const response = await fetch(url, payload ? {method:\'POST\', headers:{\'Content-Type\':\'application/json\'},\n      body:JSON.stringify(payload)} : {cache:\'no-store\'});\n    const data = await response.json();\n    if (!response.ok) throw new Error(data.error || \'Could not read My Mix settings.\');\n    return data;\n  }\n  function connection() {\n    return {ip:connectionFields.sqIp.value.trim(), midi_channel:connectionFields.midi.valueAsNumber, port:connectionFields.port.valueAsNumber};\n  }\n  function selectProfile(id) {\n    selectedProfile = profiles.find(item => item.id === id) || null;\n    savedList.value = selectedProfile ? selectedProfile.id : \'\';\n    title.textContent = selectedProfile ? \'Edit musician\' : \'Add a musician\';\n    name.value = selectedProfile ? selectedProfile.name : \'\';\n    fields.aux.value = selectedProfile ? selectedProfile.aux : \'\';\n    fields.pin.value = \'\';\n    fields.pin.required = !selectedProfile;\n    fields.pin.placeholder = selectedProfile ? \'Leave blank to keep current PIN\' : \'6\xe2\x80\x9312 digits\';\n    remove.hidden = !selectedProfile;\n  }\n  function renderProfiles(data) {\n    profiles = data.profiles;\n    options(savedList, profiles, \'Choose a saved musician\');\n    savedRow.hidden = profiles.length === 0;\n  }\n  async function refresh() {\n    if (!connectionFields.port.reportValidity()) return;\n    const run = ++refreshRequest;\n    status.textContent = \'Discovering SQ mixes\xe2\x80\xa6\';\n    try {\n      const data = await request(api + \'&action=discover&port=\' + connectionFields.port.valueAsNumber);\n      if (run !== refreshRequest) return;\n      const selected = fields.aux.value || (selectedProfile && selectedProfile.aux);\n      options(fields.aux, data.mixes.map(item => ({id:item.aux, name:\'Aux \' + item.aux + \' \xc2\xb7 \' + item.name})), \'Choose monitor mix\');\n      if (selected) fields.aux.value = selected;\n      status.textContent = data.mixes.length + \' SQ mix buses found.\';\n    } catch (error) { if (run === refreshRequest) status.textContent = error.message; }\n  }\n  savedList.onchange = () => selectProfile(savedList.value);\n  document.getElementById(\'myMixAdd\').onclick = () => {\n    selectProfile(\'\');\n    name.focus();\n  };\n  document.getElementById(\'myMixConnection\').onsubmit = event => event.preventDefault();\n  document.getElementById(\'myMixDiscovery\').onclick = refresh;\n  document.getElementById(\'myMixSaveConnection\').onclick = async () => {\n    if (![connectionFields.sqIp, connectionFields.midi, connectionFields.port].every(field => field.reportValidity())) return;\n    try {\n      await request(api, {...connection(), action:\'connection\'});\n      await refresh();\n    } catch (error) { status.textContent = error.message; }\n  };\n  form.onsubmit = async event => {\n    event.preventDefault();\n    const submit = form.querySelector(\'[type=submit]\');\n    submit.disabled = true;\n    try {\n      const id = selectedProfile ? selectedProfile.id : \'\';\n      const data = await request(api, {...connection(), action:\'profile\', id,\n        name:name.value, aux:Number(fields.aux.value), pin:fields.pin.value});\n      const saved = id || data.profiles[data.profiles.length - 1].id;\n      renderProfiles(data);\n      selectProfile(saved);\n      status.textContent = \'Monitor mix saved.\';\n    } catch (error) { status.textContent = error.message; }\n    finally { submit.disabled = false; }\n  };\n  remove.onclick = async () => {\n    if (!confirm(\'Remove this musician\xe2\x80\x99s monitor mix access?\')) return;\n    try {\n      const data = await request(api, {action:\'remove\', id:selectedProfile.id});\n      renderProfiles(data);\n      selectProfile(\'\');\n      status.textContent = \'Monitor mix access removed.\';\n    } catch (error) { status.textContent = error.message; }\n  };\n  request(api).then(data => {\n    connectionFields.sqIp.value = data.ip; connectionFields.midi.value = data.midi_channel; connectionFields.port.value = data.port;\n    renderProfiles(data);\n    return refresh();\n  }).catch(error => { status.textContent = error.message; });\n})();\n</script>\n'


# The mixer provides read-only input meters over the local Mixing Station API.
import base64
import struct

METER_KEY = secrets.token_bytes(32)
METER_LOCK = threading.Lock()
METER_FEEDS = {}
METER_TOPIC = '/console/metering2/0'


def meter_token(config, profile, numbers):
    expires = int(time.time()) + 25
    payload = f'{expires}.' + ','.join(map(str, numbers))
    signature = meter_signature(config, profile, payload)
    return f'{payload}.{signature}'


def meter_signature(config, profile, payload):
    scope = (config['ip'], config['port'], profile['aux'], profile['pin_hash'], payload)
    return hmac.new(METER_KEY, json.dumps(scope).encode(), 'sha256').hexdigest()


def meter_response(handler, data_dir, body):
    token, key = body.get('token'), body.get('profile')
    if not isinstance(key, str) or not isinstance(token, str) or len(token) > 300:
        raise MixError('Open My Mix again to read meters.', 403)
    fields = token.split('.')
    if len(fields) != 3 or not fields[0].isascii() or not fields[0].isdecimal():
        raise MixError('Open My Mix again to read meters.', 403)
    expires, inputs, signature = fields
    config = mix_load(data_dir)
    profile = config['profiles'].get(key)
    if (profile is None or int(expires) < time.time() or not signature.isascii()
            or not hmac.compare_digest(meter_signature(config, profile, f'{expires}.{inputs}'), signature)):
        raise MixError('Open My Mix again to read meters.', 403)
    numbers = [int(number) for number in inputs.split(',')] if inputs else []
    values, notice = meter_snapshot(config['port'], numbers) if numbers else ({}, '')
    return handler.send(200, {'meters': values, 'notice': notice})


def meter_snapshot(port, numbers):
    with METER_LOCK:
        feed = METER_FEEDS.get(port)
        if feed is None:
            feed = {'active_until': 0, 'values': {}, 'demand': {},
                    'notice': 'Waiting for input meters…'}
            METER_FEEDS[port] = feed
            threading.Thread(target=run_meter_feed, args=(port, feed), daemon=True).start()
        now = time.monotonic()
        feed['active_until'] = now + 3
        feed['demand'].update((number, now + 3) for number in numbers)
        values = {number: peak for number in numbers
                  if (sample := feed['values'].get(number)) is not None
                  and now - sample[0] <= 1 and (peak := sample[1]) is not None}
        return values, '' if values else feed['notice']


@contextmanager
def meter_connection(port, preferred):
    for route in (preferred, '/ws' if preferred == '/' else '/'):
        with socket.create_connection(('127.0.0.1', port), timeout=1.5) as connection:
            with connection.makefile('rb') as stream:
                try:
                    meter_websocket_upgrade(connection, stream, port, route)
                except OSError:
                    continue
                yield connection, stream, route
                return
    raise OSError('Mixing Station did not accept the meter connection.')


def meter_subscribe(connection, identifier, numbers, binary):
    subscription = {'path': '/console/metering2/subscribe', 'method': 'POST',
                    'body': {'id': identifier, 'interval': 60, 'binary': binary,
                             'params': [{'type': 0, 'index': number - 1} for number in numbers]}}
    meter_send_frame(connection, 1, json.dumps(subscription).encode())


def meter_group_peak(channels):
    if type(channels) in (int, float):
        channels = [channels]
    if isinstance(channels, list):
        valid = [x for x in channels if type(x) in (int, float) and -327 <= x <= 100]
        if valid:
            return max(-120, min(12, max(valid)))
    return None


def meter_packet(message, batch):
    body = message.get('body')
    path = message.get('path')
    if not isinstance(body, dict) or not isinstance(path, str):
        return {}
    if batch:
        values = body.get('v')
        if path != METER_TOPIC or not isinstance(values, list) or len(values) != 48:
            return {}
        return {n: peak for n, group in enumerate(values, 1) if (peak := meter_group_peak(group)) is not None}
    identifier = path.removeprefix('/console/metering2/')
    if identifier == path or not identifier.isascii() or not identifier.isdecimal():
        return {}
    number = int(identifier) - 100
    if not 1 <= number <= 48:
        return {}
    if isinstance(body.get('b'), str):
        encoded = body['b']
        if len(encoded) > 8:
            return {}
        values = base64.b64decode(encoded + '=' * (-len(encoded) % 4), validate=True)
        if len(values) not in (2, 4):
            return {}
        peak = meter_group_peak([value / 100 for value, in struct.iter_unpack('!h', values)])
    else:
        values = body.get('v')
        peak = meter_group_peak(values[0]) if isinstance(values, list) and len(values) == 1 else None
    return {number: peak} if peak is not None else {}


def run_meter_session(connection, stream, feed, batch):
    started = time.monotonic()
    received = False
    subscribed = set()
    if batch:
        meter_subscribe(connection, 0, range(1, 49), False)
    messages = meter_messages(connection, stream)
    while True:
        now = time.monotonic()
        with METER_LOCK:
            if now >= feed['active_until']:
                return
            requested = {n for n, until in feed['demand'].items() if until > now}
        if not batch:
            for number in sorted(requested - subscribed):
                meter_subscribe(connection, 100 + number, [number], True)
            subscribed.update(requested)
        if not received and now - started > 1.4:
            raise OSError('Mixing Station is connected but sent no meter data.')
        try:
            raw = next(messages)
        except StopIteration as error:
            raise OSError('Mixing Station closed its meter connection.') from error
        if raw is None:  # A WebSocket ping or pong.
            continue
        try:
            message = json.loads(raw)
            if not isinstance(message, dict):
                continue
            if message.get('error') and '/metering' in str(message.get('path', '')):
                raise OSError('Mixing Station rejected the meter subscription. Check API permissions.')
            peaks = meter_packet(message, batch)
        except ValueError:
            continue
        if peaks:
            received = True
            with METER_LOCK:
                stamp = time.monotonic()
                feed['values'].update((number, (stamp, peak)) for number, peak in peaks.items())


def run_meter_feed(port, feed):
    batch, preferred = True, '/'
    while True:
        with METER_LOCK:
            if time.monotonic() >= feed['active_until']:
                METER_FEEDS.pop(port, None)
                return
        try:
            with meter_connection(port, preferred) as (connection, stream, preferred):
                run_meter_session(connection, stream, feed, batch)
        except OSError as error:
            with METER_LOCK:
                feed['notice'] = ('Mixing Station meter feed timed out.' if isinstance(error, TimeoutError)
                                  else str(error) or 'Mixing Station meter link unavailable.')
            if batch:
                batch = False
                continue
            time.sleep(0.65)


def meter_websocket_upgrade(connection, stream, port, route):
    key = base64.b64encode(secrets.token_bytes(16)).decode()
    connection.sendall((f'GET {route} HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n'
                        f'Upgrade: websocket\r\nConnection: Upgrade\r\n'
                        f'Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n').encode())
    status = stream.readline(2048).split()
    if len(status) < 2 or status[1] != b'101':
        raise OSError('Mixing Station did not upgrade to WebSocket.')
    headers = {}
    for _ in range(32):
        line = stream.readline(2048)
        if line == b'\r\n':
            break
        name, sep, value = line.partition(b':')
        if not sep:
            raise OSError('Invalid Mixing Station WebSocket response.')
        headers[name.lower()] = value.strip()
    else:
        raise OSError('Mixing Station WebSocket headers exceeded the limit.')
    accept = base64.b64encode(hashlib.sha1((key + '258EAFA5-E914-47DA-95CA-C5AB0DC85B11').encode()).digest())
    if headers.get(b'sec-websocket-accept') != accept:
        raise OSError('Invalid Mixing Station WebSocket handshake.')


def meter_send_frame(connection, opcode, payload):
    size = len(payload)
    length = bytes((0x80 | size,)) if size < 126 else bytes((0xfe,)) + struct.pack('!H', size)
    mask = secrets.token_bytes(4)
    encoded = bytes(value ^ mask[index % 4] for index, value in enumerate(payload))
    connection.sendall(bytes((0x80 | opcode,)) + length + mask + encoded)


def meter_read_exact(stream, size):
    result = stream.read(size)
    if len(result) != size:
        raise ConnectionError('Mixing Station WebSocket closed.')
    return result


def meter_messages(connection, stream):
    chunks = bytearray()
    message_opcode = None
    while True:
        flags, count = meter_read_exact(stream, 2)
        opcode = flags & 15
        if flags & 0x70 or count & 0x80:
            raise OSError('Invalid Mixing Station WebSocket frame.')
        if count >= 126:
            count = int.from_bytes(meter_read_exact(stream, 2 if count == 126 else 8), 'big')
        if count > 65536:
            raise OSError('Mixing Station WebSocket frame exceeded the limit.')
        payload = meter_read_exact(stream, count)
        if opcode == 8:
            return
        if opcode == 9:
            meter_send_frame(connection, 10, payload)
            yield None
            continue
        if opcode == 10:
            yield None
            continue
        if opcode in (1, 2):
            chunks.clear()
            message_opcode = opcode
        elif opcode != 0 or message_opcode is None:
            raise OSError('Unexpected Mixing Station WebSocket opcode.')
        chunks.extend(payload)
        if len(chunks) > 65536:
            raise OSError('Mixing Station WebSocket message exceeded the limit.')
        if flags & 0x80:
            if message_opcode in (1, 2):
                yield bytes(chunks)
            chunks.clear()
            message_opcode = None


MIN_SEND_DB = -90.0
MAX_SEND_DB = 10.0


def mix_send_path(number, aux):
    return f'ch.{number - 1}.mix.sends.{aux - 1}.lvl'


def mix_send_db(port, path):
    value = mix_value(port, path)
    if isinstance(value, str):
        try:
            value = float(value)
        except ValueError:
            return None
    if type(value) not in (int, float) or value != value or value == float('inf'):
        return None
    return max(MIN_SEND_DB, min(MAX_SEND_DB, value))


def mix_send_levels(port, aux, wanted):
    def read(item):
        number, name = item
        try:
            db = mix_send_db(port, mix_send_path(number, aux))
        except MixError:
            return None
        return {'input': number, 'name': name, 'db': db} if db is not None else None

    if not wanted:
        return []
    with ThreadPoolExecutor(max_workers=min(8, len(wanted))) as workers:
        return [level for level in workers.map(read, wanted.items()) if level is not None]


def mix_write_post(port, path, target):
    url = f'http://127.0.0.1:{port}/console/data/set/{path}/val'
    # Desktop builds have used both a value object and a bare JSON value.
    for body in ({'value': target, 'format': 'val', 'fade': 0}, target):
        req = urllib.request.Request(url, data=json.dumps(body).encode(), method='POST',
                                     headers={'Content-Type': 'application/json'})
        try:
            with MIX_OPENER.open(req, timeout=1.2) as response:
                raw = response.read(8192)
                is_json = response.headers.get_content_type() == 'application/json'
            if raw and is_json:
                result = json.loads(raw)
                if isinstance(result, dict) and (result.get('errorMsg') or result.get('error')):
                    message = str(result.get('errorMsg') or result.get('error')).lower()
                    if any(word in message for word in ('permission', 'forbidden', 'read-only', 'read only', 'write access')):
                        raise MixError('Mixing Station denied send writes. Enable API write access on the show PC.', 403)
                    if body != target and any(word in message for word in ('payload', 'deserialize', 'body', 'json', 'value type')):
                        continue
                    raise MixError('Mixing Station rejected the send level. No change was confirmed.', 502)
            return
        except urllib.error.HTTPError as error:
            if error.code in (401, 403):
                raise MixError('Mixing Station denied send writes. Enable API write access on the show PC.', 403) from error
            if error.code in (400, 415, 422) and body != target:
                continue
            raise MixError(f'Mixing Station rejected the send write (HTTP {error.code}).', 502) from error
        except (OSError, ValueError) as error:
            if isinstance(error, MixError):
                raise
            raise MixError('Mixing Station did not confirm the send write.', 503) from error
    raise MixError('Mixing Station did not accept the send level format.', 502)


def mix_confirmed_send(config, aux, number, target):
    port = config['port']
    path = mix_send_path(number, aux)
    mix_write_post(port, path, target)
    for delay in (0, .05, .09, .15, .22):
        if delay:
            time.sleep(delay)
        readback = mix_send_db(port, path)
        if readback is not None and (abs(readback - target) <= 0.55
                                     or (target <= -60 and readback == MIN_SEND_DB)):
            return readback
    raise MixError('The aux send did not reach the requested level in Mixing Station.', 502)
