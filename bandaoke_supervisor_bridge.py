"""Small V95 lifecycle adapter; the independent supervisor owns processes.

This module does not open an audio device, edit show state, start subprocesses,
force a process exit, or implement crash recovery. Normal server context-manager
and atexit cleanup remain responsible for releasing in-process resources.
"""
from __future__ import annotations

import hmac
import ipaddress
import json
import os
from pathlib import Path
import threading
import time
import urllib.error
import urllib.request
from urllib.parse import urlsplit

PUBLIC = "/api/settings/show-pc"
HEALTH = "/api/supervisor/health"
STOP = "/api/supervisor/stop"
FORWARDED = ("Forwarded", "X-Forwarded-For", "X-Forwarded-Host", "CF-Connecting-IP", "CF-Ray", "X-Real-IP")
_STOPPING = threading.Event()
_STOP_LOCK = threading.Lock()
class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, message, headers, new_url):
        return None


_LOOPBACK = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())


def managed():
    return os.environ.get("BANDAOKE_SUPERVISED") == "1"


def matches(target):
    try:
        return urlsplit(target).path in (PUBLIC, HEALTH, STOP)
    except ValueError:
        return False


def open_mc_window(original, port):
    """The supervised browser is opened only after the identity health check."""
    if not managed():
        return original(port)
    return None


def _local(handler):
    try:
        if not ipaddress.ip_address(handler.client_address[0]).is_loopback:
            return False
    except ValueError:
        return False
    if any(name in handler.headers for name in FORWARDED):
        return False
    port = int(handler.server.server_address[1])
    return handler.headers.get("Host", "").lower() in {
        f"localhost:{port}", f"127.0.0.1:{port}", f"[::1]:{port}"
    }


def _internal(handler):
    token = os.environ.get("BANDAOKE_SUPERVISOR_SERVER_TOKEN", "")
    supplied = handler.headers.get("Authorization", "")
    return (managed() and bool(os.environ.get("BANDAOKE_SUPERVISOR_INSTANCE")) and len(token) >= 24 and _local(handler)
            and not handler.headers.get("Origin")
            and hmac.compare_digest(supplied.encode(), ("Bearer " + token).encode()))


def _public(handler):
    return (_local(handler) and handler.local_admin() and handler.mc_authorized()
            and not handler.guest_host()
            and handler.headers.get("Sec-Fetch-Site", "none") in ("same-origin", "none"))


def _body(handler):
    if handler.headers.get("Transfer-Encoding"):
        raise ValueError("Transfer encoding is not supported.")
    if handler.headers.get("Content-Type", "").split(";", 1)[0].lower() != "application/json":
        raise ValueError("Use a JSON control request.")
    size = int(handler.headers.get("Content-Length", "0"))
    if not 0 < size <= 4096:
        raise ValueError("Invalid control request size.")
    obj = json.loads(handler.rfile.read(size))
    if not isinstance(obj, dict):
        raise ValueError("Invalid control request.")
    return obj


def playback_warning(namespace):
    """Read existing metadata only; never lazily start the native audio engine."""
    connect = namespace.get("connect")
    if not callable(connect):
        raise RuntimeError("The server database connection is unavailable.")
    with connect() as db:
        db.execute("SELECT 1").fetchone()
        entry = db.execute(
            "SELECT song FROM entries WHERE show_id=(SELECT id FROM shows WHERE active=1) "
            "AND status='performing' ORDER BY id LIMIT 1"
        ).fetchone()
    if entry:
        return "On stage: " + str(entry["song"]) + ". This action may interrupt playback."
    telemetry = dict(namespace.get("TRANSPORT_TELEMETRY", {}))
    received = telemetry.get("received_monotonic")
    if (telemetry.get("playing") and isinstance(received, (int, float))
            and 0 <= time.monotonic() - received < 5):
        return "A song is playing. This action may interrupt playback."
    return ""


