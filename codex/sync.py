#!/usr/bin/env python3
"""Link shared content and generate only Codex registration metadata."""
import argparse
from datetime import datetime
import fcntl
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import sys
import tomllib

import yaml

SOURCE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SOURCE))
from hooks.skill_calls import codex_command_name
EVENTS = ('SessionStart', 'UserPromptSubmit', 'PreToolUse', 'PostToolUse', 'PermissionRequest', 'Stop')


def metadata(path):
    text = path.read_text()
    match = re.match(r'^---\n(.*?)\n---', text, re.S)
    return yaml.safe_load(match.group(1)) if match else {}


def encoded(value):
    return json.dumps(value, ensure_ascii=False)


def merge_config(text, updates):
    """Patch explicit table keys, preserving unrelated configuration and comments."""
    lines = text.splitlines(keepends=True)
    for (table, key), value in updates.items():
        header = re.compile(r'^\s*\[' + re.escape(table) + r'\]\s*(?:#.*)?$')
        start = 0 if not table else next((i + 1 for i, line in enumerate(lines) if header.match(line.strip())), None)
        if start is None:
            if lines and not lines[-1].endswith('\n'):
                lines[-1] += '\n'
            lines.extend(['\n', '[' + table + ']\n'])
            start = len(lines)
        end = next((i for i in range(start, len(lines)) if lines[i].lstrip().startswith('[')), len(lines))
        found = next((i for i in range(start, end) if re.match(r'\s*' + re.escape(key) + r'\s*=', lines[i])), None)
        replacement = key + ' = ' + encoded(value) + '\n'
        if found is None:
            lines.insert(start, replacement)
        else:
            old = lines[found].split('=', 1)[1].strip()
            stop = found + 1
            if old.startswith(('"""', "'''")) and old.count(old[:3]) < 2:
                stop = next(i + 1 for i in range(found + 1, end) if old[:3] in lines[i])
            lines[found:stop] = [replacement]
    result = ''.join(lines)
    tomllib.loads(result)
    return result


