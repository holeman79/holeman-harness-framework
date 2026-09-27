#!/usr/bin/env python3
"""Read the existing MCP definition at launch; never duplicate its credentials."""
import json
import os
from pathlib import Path
import shutil
import sys


def main():
    name = sys.argv[1]
    definition = json.loads((Path.home()/'.claude.json').read_text())['mcpServers'][name]
    environment = dict(os.environ, **definition.get('env', {}))
    if definition.get('command'):
        command = [definition['command'], *definition.get('args', [])]
    else:
        command = ['npx', '--yes', 'mcp-remote@0.8.3', definition['url']]
        if definition.get('type') == 'sse':
            command.extend(['--transport', 'sse-only'])
        for index, (header, value) in enumerate(definition.get('headers', {}).items()):
            variable = f'CODEX_SHARED_MCP_HEADER_{index}'
            environment[variable] = value
            command.extend(['--header', header + ': ${' + variable + '}'])
    executable = shutil.which(command[0])
    if not executable:
        raise RuntimeError('MCP launcher executable is unavailable')
    os.execvpe(executable, command, environment)


if __name__ == '__main__':
    main()
