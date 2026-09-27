"""Persist pipeline steps when the client exposes no plan/task tool."""
import argparse
import json
import os
from pathlib import Path
import re


def session_key(value):
    return re.sub(r'[^\w.-]', '_', value or 'unknown')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--session', default=os.environ.get('CODEX_THREAD_ID') or os.environ.get('CODEX_SESSION_ID'))
    parser.add_argument('--step', required=True)
    parser.add_argument('--status', choices=['pending', 'in_progress', 'completed'], required=True)
    args = parser.parse_args()
    if not args.session:
        parser.error('A real Codex session ID is required')
    root = Path.home()/'.codex/claude-compat/state/pipelines'
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    path = root/(session_key(args.session) + '.jsonl')
    fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
    with os.fdopen(fd, 'a') as stream:
        stream.write(json.dumps({'step': args.step, 'status': args.status}, ensure_ascii=False) + '\n')
    print('Pipeline step recorded.')


if __name__ == '__main__':
    main()
