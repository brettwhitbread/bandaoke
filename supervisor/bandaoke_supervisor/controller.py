"""Small independent Windows recovery window. Closing it keeps the show alive."""
from __future__ import annotations

import os
import queue
import threading
import tkinter as tk
from tkinter import messagebox, ttk

from .client import ensure_supervisor
from .config import Config
from .protocol import read_json
from . import git_control


def show(config_path):
    config = Config.from_file(config_path)
    app = tk.Tk()
    app.title('Bandaoke Supervisor')
    app.geometry('760x690')
    app.minsize(700, 620)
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
    git_box = ttk.LabelFrame(frame, text='Version Control — Git', padding=12)
    git_box.pack(fill='x', pady=(14, 0))
    git_status_text = tk.StringVar(value='Checking Git…')
    ttk.Label(git_box, textvariable=git_status_text, wraplength=690).pack(anchor='w')
    commit_row = ttk.Frame(git_box)
    commit_row.pack(fill='x', pady=(10, 6))
    ttk.Label(commit_row, text='Commit message:').pack(side='left')
    commit_message = tk.StringVar(value='Bandaoke update')
    commit_entry = ttk.Entry(commit_row, textvariable=commit_message)
    commit_entry.pack(side='left', fill='x', expand=True, padx=(8, 0))
    git_buttons = ttk.Frame(git_box)
    git_buttons.pack(fill='x')
    rollback_combo = ttk.Combobox(git_box, state='readonly')
    rollback_combo.pack(fill='x', pady=(8, 0))
    rollback_map = {}
    ttk.Label(frame, text='Closing this control window leaves Bandaoke and the supervisor running.',
              wraplength=690).pack(side='bottom', anchor='w', pady=(10, 0))
    events = queue.Queue()
    stopped = threading.Event()
    latest = {}
    client_holder = {}
    busy = {'value': False}
    online = {'value': False}
    buttons = []

    def intentional_exit_seen():
        daemon_id = latest.get('daemon_id')
        if not daemon_id:
            return False
        marker = read_json(config.state_dir / 'intentional_exit.json')
        return bool(isinstance(marker, dict) and marker.get('schema_version') == 1
                    and marker.get('root_id') == config.root_id
                    and marker.get('daemon_id') == daemon_id)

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
        if not online['value']:
            if intentional_exit_seen():
                stopped.set()
                app.destroy()
                return
            if messagebox.askyesno('Supervisor unavailable',
                    'The Supervisor is not responding, so this window cannot send it an exit command.\n\nClose this control window anyway? This does not stop a running Bandaoke server.', parent=app):
                stopped.set()
                app.destroy()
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

    git_busy = {'value': False}
    git_button_widgets = []

    def git_refresh():
        try:
            gs = git_control.status(config_path.parent.parent)
            sync = ''
            if gs['ahead'] is not None:
                sync = f" | ahead {gs['ahead']}, behind {gs['behind']}"
            git_status_text.set(f"main source: {gs['branch']} @ {gs['head']} | " +
                                ('clean' if gs['clean'] else f"{gs['changes']} change(s)") + sync)
            commits = git_control.recent_commits(config_path.parent.parent, 20)
            rollback_map.clear()
            labels = []
            for item in commits:
                label = f"{item['short']}  {item['date']}  {item['subject']}"
                rollback_map[label] = item['hash']
                labels.append(label)
            rollback_combo['values'] = labels
            if labels and rollback_combo.current() < 0:
                rollback_combo.current(0)
        except Exception as exc:
            git_status_text.set('Git unavailable: ' + str(exc))

    def git_task(fn, success):
        if git_busy['value']:
            return
        git_busy['value'] = True
        for widget in git_button_widgets:
            widget.configure(state='disabled')
        def task():
            try:
                fn()
                events.put(('git_success', success))
            except Exception as exc:
                events.put(('git_error', str(exc)))
        threading.Thread(target=task, daemon=True).start()

    def backup_git():
        if not messagebox.askyesno('Backup current Bandaoke version',
                'Create a named local Git restore point now?\n\nAny trackable source changes will be committed first. Files excluded by .gitignore remain excluded.', parent=app):
            return
        git_task(lambda: git_control.backup_current(config_path.parent.parent),
                 'Local restore point created. Use Push to GitHub to copy it off this PC.')

    def commit_git():
        if not messagebox.askyesno('Commit Bandaoke version',
                'Commit all trackable source changes now?\n\nFiles excluded by .gitignore remain excluded.', parent=app):
            return
        git_task(lambda: git_control.commit_current(config_path.parent.parent, commit_message.get()),
                 'Current source version committed locally.')

    def push_git():
        if not messagebox.askyesno('Push Bandaoke to GitHub',
                'Push local main and tags to the configured GitHub origin?\n\nThis never force-pushes.', parent=app):
            return
        git_task(lambda: git_control.push(config_path.parent.parent), 'GitHub backup completed.')

    def rollback_git():
        label = rollback_combo.get()
        commit_hash = rollback_map.get(label)
        if not commit_hash:
            messagebox.showinfo('Select a version', 'Select a commit from the rollback list first.', parent=app)
            return
        if latest.get('state') != 'stopped' or latest.get('operation'):
            messagebox.showerror('Stop Bandaoke first',
                'Stop Bandaoke before restoring source files. The supervisor can remain running.', parent=app)
            return
        question = ('Restore Bandaoke source to:\n\n' + label +
                    '\n\nA safety branch is created at the current version first. '
                    'This changes local source files and does NOT force-push GitHub. Continue?')
        if not messagebox.askyesno('Confirm Git rollback', question, parent=app):
            return
        git_task(lambda: git_control.rollback_to(config_path.parent.parent, commit_hash),
                 'Rollback completed. Start Bandaoke and test before pushing anything.')

    for text, fn in (('Backup Current Version', backup_git), ('Commit Update', commit_git), ('Push to GitHub', push_git), ('Refresh Git', git_refresh), ('Rollback Selected', rollback_git)):
        widget = ttk.Button(git_buttons, text=text, command=fn)
        widget.pack(side='left', padx=(0, 7))
        git_button_widgets.append(widget)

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
                online['value'] = True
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
                online['value'] = False
                busy['value'] = False
                if intentional_exit_seen():
                    stopped.set()
                    app.destroy()
                    return
                state.set('Supervisor unavailable')
                message.set(value + ' Reopen this controller to reconnect.')
            elif kind == 'result':
                message.set('Request accepted; waiting for completion.')
            elif kind == 'git_success':
                git_busy['value'] = False
                git_refresh()
                messagebox.showinfo('Bandaoke Version Control', value, parent=app)
            elif kind == 'git_error':
                git_busy['value'] = False
                git_refresh()
                messagebox.showerror('Bandaoke Version Control', value, parent=app)
            elif kind == 'exit':
                stopped.set()
                app.destroy()
                return
        for button in buttons:
            button.configure(state='disabled' if busy['value'] or not online['value'] or latest.get('operation') or 'client' not in client_holder else 'normal')
        if not git_busy['value']:
            for widget in git_button_widgets:
                widget.configure(state='normal')
        app.after(150, consume)

    git_refresh()
    app.protocol('WM_DELETE_WINDOW', lambda: (stopped.set(), app.destroy()))
    threading.Thread(target=poll, daemon=True).start()
    app.after(150, consume)
    app.mainloop()

