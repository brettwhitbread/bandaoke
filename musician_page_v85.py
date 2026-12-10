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
    page = page.replace(b'</head>', rules + b'</head>', 1)
    notice = (b'<p id="musicianStartup85" role="status">Starting Musician display. '
              b'If this message remains, this browser may be too old to run the live flow.</p>')
    page = page.replace(b'</header>', b'</header>' + notice, 1)
    page = page.replace(b'if(musicianNew){\n', b"""if(musicianNew){
  document.getElementById('musicianStartup85').hidden=true;
""", 1)
    return page
