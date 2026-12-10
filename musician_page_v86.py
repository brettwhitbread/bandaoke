"""Identify the standalone Musician display before any browser script runs."""
import re


def render(page):
    page = re.sub(br'<title>[^<]*</title>', b'<title>Bandaoke - Musician</title>', page, count=1)
    page = re.sub(br'(<html\b[^>]*\bclass=")', br'\1musician-new pad-mode ', page, count=1)
    page = page.replace(b'<span>BAND LEADER</span>', b'<span>MUSICIAN</span>', 1)
    page = page.replace(b'id="leaderShow"', b'id="leaderShow" hidden', 1)
    rules = b"""<style>
#leaderShow,#keyDown,#keyUp,#bpmDown,#bpmUp {display:none!important}
</style>"""
    page = page.replace(b'</head>', rules + PHONE_LAYOUT + b'</head>', 1)
    page = page.replace(b'<section class="card">\n <div class="row"><strong id="songTitle">',
                        b'<section class="card musician-flow"><div class="row"><strong id="songTitle">', 1)
    page = page.replace(b'id="canvasWrap">', b'id="canvasWrap"><strong id="phoneSongTitle"></strong>', 1)
    page = page.replace(b'</body>', PHONE_CHAT_LINE + PHONE_CHAT + b'</body>', 1)
    notice = (b'<p id="musicianStartup85" role="status">Starting Musician display. '
              b'If this message remains, this browser may be too old to run the live flow.</p>')
    page = page.replace(
        b'<header>',
        b'<header id="musicianHeader" style="border:0!important;border-bottom:0!important;box-shadow:none!important;background-image:none!important">',
        1,
    )
    page = page.replace(b'</header>', b'</header>' + notice, 1)
    page = page.replace(b'if(musicianNew){\n', b"""if(musicianNew){
  document.getElementById('musicianStartup85').hidden=true;
""", 1)
    # Render the refresh control for workspace and standalone Musician views.
    page = page.replace(b'</header>', b'<button type="button" id="padRefresh95" aria-label="Refresh page and reconnect to show PC">Refresh</button><style>\n#padRefresh95{position:static!important;order:99;margin-left:auto!important;flex:0 0 auto;align-self:center;min-height:30px;padding:4px 10px;font:600 13px/1.2 sans-serif;white-space:nowrap;touch-action:manipulation}\n.padAccessRow95{display:flex;align-items:center;gap:8px;justify-content:space-between}\n</style><script>(function(){\nvar button=document.getElementById(\'padRefresh95\');\nif(/^(localhost|127\\.0\\.0\\.1|\\[::1\\])$/i.test(location.hostname)){button.parentNode.removeChild(button);return}\nbutton.onclick=function(){\n var page=window;\n try{if(window.top.location.origin===location.origin)page=window.top}catch(e){}\n var req=new XMLHttpRequest();\n button.disabled=true;button.textContent=\'Checking\xe2\x80\xa6\';\n function retry(){button.disabled=false;button.textContent=\'Retry refresh\'}\n req.onload=function(){if(req.status>=200&&req.status<400)page.location.reload();else retry()};\n req.onerror=req.ontimeout=retry;\n req.open(\'GET\',location.pathname+location.search+(location.search?\'&\':\'?\')+\'refresh95=\'+Date.now(),true);\n req.timeout=4000;req.send();\n};\n})();</script>' + b'</header>', 1)
    page = page.replace(b'</body>', b'<script src="/musician/aux2.js"></script></body>', 1)
    return page


def legacy(request, agent):
    from urllib.parse import parse_qs
    options = parse_qs(request.query, keep_blank_values=True)
    ios = re.search(r'\bCPU(?: iPhone)? OS (\d+)', agent)
    safari = re.search(r'\bVersion/(\d+).*Safari/', agent)
    version = ios or safari
    return 'legacy' in options or bool(version and int(version[1]) < 16)


