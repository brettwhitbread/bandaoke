"""Elevated one-shot Git helper for repositories installed under Program Files."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys


def git_executable():
    path = shutil.which('git')
    if not path and os.name == 'nt':
        candidates = [
            Path(os.environ.get('ProgramFiles', r'C:\Program Files')) / 'Git/cmd/git.exe',
            Path(os.environ.get('LOCALAPPDATA', '')) / 'Programs/Git/cmd/git.exe',
        ]
        path = next((str(p) for p in candidates if p.is_file()), None)
    if not path:
        raise RuntimeError('Git for Windows was not found.')
    return path


def write_result(path, payload):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + '.tmp')
    tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding='utf-8')
    os.replace(tmp, path)


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument('--root', required=True)
    parser.add_argument('--result', required=True)
    parser.add_argument('git_args', nargs=argparse.REMAINDER)
    ns = parser.parse_args(argv)
    args = list(ns.git_args)
    if args and args[0] == '--':
        args = args[1:]
    root = Path(ns.root).resolve()
    result_path = Path(ns.result)
    try:
        if not (root / '.git').exists():
            raise RuntimeError('This Bandaoke folder is not a Git repository: ' + str(root))
        if not args:
            raise RuntimeError('No Git command was supplied.')
        env = os.environ.copy()
        # Credential Manager may still present its normal browser approval flow if needed.
        env.setdefault('GIT_TERMINAL_PROMPT', '0')
        flags = subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0
        completed = subprocess.run(
            [git_executable(), *args], cwd=root, env=env,
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, text=True, encoding='utf-8', errors='replace',
            creationflags=flags,
        )
        output = (completed.stdout or '').strip()
        write_result(result_path, {'returncode': completed.returncode, 'output': output})
        return 0 if completed.returncode == 0 else completed.returncode
    except Exception as exc:
        try:
            write_result(result_path, {'returncode': 1, 'output': str(exc)})
        except Exception:
            pass
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
