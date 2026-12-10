"""Launch and control the isolated local native audio process."""
import atexit
import json
import os
from pathlib import Path
import secrets
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

ROOT = Path(__file__).resolve().parent
LOCK = threading.RLock()
PROCESS = None
TOKEN = None
PORT = None
LOOPBACK = urllib.request.build_opener(urllib.request.ProxyHandler({}))


@atexit.register
def stop():
    if PROCESS is not None and PROCESS.poll() is None:
        PROCESS.terminate()
        try:
            PROCESS.wait(timeout=3)
        except subprocess.TimeoutExpired:
            PROCESS.kill()


def call(path, data=None, timeout=5):
    req = urllib.request.Request(
        f"http://127.0.0.1:{PORT}/{path}", data=data,
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {TOKEN}"},
    )
    try:
        with LOOPBACK.open(req, timeout=timeout) as response:
            return json.load(response)
    except urllib.error.HTTPError as error:
        raise ValueError(json.load(error).get("error", "Native audio request failed")) from error


def config_path():
    from runtime_v53 import data_root

    active = data_root(ROOT) / "native_audio_config.json"
    legacy = ROOT / "native_audio_config.json"
    if active.is_file() or not legacy.is_file():
        return active
    return legacy


def start():
    global PROCESS, TOKEN, PORT
    config = config_path()
    if not config.is_file():
        raise RuntimeError("Native audio is not configured. Run SETUP_NATIVE_AUDIO.cmd from the update folder.")
    settings = json.loads(config.read_text(encoding="utf-8-sig"))
    folder = settings.get("test_folder") if isinstance(settings, dict) else None
    if not folder:
        raise RuntimeError(f"Native audio configuration is missing test_folder in {config}")
    home = Path(os.path.expandvars(folder)).expanduser()
    python = home / ".test_venv" / "Scripts" / "python.exe"
    dll = home / "native_dlls" / "librubberband-3.dll"
    for path in (python,dll):
        if not path.is_file():
            raise RuntimeError(f"Native audio dependency missing at {path}. Run SETUP_NATIVE_AUDIO.cmd.")

    TOKEN = secrets.token_urlsafe(32)
    audio_env = {**os.environ, "BANDAOKE_AUDIO_SESSION": TOKEN}
    if settings.get("sq_host_api") == "ASIO":
        audio_env["SD_ENABLE_ASIO"] = "1"
    PORT = None
    logs = Path(os.environ["LOCALAPPDATA"]) / "Bandaoke" if os.environ.get("LOCALAPPDATA") else ROOT
    logs.mkdir(parents=True, exist_ok=True)
    log_path = logs / "native_audio_errors.log"
    with tempfile.TemporaryDirectory(prefix="bandaoke-audio-ready-") as run:
        ready = Path(run) / "port"
        with log_path.open("ab") as log:
            log.write(f"\n=== Native audio startup {time.strftime('%Y-%m-%d %H:%M:%S')} ===\n".encode())
            log.flush()
            PROCESS = subprocess.Popen(
                [str(python), str(ROOT / "native_audio_service.py"), "--dll", str(dll),
                 "--port", "0", "--parent-pipe", "--config", str(config), "--ready-file", str(ready)],
                cwd=ROOT, env=audio_env,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=log,
            )
        deadline = time.monotonic() + 25
        while time.monotonic() < deadline:
            if PROCESS.poll() is not None:
                raise RuntimeError(f"Native engine exited with code {PROCESS.returncode}. See {log_path}")
            if ready.is_file():
                PORT = int(ready.read_text(encoding="ascii").strip())
                try:
                    call("status", timeout=1)
                except (OSError, ValueError) as error:
                    stop()
                    raise RuntimeError(f"Native engine opened its port but status failed: {error}. See {log_path}") from error
                return
            time.sleep(.10)
        stop()
        raise RuntimeError(f"Native engine did not report readiness within 25 seconds. See {log_path}")


SERVER_OWNER = "show-server"

def session_status():
    """Inspect the existing service without starting audio on a cold PC."""
    with LOCK:
        if PROCESS is None or PROCESS.poll() is not None or PORT is None:
            return {"ready": False}
        return call("status?owner=" + SERVER_OWNER + "&attach=1")


def request(action=None, *, owner=None):
    entered = time.monotonic()
    with LOCK:
        acquired = time.monotonic()
        if action and action.get("action") in ("release", "intro-stop") and (PROCESS is None or PROCESS.poll() is not None):
            return {"released": False}
        if PROCESS is None or PROCESS.poll() is not None or PORT is None:
            start()
        if action is None:
            return call("status?owner="+urllib.parse.quote(owner) if owner else "status")
        result = call("command", json.dumps(action, allow_nan=False).encode(),
                    timeout=180 if action.get("action") in ("load", "replace") else 40 if action.get("action") == "intro-start" else 5)
        if action.get("action") in ("play", "pause", "live-mutes"):
            result["bridge_timing"] = {"lock_wait_ms": round((acquired-entered)*1000),
                                       "service_ms": round((time.monotonic()-acquired)*1000)}
        return result

# Bandaoke V57 native audio config lookup