PHONE_LAYOUT = b"""<style>
#musicianPhoneChat,#phoneSongTitle{display:none}
#musicianHeader::before,#musicianHeader::after{content:none!important;display:none!important}
@media (orientation:landscape) and (max-height:500px) {
 html.musician-new,html.musician-new body{border-top:0!important;box-shadow:none!important}
 html.musician-new::before,html.musician-new::after,html.musician-new body::before,html.musician-new header::before,
 html.musician-new body::after,html.musician-new header::after{content:none!important}
 html.musician-new body{display:flex;flex-direction:column;gap:2px;box-sizing:border-box;
  height:100vh;height:100dvh;min-height:0!important;margin:0 auto!important;
  padding:2px 5px 30px!important}
 html.musician-new.bandaoke-operator body > header{flex:none;gap:4px;margin:0!important;padding:0!important;
  min-height:0!important;border:0!important;border-image:none!important;
  background-image:none!important;box-shadow:none!important}
 html.musician-new.bandaoke-operator body > header::before,
 html.musician-new.bandaoke-operator body > header::after{content:none!important;display:none!important;
  border:0!important;background:none!important;box-shadow:none!important}
 html.musician-new header h1{font-size:14px;line-height:1.1;margin:0;border:0!important}
 html.musician-new header select{min-height:20px;padding:1px 4px;font-size:11px}
 html.musician-new .musician-flow{display:flex;flex:1 1 0;flex-direction:column;
  gap:2px;min-height:0;margin:0!important;padding:2px!important;border-top:0!important}
 html.musician-new .musician-flow > .row{gap:4px;margin:0!important;min-height:0;line-height:1.1}
 html.musician-new .musician-flow .controls{flex:none;gap:3px;margin:0!important;padding:0}
 html.musician-new .controls label,html.musician-new .controls button,
 html.musician-new .controls select{padding-top:0;padding-bottom:0;min-height:20px}
 html.musician-new #canvasWrap{flex:1 1 0;height:auto!important;min-height:0!important;border-top:0!important}
 html.musician-new .musician-flow > .row:has(#songTitle){display:none!important}
 html.musician-new #phoneSongTitle{display:block;position:absolute;z-index:1;top:0;left:0;
  max-width:29%;padding:1px 4px;background:#0b1527;font-size:11px;line-height:14px;
  overflow:hidden;text-overflow:ellipsis;white-space:nowrap;pointer-events:none}
 html.musician-new #canvasWrap canvas{height:100%}
 html.musician-new #songSectionStrip{flex:none;height:17px!important;margin:0!important}
 html.musician-new #songSectionStrip > div{height:100%;line-height:17px}
 html.musician-new .musician-phone-queue{flex:none;margin:0!important;padding:1px 4px!important;
  font-size:50%!important;line-height:1.15;border-top:0!important}
 html.musician-new .musician-phone-queue strong,html.musician-new .musician-phone-queue div{font-size:inherit!important;margin:0}
 html.musician-new .musician-phone-queue div{white-space:pre-line}
 html.musician-new .team-operator-chat:not(.phone-chat-open),
 html.musician-new #teamDock:not(.phone-chat-open),
 html.musician-new [data-musician-chat-dock]:not(.phone-chat-open){display:none!important}
 html.musician-new .team-operator-chat.phone-chat-open,
 html.musician-new #teamDock.phone-chat-open,
 html.musician-new [data-musician-chat-dock].phone-chat-open{display:block!important;position:fixed!important;
  z-index:10002!important;left:0!important;right:0!important;bottom:0!important;box-sizing:border-box!important;
  max-height:48vh!important;margin:0!important;padding:5px!important;overflow:auto!important;
  background:#181d31!important;border:1px solid #ff72d5!important;border-bottom:0!important;border-radius:0!important}
 html.musician-new .phone-chat-open form{display:flex!important;flex-wrap:wrap!important;gap:4px!important;margin:3px 0!important}
 html.musician-new .phone-chat-open input{font-size:16px!important}
 html.musician-new .phone-chat-open [data-log],
 html.musician-new .phone-chat-open [role="log"],
 html.musician-new .phone-chat-open #chatLog{display:block!important;max-height:19vh!important;overflow:auto!important}
 html.musician-new .phone-chat-open [data-phone-chat-close]{float:right!important;display:block!important;
  min-height:24px!important;padding:1px 8px!important;margin:0 0 3px 5px!important}
 html.musician-new #musicianPhoneChat[aria-expanded="true"]{display:none!important}
 html.musician-new #musicianPhoneChat{position:fixed;z-index:10000;left:0;right:0;bottom:0;
  padding:0 5px;background:#181d31;border-top:1px solid #ff72d5;display:block;height:25px;line-height:25px;
  overflow:hidden;white-space:nowrap;text-overflow:ellipsis;font-size:12px;text-align:left;touch-action:manipulation;
  min-height:25px!important;border-radius:0;
  user-select:none;-webkit-user-select:none;-webkit-touch-callout:none}
}
[data-phone-chat-close]{display:none}
</style>"""


