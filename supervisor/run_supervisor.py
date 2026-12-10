"""Bandaoke Supervisor entry point (Python 3.10+, no third-party packages)."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys
import time

from bandaoke_supervisor.config import Config, preflight
from bandaoke_supervisor.client import Client, ensure_supervisor


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', type=Path, default=Path(__file__).with_name('config.json'))
    parser.add_argument('action', choices=('start', 'restart', 'stop', 'status', 'open_browser', 'force_stop', 'control', 'daemon', 'check', 'exit'))
    parser.add_argument('--acknowledge', default='', help='Exact current playback warning for a deliberate CLI stop/restart.')
    parser.add_argument('--confirm-force', action='store_true', help='Explicitly permit force_stop of the owned process tree.')
    args = parser.parse_args(argv)
    if sys.version_info < (3, 10):
        raise RuntimeError('Python 3.10 or later is required.')
    config = Config.from_file(args.config)
    if args.action == 'daemon':
        from bandaoke_supervisor.daemon import serve
        from bandaoke_supervisor.locking import AlreadyRunning
        try:
            serve(config)
        except AlreadyRunning:
            pass  # Concurrent launchers connect to the existing supervisor.
        return 0
    if args.action == 'control':
        from bandaoke_supervisor.controller import show
        show(args.config)
        return 0
    if args.action == 'check':
        preflight(config)
        print('Preflight passed. Existing application files and data are present; Windows live validation is still required.')
        return 0
    if args.action == 'status':
        print(json.dumps(Client(config).status(), indent=2))
        return 0
    client = ensure_supervisor(args.config)
    if args.action == 'exit':
        print(json.dumps(client.exit()))
        return 0
    current = client.status()
    if args.action == 'start' and current.get('operation') and current.get('state') == 'starting':
        result = {'accepted': True, 'operation': current['operation'], 'already_starting': True}
    else:
        result = client.command(args.action, acknowledge=args.acknowledge, force=args.confirm_force)
    if sys.stdout is not None:
        print(json.dumps(result))
    # Native launcher is intentionally quick; GUI/controller tracks completion.
    if args.action == 'start' and sys.executable.lower().endswith('pythonw.exe'):
        deadline = time.monotonic() + config.startup_timeout + 15
        while time.monotonic() < deadline:
            state = client.status()
            if not state.get('operation'):
                if state.get('error'):
                    raise RuntimeError(state['error'])
                break
            time.sleep(.3)
    return 0


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except Exception as exc:
        if sys.executable.lower().endswith('pythonw.exe'):
            import tkinter as tk
            from tkinter import messagebox
            window = tk.Tk()
            window.withdraw()
            messagebox.showerror('Bandaoke Supervisor', str(exc), parent=window)
            window.destroy()
        else:
            print('Bandaoke Supervisor: ' + str(exc), file=sys.stderr)
        raise SystemExit(1)
