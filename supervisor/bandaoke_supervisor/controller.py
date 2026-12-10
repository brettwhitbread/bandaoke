"""Small independent Windows recovery window. Closing it keeps the show alive."""
from __future__ import annotations

import os
import queue
import threading
import tkinter as tk
from tkinter import messagebox, ttk

from .client import ensure_supervisor


def show(config_path):
    app = tk.Tk()
    app.title('Bandaoke Supervisor')
    app.geometry('670x410')
    app.minsize(620, 370)
    frame = ttk.Frame(app, padding=20)
    frame.pack(fill='both', expand=True)
    ttk.Label(frame, text='Bandaoke Supervisor', font=('Segoe UI', 18, 'bold')).pack(anchor='w')
    ttk.Label(frame, text='Independent controls for the show PC').pack(anchor='w', pady=(0, 16))
    state = tk.StringVar(value='Connecting…')
    message = tk.StringVar(value='')
    warning = tk.StringVar(value='')
    detail = tk.StringVar(value='')
    ttk.Label(frame, textvariable=state, font=('Segoe UI', 12, 'bold')).pack(anchor='w')
    ttk.Label(frame, textvariable=message, wraplength=610).pack(anchor='w', pady=8)
    ttk.Label(frame, textvariable=warning, wraplength=610, foreground='#9b4300').pack(anchor='w')
    ttk.Label(frame, textvariable=detail, wraplength=610).pack(anchor='w', pady=8)
    row = ttk.Frame(frame)
    row.pack(anchor='w', pady=12)
    recovery = ttk.Frame(frame)
    recovery.pack(anchor='w')
    ttk.Label(frame, text='Closing this control window leaves Bandaoke and the supervisor running.',
              wraplength=610).pack(side='bottom', anchor='w', pady=(10, 0))
    events = queue.Queue()
    stopped = threading.Event()
    latest = {}
    client_holder = {}
    busy = {'value': False}
    buttons = []

    def background(fn):
        def task():
            try:
                events.put(('result', fn()))
            except Exception as exc:
                events.put(('error', str(exc)))
        threading.Thread(target=task, daemon=True).start()

    def command(action):
        if busy['value'] or 'client' not in client_holder:
            return
        if action in ('stop', 'restart', 'force_stop'):
            question = {'stop': 'Stop Bandaoke?', 'restart': 'Restart Bandaoke?',
                        'force_stop': 'Force-stop the managed Bandaoke server and its children? Unsaved operations may be lost. Use this only if normal shutdown has failed.'}[action]
            if latest.get('warning'):
                question = latest['warning'] + '\n\n' + question
            if not messagebox.askyesno('Bandaoke lifecycle control', question, parent=app):
                return
        busy['value'] = True
        background(lambda: client_holder['client'].command(action, acknowledge=latest.get('warning', ''), force=action == 'force_stop'))

    for text, action in (('Start', 'start'), ('Restart', 'restart'), ('Stop', 'stop'), ('Open workspace', 'open_browser')):
        button = ttk.Button(row, text=text, command=lambda a=action: command(a))
        button.pack(side='left', padx=(0, 7))
        buttons.append(button)
    force = ttk.Button(recovery, text='Force stop managed processes', command=lambda: command('force_stop'))
    force.pack(side='left', padx=(0, 10))
    buttons.append(force)

    def logs():
        path = latest.get('log_directory')
        if path and os.name == 'nt':
            os.startfile(path)
    ttk.Button(recovery, text='Open logs', command=logs).pack(side='left')

    def exit_supervisor():
        if busy['value'] or 'client' not in client_holder:
            return
        if latest.get('state') != 'stopped' or latest.get('operation'):
            messagebox.showinfo('Supervisor still needed', 'Stop Bandaoke first, then exit the supervisor.', parent=app)
            return
        busy['value'] = True
        def task():
            try:
                client_holder['client'].exit()
                events.put(('exit', None))
            except Exception as exc:
                events.put(('error', str(exc)))
        threading.Thread(target=task, daemon=True).start()
    ttk.Button(recovery, text='Exit supervisor', command=exit_supervisor).pack(side='left', padx=(10, 0))

    def poll():
        try:
            client = ensure_supervisor(config_path)
            client_holder['client'] = client
            while not stopped.is_set():
                try:
                    events.put(('status', client.status()))
                except Exception as exc:
                    events.put(('offline', str(exc)))
                stopped.wait(1)
        except Exception as exc:
            events.put(('error', str(exc)))

    def consume():
        while True:
            try:
                kind, value = events.get_nowait()
            except queue.Empty:
                break
            if kind == 'status':
                latest.clear()
                latest.update(value)
                state.set(value['state'].replace('_', ' ').title())
                message.set(value.get('error') or value.get('message', ''))
                warning.set(value.get('warning') or '')
                detail.set('Server: ' + ('ready' if value.get('server_ready') else 'not ready') +
                           '    Workspace: ' + ('open' if value.get('browser_running') else 'closed') +
                           '    Port: ' + str(value.get('app_port', '')))
                if not value.get('operation'):
                    busy['value'] = False
            elif kind == 'error':
                busy['value'] = False
                message.set(value)
            elif kind == 'offline':
                state.set('Supervisor unavailable')
                message.set(value + ' Reopen this controller to reconnect.')
            elif kind == 'result':
                message.set('Request accepted; waiting for completion.')
            elif kind == 'exit':
                stopped.set()
                app.destroy()
                return
        for button in buttons:
            button.configure(state='disabled' if busy['value'] or latest.get('operation') or 'client' not in client_holder else 'normal')
        app.after(150, consume)

    app.protocol('WM_DELETE_WINDOW', lambda: (stopped.set(), app.destroy()))
    threading.Thread(target=poll, daemon=True).start()
    app.after(150, consume)
    app.mainloop()