class Installer:
    def __init__(self, home=None, source=SOURCE, dry_run=False):
        self.home = home or Path.home()
        self.source = source.resolve()
        self.root = self.home/'.codex/claude-compat'
        self.dry_run = dry_run
        self.changes = []
        self.backup = self.home/'.codex/compat-backups'/datetime.now().strftime('%Y%m%d-%H%M%S-%f')
        self.undo = []

    def preserve(self, path):
        if self.dry_run:
            return
        existed = path.exists() or path.is_symlink()
        destination = self.backup/path.relative_to(self.home)
        if existed:
            destination.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            if path.is_dir() and not path.is_symlink():
                shutil.copytree(path, destination, symlinks=True)
                shutil.rmtree(path)
            else:
                shutil.copy2(path, destination, follow_symlinks=False)
                path.unlink()
        self.undo.append({'path': str(path.relative_to(self.home)), 'existed': existed})

    def replace(self, path, *, text=None, target=None):
        if target is not None and path.is_symlink() and path.resolve() == target.resolve():
            return
        if target is None and path.is_file() and not path.is_symlink() and path.read_text() == text:
            return
        self.changes.append(str(path))
        self.preserve(path)
        if self.dry_run:
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        if target is not None:
            path.symlink_to(target, target_is_directory=target.is_dir())
        else:
            temporary = path.with_name(path.name + '.compat-tmp')
            temporary.write_text(text)
            os.chmod(temporary, 0o600)
            temporary.replace(path)

    def remove(self, path):
        if path.exists() or path.is_symlink():
            self.changes.append(str(path))
            self.preserve(path)

    def install_skills(self):
        names = []
        for path in sorted((self.source/'skills').iterdir()):
            if not (path/'SKILL.md').is_file():
                continue
            names.append(path.name)
            self.replace(self.home/'.agents/skills'/path.name, target=path)
            duplicate = self.home/'.codex/skills'/path.name
            if duplicate.is_symlink() and duplicate.resolve() == path.resolve():
                self.remove(duplicate)
        return names

    def install_commands(self, skill_names):
        names = []
        for path in sorted((self.source/'commands').glob('*.md')):
            # Keep built-in /plan distinct from the imported command.
            name = codex_command_name(path.stem, skill_names)
            info = metadata(path)
            description = str(info.get('description') or ('원본 ' + path.stem + ' 명령 실행'))
            wrapper = ('---\nname: ' + encoded(name) + '\ndescription: ' + encoded(description) + '\n---\n\n'
                       f'원본 명령 `{path}`를 먼저 읽고 그 절차를 실행한다. 본문은 이곳에 복제하지 않는다.\n'
                       '현재 요청에서 명령 이름을 제외한 내용을 `$ARGUMENTS`로 전달한다. 원문에 인자가 필요하고 없으면 필요한 값만 확인한다.\n'
                       f'도구·위임 방식은 `{self.source}/codex/INTEGRATION.md`를 따른다.\n')
            self.replace(self.home/'.agents/skills'/name/'SKILL.md', text=wrapper)
            names.append(name)
        legacy = self.home/'.agents/skills/source-command-push/SKILL.md'
        if legacy.exists() and 'Migrated source command `push`' in legacy.read_text():
            self.remove(legacy.parent)
        return names

    def install_agents(self):
        names = []
        for path in sorted((self.source/'agents').glob('*.md')):
            info = metadata(path)
            name = info.get('name', path.stem)
            instructions = (f'먼저 {path}를 읽고 YAML 메타데이터 아래의 원본 역할 지침을 수행한다. '
                            f'{self.source}/codex/INTEGRATION.md의 플랫폼 대응 규칙을 따른다. '
                            '원본의 Claude 모델명은 사용하지 않고 부모 모델 설정을 상속한다.')
            content = 'name = ' + encoded(name) + '\ndescription = ' + encoded(str(info.get('description', name)))
            content += '\ndeveloper_instructions = ' + encoded(instructions) + '\n'
            self.replace(self.home/'.codex/agents'/(name + '.toml'), text=content)
            names.append(name)
        return names

    def install_instructions(self):
        agents = self.home/'.codex/AGENTS.md'
        local = self.root/'local-instructions.md'
        if agents.is_file() and not agents.is_symlink() and not local.exists():
            previous = agents.read_text()
            # Preserve the only Codex-only section found in the reviewed original.
            blog = re.search(r'(?ms)^## 개인 블로그.*?(?=^## |\Z)', previous)
            if blog:
                self.replace(local, text='# Codex 고유 지침\n\n' + blog.group(0))
        self.replace(agents, target=self.source/'CLAUDE.md')
        self.replace(self.root/'INTEGRATION.md', target=self.source/'codex/INTEGRATION.md')
        # ~/.claude already points to this repository; add only the adapter entry.
        self.replace(self.home/'.claude/codex', target=self.source/'codex')

    def install_hooks(self):
        command = shlex.join([sys.executable, str(self.source/'codex/bridge.py')])
        hooks = {event: [{'hooks': [{'type': 'command', 'command': command, 'timeout': 20}]}] for event in EVENTS}
        path = self.home/'.codex/hooks.json'
        if path.exists():
            previous = json.loads(path.read_text()).get('hooks', {})
            originals = json.loads((self.source/'settings.json').read_text()).get('hooks', {})
            known = {h.get('command') for groups in originals.values() for g in groups for h in g.get('hooks', [])}
            for event, groups in previous.items():
                for group in groups:
                    keep = [h for h in group.get('hooks', []) if h.get('command') not in known
                            and 'codex/bridge.py' not in h.get('command', '')
                            and '[COMMAND CHECK]' not in h.get('command', '')
                            and not ('afplay' in h.get('command', '') and 'Claude —' in h.get('command', ''))]
                    if keep:
                        hooks.setdefault(event, []).append(dict(group, hooks=keep))
        self.replace(path, text=json.dumps({'hooks': hooks}, ensure_ascii=False, indent=2) + '\n')

    def install_config(self):
        path = self.home/'.codex/config.toml'
        text = path.read_text() if path.exists() else ''
        parsed = tomllib.loads(text)
        directive = f'Codex 공통 설정을 사용할 때 {self.source}/codex/INTEGRATION.md를 먼저 읽는다. '
        base_directive = directive + f'{self.root}/local-instructions.md가 있으면 함께 읽는다.'
        # 층 규칙(holeman-harness-private 의 s2w·personal)은 CLAUDE.md 가 아니라 ~/.claude/rules/*.md 로 들어온다
        # (link.sh). AGENTS.md 는 코어 CLAUDE.md 만 가리키므로 여기서 함께 읽게 한다.
        directive = base_directive + f' {self.home}/.claude/rules/ 의 *.md 가 있으면 전부 함께 읽는다.'
        # 이 설치기가 넣은 지시 줄은 저장소 경로가 달라도(이동·개명) 모두 걷어 내고 현재 것 하나만 둔다 — 사용자 줄은 남긴다.
        managed = re.compile(r'^Codex 공통 설정을 사용할 때 \S+/codex/INTEGRATION\.md를 먼저 읽는다\. .*$')
        lines = [line for line in parsed.get('developer_instructions', '').splitlines() if not managed.match(line)]
        previous = '\n'.join([*lines, directive]).strip()
        fallback = list(dict.fromkeys([*parsed.get('project_doc_fallback_filenames', []), 'CLAUDE.md']))
        updates = {('', 'developer_instructions'): previous,
                   ('', 'project_doc_fallback_filenames'): fallback,
                   ('', 'project_doc_max_bytes'): max(parsed.get('project_doc_max_bytes', 32768), 65536),
                   ('desktop', 'external-agent-import-sync-enabled'): False}
        claude_config = self.home/'.claude.json'
        if claude_config.exists() and 'atlassian' in json.loads(claude_config.read_text()).get('mcpServers', {}):
            current = parsed.get('mcp_servers', {}).get('atlassian')
            stale = current and str(current.get('args', [''])[0]).endswith('/codex/mcp_proxy.py') \
                and current['args'][0] != str(self.source/'codex/mcp_proxy.py')
            if current is None or stale:  # 이 설치기가 건 프록시만 경로를 따라간다 — 사용자가 직접 둔 설정은 건드리지 않는다
                updates.update({('mcp_servers.atlassian', 'command'): sys.executable,
                                ('mcp_servers.atlassian', 'args'): [str(self.source/'codex/mcp_proxy.py'), 'atlassian'],
                                ('mcp_servers.atlassian', 'startup_timeout_sec'): 60})
        self.replace(path, text=merge_config(text, updates))

    def apply(self, metadata_only=False):
        if self.dry_run:
            return self._apply(metadata_only)
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        with (self.root/'sync.lock').open('w') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            try:
                return self._apply(metadata_only)
            except Exception:
                self.save_restore_manifest()
                if self.undo:
                    restore(self.home, self.backup)
                raise

    def save_restore_manifest(self):
        if self.undo and not self.dry_run:
            self.backup.mkdir(parents=True, exist_ok=True, mode=0o700)
            os.chmod(self.backup, 0o700)
            (self.backup/'restore.json').write_text(json.dumps(self.undo, indent=2))

    def clean_removed_registrations(self, previous, current):
        if previous.get('source') != str(self.source):
            return
        for kind in ('skills', 'commands', 'agents'):
            for name in set(previous.get(kind, [])) - set(current[kind]):
                if kind == 'skills':
                    path = self.home/'.agents/skills'/name
                    if path.is_symlink() and path.resolve() == self.source/'skills'/name:
                        self.remove(path)
                else:
                    path = (self.home/'.agents/skills'/name/'SKILL.md' if kind == 'commands'
                            else self.home/'.codex/agents'/(name + '.toml'))
                    if path.is_file() and str(self.source/('commands' if kind == 'commands' else 'agents')) in path.read_text():
                        self.remove(path)

    def _apply(self, metadata_only=False):
        manifest = self.root/'inventory.json'
        previous = json.loads(manifest.read_text()) if manifest.exists() else {}
        if not self.dry_run:
            self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.install_instructions()
        skills = self.install_skills()
        commands = self.install_commands(skills)
        agents = self.install_agents()
        if not metadata_only:
            self.install_hooks()
            self.install_config()
        inventory = {'source': str(self.source), 'skills': skills, 'commands': commands, 'agents': agents,
                     'hooks': 'settings.json 원본을 실행 시 읽음', 'shared_bodies': True}
        self.clean_removed_registrations(previous, inventory)
        self.replace(self.root/'inventory.json', text=json.dumps(inventory, ensure_ascii=False, indent=2) + '\n')
        self.save_restore_manifest()
        return self.changes


def restore(home, backup):
    entries = json.loads((backup/'restore.json').read_text())
    for entry in reversed(entries):
        path = home/entry['path']
        if path.is_dir() and not path.is_symlink():
            shutil.rmtree(path)
        elif path.exists() or path.is_symlink():
            path.unlink()
        if entry['existed']:
            previous = backup/entry['path']
            path.parent.mkdir(parents=True, exist_ok=True)
            if previous.is_dir() and not previous.is_symlink():
                shutil.copytree(previous, path, symlinks=True)
            else:
                shutil.copy2(previous, path, follow_symlinks=False)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply', action='store_true', help='Install; default is a read-only change preview')
    parser.add_argument('--restore', type=Path)
    args = parser.parse_args()
    if args.restore:
        restore(Path.home(), args.restore)
        print('Restored the saved configuration.')
        return
    installer = Installer(dry_run=not args.apply)
    changes = installer.apply()
    print(json.dumps({'applied': args.apply, 'changed': changes,
                      'backup': str(installer.backup) if installer.undo else None}, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
