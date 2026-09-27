"""Create a private, disposable compatibility transcript on explicit request."""
import argparse
import json
import os
from pathlib import Path
import tempfile
from events import read_rows, translate_rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('transcript')
    args = parser.parse_args()
    rows, _ = translate_rows(read_rows(args.transcript))
    fd, name = tempfile.mkstemp(prefix='codex-compat-', suffix='.jsonl')
    with os.fdopen(fd, 'w') as stream:
        for row in rows:
            stream.write(json.dumps(row, ensure_ascii=False) + '\n')
    print(name)


if __name__ == '__main__':
    main()