PHONE_CHAT_LINE = b"""<button type="button" id="musicianPhoneChat" aria-expanded="false">Team chat</button>"""


PHONE_CHAT = b"""<script>
(function () {
 var chat = document.getElementById('musicianPhoneChat');
 var requestId = 0, fallbackRows = [], currentDock = null;
 var dockSelector = '.team-operator-chat,#teamDock,[data-musician-chat-dock]';
 function getDock() {
  var dock = document.querySelector(dockSelector);
  if (dock) return dock;
  var log = document.querySelector('#chatLog,[data-log]');
  if (!log || !log.parentElement) return null;
  // Older chat widgets may omit the shared class.
  for (var parent = log.parentElement; parent && parent !== document.body; parent = parent.parentElement) {
   if (parent.querySelector('form')) {
    parent.setAttribute('data-musician-chat-dock', '');
    return parent;
   }
  }
  return null;
 }
 function prepareDock(dock) {
  if (!dock || dock.querySelector('[data-phone-chat-close]')) return;
  currentDock = dock;
  var closeButton = document.createElement('button');
  closeButton.type = 'button';
  closeButton.textContent = 'Close chat';
  closeButton.setAttribute('data-phone-chat-close', '');
  closeButton.addEventListener('click', function () { closeChat(); });
  var summary = dock.tagName === 'DETAILS' && dock.querySelector('summary');
  dock.insertBefore(closeButton, summary ? summary.nextSibling : dock.firstChild);
 }
 function refreshChat() {
  var dock = getDock();
  var log = dock && dock.querySelector('[data-log],[role="log"],#chatLog');
  var rows = log ? Array.from(log.children).map(function (row) { return row.textContent; }) : [];
  if (log && !rows.length && log.textContent.trim()) rows = log.textContent.trim().split(/\\r?\\n/);
  if (!rows.length) rows = fallbackRows;
  var message = rows.length ? 'Team chat | ' + rows[rows.length - 1] : 'Team chat';
  if (chat.textContent !== message) chat.textContent = message;
  return !!rows.length;
 }
 function openChat() {
  var dock = getDock();
  if (!dock) return;
  prepareDock(dock);
  currentDock = dock;
  if (dock.tagName === 'DETAILS') dock.open = true;
  dock.classList.add('phone-chat-open');
  chat.setAttribute('aria-expanded', 'true');
  var log = dock.querySelector('[data-log],[role="log"],#chatLog');
  if (log) log.scrollTop = log.scrollHeight;
  var hasMessages = refreshChat();
  if (hasMessages || !window.fetch) return;
  var id = ++requestId;
  window.fetch('/api/operator/team-chat', {cache:'no-store'}).then(function (response) {
   return response.ok ? response.json() : null;
  }).then(function (data) {
   if (id !== requestId || !data || !Array.isArray(data.messages)) return;
   fallbackRows = data.messages.map(function (entry) { return entry.sender + ' \\u00b7 ' + entry.text; });
   refreshChat();
  }).catch(function () {});
 }
 function closeChat() {
  if (!currentDock) return;
  currentDock.classList.remove('phone-chat-open');
  if (currentDock.tagName === 'DETAILS') currentDock.open = false;
  chat.setAttribute('aria-expanded', 'false');
 }
 chat.addEventListener('click', openChat);
 function update() {
  refreshChat();
  var title = document.getElementById('songTitle');
  var overlay = document.getElementById('phoneSongTitle');
  if (title && overlay && title.textContent !== overlay.textContent) overlay.textContent = title.textContent;
  var cards = document.querySelectorAll('body > section.card:not(.musician-flow):not(.musician-phone-queue)');
  for (var i = 0; i < cards.length; i++) {
   var heading = cards[i].firstElementChild;
   if (heading && /^Next (four|4) songs$/i.test(heading.textContent.trim())) {
    cards[i].classList.add('musician-phone-queue');
   }
  }
 }
 update();
 new MutationObserver(update).observe(document.body, {childList:true,characterData:true,subtree:true});
}());
</script>"""
