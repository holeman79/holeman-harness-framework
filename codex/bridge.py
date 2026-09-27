#!/usr/bin/env python3
"""Run the original Claude guards with adapted Codex lifecycle inputs."""
import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
import tempfile

from events import normalize_tool, plan_entries, read_rows, translate_rows
from pipeline_state import session_key

SOURCE = Path(__file__).resolve().parent.parent


def load_guard(path, state_root):
    spec = importlib.util.spec_from_file_location('shared_' + path.stem.replace('-', '_'), path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    if hasattr(module, 'STATE_DIR'):
        module.STATE_DIR = str(state_root/path.stem)
    if hasattr(module, 'CTX_DIR'):
        module.CTX_DIR = str(state_root/'ctx')
    if hasattr(module, 'ALLOWED_PREFIXES'):
        module.ALLOWED_PREFIXES += (str(Path.home()/'.codex') + '/', str(Path.home()/'.agents') + '/')
    return module


def invoke_guard(path, event, state_root):
    module = load_guard(path, state_root)
    output, errors = io.StringIO(), io.StringIO()
    old_stdin, old_argv = sys.stdin, sys.argv
    code = 0
    try:
        sys.stdin = io.StringIO(json.dumps(event, ensure_ascii=False))
        sys.argv = [str(path)]
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(errors):
            try:
                module.main()
            except SystemExit as exit_signal:
                code = exit_signal.code or 0
    finally:
        sys.stdin, sys.argv = old_stdin, old_argv
    return decode_output(output.getvalue(), errors.getvalue(), code, event['hook_event_name'])


def decode_output(stdout, stderr, code, event):
    if code == 2:
        reason = stderr.strip() or stdout.strip() or 'Shared guard blocked the operation.'
        if event == 'PreToolUse':
            return {'hookSpecificOutput': {'hookEventName': event, 'permissionDecision': 'deny',
                                           'permissionDecisionReason': reason}}
        return {'decision': 'block', 'reason': reason}
    if not stdout.strip():
        return {}
    try:
        return json.loads(stdout)
    except json.JSONDecodeError:
        return {'systemMessage': 'claude-compat: hook returned non-JSON output; inspect the original hook.'}


def hook_definitions(source, event):
    settings = json.loads((source/'settings.json').read_text())
    source_event = 'Notification' if event == 'PermissionRequest' else event
    for group in settings.get('hooks', {}).get(source_event, []):
        for hook in group.get('hooks', []):
            yield group.get('matcher', '*'), hook


def matches(matcher, event):
    if matcher in ('', '*', None):
        return True
    if event['hook_event_name'] == 'PermissionRequest':
        return bool(re.search(matcher, 'permission_prompt'))
    if event['hook_event_name'] in ('PreToolUse', 'PostToolUse'):
        return bool(re.search(matcher, event.get('tool_name', '')))
    return True


def command_guard(command, source):
    match = re.search(r'(?:~|/[^\s]+)/\.claude/hooks/([\w-]+\.py)', command)
    # Most originals use the literal ~/.claude prefix.
    match = match or re.search(r'~/\.claude/hooks/([\w-]+\.py)', command)
    if match:
        return source/'hooks'/match.group(1)
    return None


def blocked(result):
    return result.get('decision') == 'block' or result.get('hookSpecificOutput', {}).get('permissionDecision') == 'deny'


def merge_results(results, event):
    result = {}
    contexts, reasons, warnings = [], [], []
    for item in results:
        specific = item.get('hookSpecificOutput') or {}
        if specific.get('additionalContext'):
            contexts.append(specific['additionalContext'])
        if blocked(item):
            reasons.append(specific.get('permissionDecisionReason') or item.get('reason', 'Guard blocked.'))
        if item.get('systemMessage'):
            warnings.append(item['systemMessage'])
    if reasons:
        reason = '\n\n'.join(dict.fromkeys(reasons))
        if event == 'PreToolUse':
            result['hookSpecificOutput'] = {'hookEventName': event, 'permissionDecision': 'deny', 'permissionDecisionReason': reason}
        else:
            result.update(decision='block', reason=reason)
    if contexts:
        result.setdefault('hookSpecificOutput', {'hookEventName': event})['additionalContext'] = '\n\n'.join(dict.fromkeys(contexts))
    if warnings:
        result['systemMessage'] = '\n'.join(dict.fromkeys(warnings))
    return result


@contextlib.contextmanager
def compatible_transcript(event, state_root):
    original = event.get('transcript_path')
    rows, usage = [], {}
    if original:
        try:
            rows, usage = translate_rows(read_rows(original))
        except OSError:
            pass
    key = session_key(event.get('session_id'))
    pipeline = state_root/'pipelines'/(key + '.jsonl')
    if pipeline.exists():
        steps = {}
        for item in read_rows(pipeline):
            steps[item['step']] = item['status']
        rows.extend(plan_entries([{'step': name, 'status': status} for name, status in steps.items()], {}))
    if usage.get('context_window_size') and usage.get('total_input_tokens'):
        ctx = state_root/'ctx'
        ctx.mkdir(parents=True, exist_ok=True, mode=0o700)
        (ctx/(key + '.json')).write_text(json.dumps(usage))
    if not rows:
        yield event
        return
    with tempfile.NamedTemporaryFile(mode='w+', suffix='.jsonl', dir=state_root) as stream:
        for row in rows:
            stream.write(json.dumps(row, ensure_ascii=False) + '\n')
        stream.flush()
        yield dict(event, transcript_path=stream.name)


def run_shell(command, event):
    result = subprocess.run(command, shell=True, input=json.dumps(event), capture_output=True, text=True,
                            cwd=event.get('cwd') or None, timeout=10)
    return decode_output(result.stdout, result.stderr, result.returncode, event['hook_event_name'])


def dispatch(event, source=SOURCE, state_root=None, effects=True):
    state_root = state_root or Path.home()/'.codex/claude-compat/state'
    state_root.mkdir(parents=True, exist_ok=True, mode=0o700)
    event = dict(event, session_id=session_key(event.get('session_id')), runtime='codex')
    event_name = event['hook_event_name']
    if event_name == 'SessionStart':
        from sync import Installer
        Installer(home=Path.home(), source=source).apply(metadata_only=True)
        return {'hookSpecificOutput': {'hookEventName': event_name, 'additionalContext':
                f'공통 설정의 Codex 대응 규칙을 먼저 읽으세요: {source}/codex/INTEGRATION.md'}}
    results, pending_effects, executed = [], [], set()
    with compatible_transcript(event, state_root) as adapted:
        normalized = normalize_tool(adapted) if event_name in ('PreToolUse', 'PostToolUse') else [adapted]
        for payload in normalized:
            for matcher, definition in hook_definitions(source, event_name):
                if not matches(matcher, payload):
                    continue
                command = definition.get('command', '')
                identity = (command, json.dumps(payload.get('tool_input'), sort_keys=True))
                if identity in executed:
                    continue
                executed.add(identity)
                if definition.get('type') != 'command':
                    results.append({'systemMessage': 'claude-compat: unsupported source hook type: ' + str(definition.get('type'))})
                    continue
                guard = command_guard(command, source)
                if guard and not guard.exists():
                    # 층 훅(holeman-harness-private 의 s2w·personal)은 그 층이 연결된 머신에만 있다 — 없으면 통과.
                    # settings.json 쪽 배선(`[ -f "$f" ] || exit 0`)과 같은 규칙이다.
                    continue
                if guard:
                    results.append(invoke_guard(guard, payload, state_root))
                elif 'guard-destructive-install.sh' in command:
                    results.append(run_shell(shlex.join(['bash', str(source/'guard-destructive-install.sh')]), payload))
                elif effects:
                    pending_effects.append((command, payload))
        if not any(blocked(result) for result in results):
            for command, payload in pending_effects:
                results.append(run_shell(command, payload))
    return merge_results(results, event_name)


def main():
    try:
        event = json.load(sys.stdin)
        result = dispatch(event)
    except Exception as error:
        # Surface adapter failures, rather than silently pretending the guards ran.
        result = {'systemMessage': 'claude-compat adapter error: ' + type(error).__name__ + ': ' + str(error)[:200]}
    print(json.dumps(result, ensure_ascii=False))


if __name__ == '__main__':
    main()