def _proxy(path, data=None):
    base = os.environ.get("BANDAOKE_SUPERVISOR_CONTROL_URL", "")
    token = os.environ.get("BANDAOKE_SUPERVISOR_CONTROL_TOKEN", "")
    url = urlsplit(base)
    if (url.scheme != "http" or url.hostname != "127.0.0.1" or not url.port
            or url.path not in ("", "/") or url.query or url.fragment
            or url.username or url.password or len(token) < 24):
        raise RuntimeError("Supervisor connection is unavailable. Open Bandaoke Control.")
    request = urllib.request.Request(base.rstrip("/") + path,
        data=None if data is None else json.dumps(data).encode(),
        headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"})
    try:
        with _LOOPBACK.open(request, timeout=4) as reply:
            raw = reply.read(65537)
            if len(raw) > 65536:
                raise ValueError("Supervisor response is too large.")
            body = json.loads(raw)
            if not isinstance(body, dict):
                raise ValueError("Invalid supervisor response.")
            return reply.status, body
    except urllib.error.HTTPError as exc:
        if 300 <= exc.code < 400:
            raise RuntimeError("Supervisor redirect was blocked. Open Bandaoke Control.") from exc
        try:
            raw = exc.read(65537)
            if len(raw) > 65536:
                raise ValueError()
            body = json.loads(raw)
            if not isinstance(body, dict):
                raise ValueError()
        except (ValueError, TypeError):
            body = {"error": "Supervisor rejected the command. Open Bandaoke Control."}
        return exc.code, body
    except (OSError, ValueError) as exc:
        raise RuntimeError("Supervisor is unavailable. Open Bandaoke Control.") from exc


def serve(handler, root, namespace):
    path = urlsplit(handler.path).path
    if path in (HEALTH, STOP):
        if not _internal(handler):
            return handler.send(403, {"error": "Supervisor authentication required."})
        if path == HEALTH:
            if handler.command != "GET":
                return handler.send(405, {"error": "GET required."})
            try:
                warning = playback_warning(namespace)
            except Exception:
                return handler.send(503, {"ready": False, "error": "Server database is not ready."})
            return handler.send(200, {
                "instance": os.environ.get("BANDAOKE_SUPERVISOR_INSTANCE", ""),
                "pid": os.getpid(), "ready": not _STOPPING.is_set(),
                "stopping": _STOPPING.is_set(), "warning": warning,
                "app_root": str(Path(root).resolve()), "readiness": "http-and-database",
            })
        if handler.command != "POST":
            return handler.send(405, {"error": "POST required."})
        try:
            payload = _body(handler)
            if payload.get("instance") != os.environ.get("BANDAOKE_SUPERVISOR_INSTANCE"):
                return handler.send(409, {"error": "Server instance changed; stop was not applied."})
        except (ValueError, TypeError):
            return handler.send(400, {"error": "Invalid stop request."})
        with _STOP_LOCK:
            already_stopping = _STOPPING.is_set()
            _STOPPING.set()
        try:
            return handler.send(202, {"accepted": True, "stopping": True,
                                      "instance": os.environ.get("BANDAOKE_SUPERVISOR_INSTANCE", "")})
        finally:
            if not already_stopping:
                # shutdown() must run outside the serve_forever thread. The
                # server's existing with/atexit cleanup then runs normally.
                threading.Thread(target=handler.server.shutdown, name="supervisor-graceful-stop", daemon=True).start()

    if path != PUBLIC:
        return handler.send(404, {"error": "Unknown supervisor route."})
    if not _public(handler):
        return handler.send(403, {"error": "Open Settings on localhost on the show PC."})
    if handler.command == "GET":
        try:
            warning = playback_warning(namespace)
        except Exception:
            warning = "Playback status could not be checked. Review the show before stopping."
        if not managed():
            return handler.send(200, {"managed": False, "restart_available": False, "warning": warning,
                "message": "Start Bandaoke with START_BANDAOKE_SUPERVISED to enable these controls."})
        try:
            code, body = _proxy("/status")
            if code != 200:
                return handler.send(code, body)
            return handler.send(200, {**body, "managed": True, "restart_available": True,
                "warning": warning, "instance": os.environ.get("BANDAOKE_SUPERVISOR_INSTANCE", "")})
        except RuntimeError as exc:
            return handler.send(503, {"error": str(exc)})
    if handler.command != "POST":
        return handler.send(405, {"error": "POST required."})
    if handler.headers.get("Origin", "").lower() != "http://" + handler.headers.get("Host", "").lower():
        return handler.send(403, {"error": "Open Settings directly on the show PC."})
    if not managed():
        return handler.send(409, {"error": "Start Bandaoke with START_BANDAOKE_SUPERVISED first."})
    try:
        data = _body(handler)
        action = {"shutdown": "stop", "shutdown_supervisor": "stop_exit", "restart": "restart", "stop": "stop", "open_browser": "open_browser", "open_control": "open_control"}.get(data.get("action"))
        if action is None:
            raise ValueError("Unknown supervisor command.")
        code, body = _proxy("/command", {"action": action,
            "acknowledge": data.get("acknowledged_warning", data.get("acknowledge", ""))})
        return handler.send(code, body)
    except (ValueError, TypeError) as exc:
        return handler.send(400, {"error": str(exc)})
    except RuntimeError as exc:
        return handler.send(503, {"error": str(exc)})
