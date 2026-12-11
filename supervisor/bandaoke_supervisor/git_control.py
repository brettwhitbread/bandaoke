"""Conservative Git operations for the Bandaoke supervisor UI."""
from __future__ import annotations

import os
from pathlib import Path
import re
import shutil
import subprocess
import datetime as dt
import json
import sys
import tempfile


class GitError(RuntimeError):
    pass


def _git_executable():
    path = shutil.which('git')
    if not path and os.name == 'nt':
        candidates = [
            Path(os.environ.get('ProgramFiles', r'C:\Program Files')) / 'Git/cmd/git.exe',
            Path(os.environ.get('LOCALAPPDATA', '')) / 'Programs/Git/cmd/git.exe',
        ]
        path = next((str(p) for p in candidates if p.is_file()), None)
    if not path:
        raise GitError('Git for Windows was not found. Install Git and reopen the supervisor.')
    return path


def _run(root, *args, timeout=45, check=True):
    root = Path(root).resolve()
    if not (root / '.git').exists():
        raise GitError('This Bandaoke folder is not a Git repository: ' + str(root))
    env = os.environ.copy()
    env['GIT_TERMINAL_PROMPT'] = '0'
    flags = subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0
    try:
        result = subprocess.run([_git_executable(), *args], cwd=root, env=env,
                                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, text=True, encoding='utf-8',
                                errors='replace', timeout=timeout, creationflags=flags)
    except subprocess.TimeoutExpired as exc:
        raise GitError('Git operation timed out. No retry was attempted automatically.') from exc
    output = (result.stdout or '').strip()
    if check and result.returncode:
        raise GitError(output or ('Git exited with code ' + str(result.returncode)))
    return result.returncode, output




def _run_write(root, *args, timeout=180, check=True):
    """Run a Git command with UAC elevation on Windows, without elevating the Supervisor."""
    root = Path(root).resolve()
    if not (root / '.git').exists():
        raise GitError('This Bandaoke folder is not a Git repository: ' + str(root))
    if os.name != 'nt':
        return _run(root, *args, timeout=timeout, check=check)

    helper = Path(__file__).with_name('git_write_helper.py')
    if not helper.is_file():
        raise GitError('The elevated Git helper is missing. Reinstall the Supervisor update.')
    result_dir = Path(tempfile.gettempdir()) / 'BandaokeSupervisorGit'
    result_dir.mkdir(parents=True, exist_ok=True)
    result_path = result_dir / ('git-result-' + os.urandom(8).hex() + '.json')

    # ShellExecuteEx with the "runas" verb gives only this one Git operation admin rights.
    import ctypes
    from ctypes import wintypes

    class SHELLEXECUTEINFOW(ctypes.Structure):
        _fields_ = [
            ('cbSize', wintypes.DWORD), ('fMask', wintypes.ULONG),
            ('hwnd', wintypes.HWND), ('lpVerb', wintypes.LPCWSTR),
            ('lpFile', wintypes.LPCWSTR), ('lpParameters', wintypes.LPCWSTR),
            ('lpDirectory', wintypes.LPCWSTR), ('nShow', ctypes.c_int),
            ('hInstApp', wintypes.HINSTANCE), ('lpIDList', ctypes.c_void_p),
            ('lpClass', wintypes.LPCWSTR), ('hkeyClass', wintypes.HKEY),
            ('dwHotKey', wintypes.DWORD), ('hIconOrMonitor', wintypes.HANDLE),
            ('hProcess', wintypes.HANDLE),
        ]

    python_exe = str(Path(sys.executable))
    params = subprocess.list2cmdline([str(helper), '--root', str(root), '--result', str(result_path), '--', *map(str, args)])
    SEE_MASK_NOCLOSEPROCESS = 0x00000040
    SW_HIDE = 0
    info = SHELLEXECUTEINFOW()
    info.cbSize = ctypes.sizeof(info)
    info.fMask = SEE_MASK_NOCLOSEPROCESS
    info.lpVerb = 'runas'
    info.lpFile = python_exe
    info.lpParameters = params
    info.lpDirectory = str(root)
    info.nShow = SW_HIDE

    shell32 = ctypes.WinDLL('shell32', use_last_error=True)
    kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
    if not shell32.ShellExecuteExW(ctypes.byref(info)):
        error = ctypes.get_last_error()
        result_path.unlink(missing_ok=True)
        if error == 1223:
            raise GitError('Administrator approval was cancelled. No Git changes were made.')
        raise GitError(f'Unable to start the elevated Git operation (Windows error {error}).')
    try:
        wait_ms = int(timeout * 1000)
        result = kernel32.WaitForSingleObject(info.hProcess, wait_ms)
        if result == 0x00000102:  # WAIT_TIMEOUT
            raise GitError('Elevated Git operation timed out. It was not retried automatically.')
        exit_code = wintypes.DWORD()
        if not kernel32.GetExitCodeProcess(info.hProcess, ctypes.byref(exit_code)):
            raise GitError('Unable to read the elevated Git operation result.')
    finally:
        kernel32.CloseHandle(info.hProcess)

    try:
        payload = json.loads(result_path.read_text(encoding='utf-8')) if result_path.is_file() else {}
    finally:
        result_path.unlink(missing_ok=True)
    code = int(payload.get('returncode', exit_code.value))
    output = str(payload.get('output', '')).strip()
    if check and code:
        raise GitError(output or ('Git exited with code ' + str(code)))
    return code, output

