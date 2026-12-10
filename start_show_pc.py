"""Start the local show server at Windows sign-in, or open the running workspace."""
from pathlib import Path
import os
import subprocess
import sys
import urllib.request
import webbrowser
import json

root = Path(__file__).resolve().parent
port = int(os.environ.get('PORT', '8765'))
url = f'http://localhost:{port}'
try:
    with urllib.request.urlopen(url + '/api/mc/status', timeout=2) as response:
        running = 'authenticated' in json.load(response)
except (OSError, ValueError):
    running = False
if running:
    webbrowser.open(url + '/workspace#mc')
else:
    subprocess.Popen([sys.executable, str(root / 'server.py')], cwd=root)
