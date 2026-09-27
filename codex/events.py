"""Adapt Codex events to the existing guard inputs, without copying guard logic."""
import json
from pathlib import Path


TOOL_NAMES = {
    'exec_command': 'Bash', 'shell_command': 'Bash', 'shell': 'Bash',
    'spawn_agent': 'Agent', 'request_user_input': 'AskUserQuestion',
    'request_user_input_async': 'AskUserQuestion',
}


def object_input(value):
    if isinstance(value, str):
        try:
            return json.loads(value)
        except json.JSONDecodeError:
            return {'input': value}
    return value or {}


def patch_files(patch, cwd, after=False):
    lines = patch.splitlines()
    index = 0
    while index < len(lines):
        header = lines[index]
        kinds = {'*** Add File: ': 'add', '*** Update File: ': 'update', '*** Delete File: ': 'delete'}
        prefix = next((p for p in kinds if header.startswith(p)), None)
        if prefix is None:
            index += 1
            continue
        kind = kinds[prefix]
        path = Path(cwd, header[len(prefix):]).absolute()
        index += 1
        body = []
        destination = path
        while index < len(lines) and not any(lines[index].startswith(p) for p in [*kinds, '*** End Patch']):
            line = lines[index]
            if line.startswith('*** Move to: '):
                destination = Path(cwd, line[len('*** Move to: '):]).absolute()
            else:
                body.append(line)
            index += 1
        if kind == 'delete':
            content = ''
        elif after and destination.is_file():
            content = destination.read_text()
        elif kind == 'add':
            content = '\n'.join(line[1:] for line in body if line.startswith('+')) + '\n'
        else:
            content = apply_hunks(path.read_text(), body)
        yield {'file_path': str(destination), 'content': content, 'operation': kind}
        if destination != path:
            yield {'file_path': str(path), 'content': '', 'operation': 'delete'}


def apply_hunks(original, lines):
    current = original.splitlines()
    hunks, old, new = [], [], []
    for line in [*lines, '@@']:
        if line.startswith('@@'):
            if old or new:
                hunks.append((old, new))
                old, new = [], []
        elif line.startswith(' '):
            old.append(line[1:]); new.append(line[1:])
        elif line.startswith('-'):
            old.append(line[1:])
        elif line.startswith('+'):
            new.append(line[1:])
    cursor = 0
    for old, new in hunks:
        found = next((i for i in range(cursor, len(current) + 1) if current[i:i + len(old)] == old), None)
        if found is None:
            raise ValueError('Patch context does not match the current file')
        current[found:found + len(old)] = new
        cursor = found + len(new)
    return '\n'.join(current) + ('\n' if original.endswith('\n') or current else '')


def normalize_tool(event):
    name = event.get('tool_name', '').removeprefix('functions.').removeprefix('tools.')
    data = object_input(event.get('tool_input'))
    normalized = dict(event, tool_name=TOOL_NAMES.get(name, name), tool_input=dict(data))
    if normalized['tool_name'] == 'Bash':
        command = data.get('command', data.get('cmd', ''))
        if isinstance(command, list):
            import shlex
            command = shlex.join(command)
        normalized['tool_input']['command'] = command
    if name == 'apply_patch':
        patch = data.get('input') or data.get('patch') or data.get('command') or ''
        return [dict(normalized, tool_name='Write', tool_input=item) for item in
                patch_files(patch, event.get('cwd') or str(Path.cwd()), event.get('hook_event_name') == 'PostToolUse')]
    return [normalized]


def message(role, content):
    return {'type': role, 'message': {'content': content}}


def tool_message(name, data):
    return message('assistant', [{'type': 'tool_use', 'name': name, 'input': data}])


def translate_rows(rows):
    entries, usage, tasks = [], {}, {}
    for row in rows:
        kind = row.get('type')
        payload = row.get('payload') or {}
        if kind in ('user', 'assistant'):
            entries.append(row)
        elif kind == 'event_msg' and payload.get('type') == 'user_message':
            entries.append(message('user', payload.get('message', '')))
        elif kind == 'event_msg' and payload.get('type') == 'token_count':
            info = payload.get('info') or {}
            usage = {'context_window_size': info.get('model_context_window'),
                     'total_input_tokens': (info.get('last_token_usage') or {}).get('input_tokens')}
        elif kind == 'response_item':
            entries.extend(translate_item(payload, tasks))
    return entries, usage


def translate_item(item, tasks):
    kind = item.get('type')
    if kind == 'message' and item.get('role') in ('user', 'assistant'):
        content = item.get('content') or []
        if isinstance(content, list):
            content = [{'type': 'text', 'text': part.get('text', '')} for part in content if isinstance(part, dict)]
        return [message(item['role'], content)]
    if kind in ('function_call', 'custom_tool_call'):
        name = item.get('name', '').split('.')[-1]
        data = object_input(item.get('arguments', item.get('input')))
        if name == 'update_plan':
            return plan_entries(data.get('plan', []), tasks)
        return [tool_message(TOOL_NAMES.get(name, name), data)]
    if kind in ('function_call_output', 'custom_tool_call_output'):
        return [message('user', [{'type': 'tool_result', 'content': item.get('output', '')}])]
    return []


def plan_entries(plan, tasks):
    entries = []
    active = set()
    for item in plan:
        step = item.get('step', '')
        active.add(step)
        if step not in tasks:
            tasks[step] = str(len(tasks) + 1)
            entries.append(tool_message('TaskCreate', {'subject': step}))
        entries.append(tool_message('TaskUpdate', {'taskId': tasks[step], 'status': item.get('status', 'pending')}))
    for step in tasks.keys() - active:
        entries.append(tool_message('TaskUpdate', {'taskId': tasks[step], 'status': 'completed'}))
    return entries


def read_rows(path):
    if not path:
        return []
    result = []
    with open(path, encoding='utf-8') as stream:
        for line in stream:
            try:
                result.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    return result