def status(root):
    _, branch = _run(root, 'branch', '--show-current')
    _, head = _run(root, 'rev-parse', '--short=12', 'HEAD')
    _, porcelain = _run(root, 'status', '--porcelain=v1', '--untracked-files=all')
    remote_code, remote = _run(root, 'remote', 'get-url', 'origin', check=False)
    upstream_code, upstream = _run(root, 'rev-parse', '--abbrev-ref', '--symbolic-full-name', '@{u}', check=False)
    ahead = behind = None
    if upstream_code == 0:
        code, counts = _run(root, 'rev-list', '--left-right', '--count', '@{u}...HEAD', check=False)
        if code == 0 and re.fullmatch(r'\d+\s+\d+', counts):
            behind, ahead = map(int, counts.split())
    lines = porcelain.splitlines() if porcelain else []
    return {
        'branch': branch or '(detached)', 'head': head, 'clean': not lines,
        'changes': len(lines), 'origin': remote if remote_code == 0 else '',
        'upstream': upstream if upstream_code == 0 else '', 'ahead': ahead, 'behind': behind,
    }


def recent_commits(root, limit=20):
    limit = max(1, min(int(limit), 50))
    _, output = _run(root, 'log', f'-n{limit}', '--date=iso-local', '--pretty=format:%H%x1f%h%x1f%ad%x1f%s')
    commits = []
    for line in output.splitlines():
        parts = line.split('\x1f', 3)
        if len(parts) == 4:
            commits.append({'hash': parts[0], 'short': parts[1], 'date': parts[2], 'subject': parts[3]})
    return commits


def commit_current(root, message):
    message = ' '.join(str(message or '').split()).strip()
    if not message:
        raise GitError('Enter a commit message describing this working version.')
    if len(message) > 160:
        raise GitError('Commit message must be 160 characters or fewer.')
    current = status(root)
    if current['clean']:
        raise GitError('There are no source changes to commit.')
    # Respect .gitignore; never force-add excluded live data/secrets.
    _run_write(root, 'add', '--all')
    code, staged = _run(root, 'diff', '--cached', '--quiet', check=False)
    if code == 0:
        raise GitError('There are no trackable changes after applying .gitignore.')
    if code != 1:
        raise GitError(staged or 'Unable to inspect staged changes.')
    _run_write(root, 'commit', '-m', message, timeout=90)
    return status(root)



def backup_current(root):
    """Create a named local restore point; commit trackable changes first if needed."""
    current = status(root)
    stamp = dt.datetime.now().strftime('%Y%m%d-%H%M%S')
    if not current['clean']:
        commit_current(root, 'Backup current version ' + stamp)
    tag = 'backup-' + stamp
    _run_write(root, 'tag', '-a', tag, '-m', 'Bandaoke supervisor backup ' + stamp)
    return {'tag': tag, **status(root)}

def push(root):
    current = status(root)
    if not current['origin']:
        raise GitError('Git remote "origin" is not configured.')
    if current['branch'] != 'main':
        raise GitError('Push is restricted to the main branch. Current branch: ' + current['branch'])
    if current['behind'] not in (None, 0):
        raise GitError('Local main is behind GitHub. Push was cancelled; reconcile the remote changes first.')
    # Never force push. Credential Manager supplies authentication outside Bandaoke.
    _run_write(root, 'push', 'origin', 'main', timeout=180)
    _run_write(root, 'push', 'origin', '--tags', timeout=180)
    return status(root)


def rollback_to(root, commit_hash):
    commit_hash = str(commit_hash or '').strip()
    if not re.fullmatch(r'[0-9a-fA-F]{7,40}', commit_hash):
        raise GitError('Select a valid local commit to restore.')
    current = status(root)
    if not current['clean']:
        raise GitError('Working tree is not clean. Commit the current version before rollback.')
    code, resolved = _run(root, 'rev-parse', '--verify', commit_hash + '^{commit}', check=False)
    if code != 0 or not re.fullmatch(r'[0-9a-fA-F]{40}', resolved):
        raise GitError('The selected commit is not available locally.')
    # Preserve history: create a safety branch at the current HEAD before moving main.
    _, old = _run(root, 'rev-parse', 'HEAD')
    if old.lower() == resolved.lower():
        raise GitError('Bandaoke is already at that commit.')
    branch = 'pre-rollback-' + old[:12]
    code, _ = _run(root, 'show-ref', '--verify', '--quiet', 'refs/heads/' + branch, check=False)
    if code != 0:
        _run_write(root, 'branch', branch, old)
    _run_write(root, 'reset', '--hard', resolved)
    return {'safety_branch': branch, **status(root)}
