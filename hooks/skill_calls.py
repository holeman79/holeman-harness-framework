"""공통 명령의 플랫폼별 등록 이름과 실제 호출 문법."""
from pathlib import Path
import re

SOURCE = Path(__file__).resolve().parents[1]


def codex_command_name(name, skill_names):
    return 'command-' + name if name in {*skill_names, 'plan', 'review'} else name


def source_skill_names():
    return {path.parent.name for path in (SOURCE / 'skills').glob('*/SKILL.md')}


def command_call(name, runtime='claude'):
    if runtime == 'codex':
        return '$' + codex_command_name(name, source_skill_names())
    return '/' + name


def unquoted_text(text):
    """인용·코드 예시는 현재 사용자의 실행 지시로 읽지 않는다."""
    lines, fence = [], None
    for line in (text or '').splitlines():
        stripped = line.lstrip()
        if stripped.startswith('>'):
            continue
        marker = re.match(r'(`{3,}|~{3,})', stripped)
        if marker:
            token = marker.group(1)
            if fence is None:
                fence = token
            elif token[0] == fence[0] and len(token) >= len(fence):
                fence = None
            continue
        if fence is None:
            lines.append(re.sub(r'(`+).*?\1', '', line))
    return '\n'.join(lines).strip()


def explicit_invocation(text):
    """메시지 첫 줄의 등록된 호출만 반환한다. 변수·경로·질문은 제외한다."""
    first = unquoted_text(text).splitlines()
    if not first:
        return None
    first = first[0].strip()
    if re.search(r'[?？]|(?:뭐야|뭔가요|인가요|인가|까요|할까|어때|건가|거야)[.!~]*$', first):
        return None
    match = re.match(r'^([/$])([a-z][\w:-]*)(?=\s|$)', first)
    if not match:
        return None
    prefix, name = match.groups()
    skills = source_skill_names()
    commands = {path.stem for path in (SOURCE / 'commands').glob('*.md')}
    if prefix == '$':
        registered = skills | {codex_command_name(command, skills) for command in commands}
        for root in (Path.home() / '.agents/skills', Path.home() / '.codex/skills'):
            registered.update(path.parent.name for path in root.glob('*/SKILL.md'))
    else:
        registered = skills | commands
    return prefix + name if name in registered else None
