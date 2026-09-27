import json
from pathlib import Path
import sys
import tempfile
import unittest

CODEX = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CODEX))
from events import normalize_tool, translate_rows
from bridge import dispatch
from sync import Installer, merge_config, restore


class CompatibilityTests(unittest.TestCase):
    def test_shell_command_keeps_literal_text(self):
        event = {'tool_name': 'exec_command', 'tool_input': {'cmd': "echo '$ARGUMENTS'"}}
        item = normalize_tool(event)[0]
        self.assertEqual('Bash', item['tool_name'])
        self.assertEqual("echo '$ARGUMENTS'", item['tool_input']['command'])

    def test_patch_checks_every_file_and_resulting_content(self):
        with tempfile.TemporaryDirectory() as temp:
            Path(temp, 'old.txt').write_text('first\nold\nlast\n')
            patch = '*** Begin Patch\n*** Update File: old.txt\n@@\n first\n-old\n+new\n last\n*** Add File: second.txt\n+second\n*** End Patch'
            events = normalize_tool({'cwd': temp, 'tool_name': 'apply_patch', 'tool_input': {'input': patch}})
            self.assertEqual(2, len(events))
            self.assertEqual('first\nnew\nlast\n', events[0]['tool_input']['content'])
            self.assertEqual('second\n', events[1]['tool_input']['content'])
            self.assertEqual(str(Path(temp, 'old.txt')), events[0]['tool_input']['file_path'])

    def test_plan_update_marks_only_unfinished_tasks(self):
        rows = [{'type': 'response_item', 'payload': {'type': 'function_call', 'name': 'update_plan',
                 'arguments': json.dumps({'plan': [{'step': 'review', 'status': 'in_progress'}]})}}]
        entries, _ = translate_rows(rows)
        with tempfile.TemporaryDirectory() as temp:
            transcript = Path(temp, 'transcript.jsonl')
            transcript.write_text('\n'.join(json.dumps(row) for row in entries))
            result = dispatch({'hook_event_name': 'Stop', 'session_id': 'test', 'transcript_path': str(transcript),
                               'last_assistant_message': '완료'}, state_root=Path(temp, 'state'), effects=False)
            self.assertEqual('block', result.get('decision'))
            self.assertIn('review', result['reason'])

    # infra-hosts-guard 는 회사 층(holeman-harness-private/s2w)에 있다 — link.sh 가 층을 연결한 머신에서만 검사한다.
    @unittest.skipUnless((CODEX.parent/'hooks/infra-hosts-guard.py').exists(), '회사 층 infra-hosts-guard 미연결')
    def test_secret_guard_blocks_without_reading_real_credentials(self):
        with tempfile.TemporaryDirectory() as temp:
            result = dispatch({'hook_event_name': 'PreToolUse', 'tool_name': 'exec_command',
                               'tool_input': {'cmd': 'cat /fake/infra-hosts.yml'}, 'session_id': 'test'},
                              state_root=Path(temp), effects=False)
            self.assertEqual('deny', result['hookSpecificOutput']['permissionDecision'])

    def test_harmless_shell_passes(self):
        with tempfile.TemporaryDirectory() as temp:
            result = dispatch({'hook_event_name': 'PreToolUse', 'tool_name': 'exec_command',
                               'tool_input': {'cmd': 'pwd'}, 'session_id': 'test'},
                              state_root=Path(temp), effects=False)
            self.assertNotEqual('deny', result.get('hookSpecificOutput', {}).get('permissionDecision'))

    def test_question_guard_uses_codex_user_message(self):
        with tempfile.TemporaryDirectory() as temp:
            transcript = Path(temp, 'rollout.jsonl')
            transcript.write_text(json.dumps({'type': 'event_msg', 'payload': {'type': 'user_message', 'message': '왜 이렇게 했어?'}}))
            result = dispatch({'hook_event_name': 'PreToolUse', 'tool_name': 'apply_patch', 'session_id': 'test',
                               'cwd': '/workspace/repo', 'transcript_path': str(transcript),
                               'tool_input': {'input': '*** Begin Patch\n*** Add File: app.py\n+x=1\n*** End Patch'}},
                              state_root=Path(temp, 'state'), effects=False)
            self.assertEqual('deny', result['hookSpecificOutput']['permissionDecision'])

    def test_format_guard_blocks_incomplete_banner(self):
        with tempfile.TemporaryDirectory() as temp:
            result = dispatch({'hook_event_name': 'Stop', 'session_id': 'test',
                               'last_assistant_message': '━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n🔴 **검증**\n━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n내용'},
                              state_root=Path(temp), effects=False)
            self.assertEqual('block', result.get('decision'))

    def test_config_merge_preserves_models_and_unrelated_tables(self):
        original = 'model = "original"\n[desktop]\nexternal-agent-import-sync-enabled = true\n[plugins.example]\nenabled = true\n'
        merged = merge_config(original, {('', 'project_doc_fallback_filenames'): ['CLAUDE.md'],
                                         ('desktop', 'external-agent-import-sync-enabled'): False})
        import tomllib
        parsed = tomllib.loads(merged)
        self.assertEqual('original', parsed['model'])
        self.assertTrue(parsed['plugins']['example']['enabled'])
        self.assertFalse(parsed['desktop']['external-agent-import-sync-enabled'])
        self.assertEqual(merged, merge_config(merged, {('', 'project_doc_fallback_filenames'): ['CLAUDE.md'],
                                                      ('desktop', 'external-agent-import-sync-enabled'): False}))

    def test_installer_shares_bodies_and_second_run_is_noop(self):
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp, 'home'); home.mkdir()
            installer = Installer(home=home, source=CODEX.parent)
            installer.apply()
            source_skill = CODEX.parent/'skills/code-impl/SKILL.md'
            self.assertTrue((home/'.agents/skills/code-impl/SKILL.md').samefile(source_skill))
            self.assertTrue((home/'.codex/AGENTS.md').samefile(CODEX.parent/'CLAUDE.md'))
            command = (home/'.agents/skills/tdd-pipeline/SKILL.md').read_text()
            self.assertIn(str(CODEX.parent/'commands/tdd-pipeline.md'), command)
            self.assertNotIn('## 0단계: 브랜치', command)
            import tomllib
            agent = tomllib.loads((home/'.codex/agents/code-implementer.toml').read_text())
            self.assertIn(str(CODEX.parent/'agents/code-implementer.md'), agent['developer_instructions'])
            self.assertNotIn('## Architecture Rules', agent['developer_instructions'])
            self.assertEqual([], Installer(home=home, source=CODEX.parent).apply())

    def test_dry_run_changes_nothing(self):
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp)
            changes = Installer(home=home, source=CODEX.parent, dry_run=True).apply()
            self.assertGreater(len(changes), 10)
            self.assertEqual([], list(home.iterdir()))

    def test_restore_recovers_original_instructions_and_config(self):
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp)
            (home/'.codex').mkdir()
            original = 'model = "unchanged"\n'
            (home/'.codex/config.toml').write_text(original)
            (home/'.codex/AGENTS.md').write_text('original instruction')
            installer = Installer(home=home, source=CODEX.parent)
            installer.apply()
            restore(home, installer.backup)
            self.assertEqual(original, (home/'.codex/config.toml').read_text())
            self.assertEqual('original instruction', (home/'.codex/AGENTS.md').read_text())
            self.assertFalse((home/'.agents/skills/code-impl').exists())

    def test_failed_install_rolls_back_earlier_changes(self):
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp)
            (home/'.codex').mkdir()
            (home/'.codex/config.toml').write_text('invalid = [')
            (home/'.codex/AGENTS.md').write_text('preserve me')
            with self.assertRaises(Exception):
                Installer(home=home, source=CODEX.parent).apply()
            self.assertEqual('preserve me', (home/'.codex/AGENTS.md').read_text())

    def test_source_hook_script_updates_are_used_immediately(self):
        with tempfile.TemporaryDirectory() as temp:
            source = Path(temp)
            (source/'hooks').mkdir()
            guard = source/'hooks/test-guard.py'
            settings = {'hooks': {'PreToolUse': [{'matcher': 'Bash', 'hooks': [{'type': 'command',
                         'command': 'python3 ~/.claude/hooks/test-guard.py'}]}]}}
            (source/'settings.json').write_text(json.dumps(settings))
            guard.write_text('def main():\n    pass\n')
            event = {'hook_event_name': 'PreToolUse', 'tool_name': 'Bash', 'tool_input': {'command': 'pwd'}}
            self.assertEqual({}, dispatch(event, source=source, state_root=source/'state', effects=False))
            guard.write_text('import json\ndef main():\n    print(json.dumps({"decision":"block", "reason":"changed source"}))\n')
            result = dispatch(event, source=source, state_root=source/'state', effects=False)
            self.assertEqual('deny', result['hookSpecificOutput']['permissionDecision'])

    def test_safe_patch_is_allowed_after_explicit_instruction(self):
        with tempfile.TemporaryDirectory() as temp:
            transcript = Path(temp, 'rollout.jsonl')
            transcript.write_text(json.dumps({'type': 'event_msg', 'payload': {'type': 'user_message', 'message': '그럼 진행해.'}}))
            result = dispatch({'hook_event_name': 'PreToolUse', 'tool_name': 'apply_patch', 'session_id': 'test',
                               'cwd': '/workspace/repo', 'transcript_path': str(transcript),
                               'tool_input': {'input': '*** Begin Patch\n*** Add File: app.py\n+x=1\n*** End Patch'}},
                              state_root=Path(temp, 'state'), effects=False)
            self.assertNotEqual('deny', result.get('hookSpecificOutput', {}).get('permissionDecision'))

    def test_context_uses_codex_window_instead_of_claude_default(self):
        with tempfile.TemporaryDirectory() as temp:
            transcript = Path(temp, 'rollout.jsonl')
            transcript.write_text(json.dumps({'type': 'event_msg', 'payload': {'type': 'token_count',
                 'info': {'model_context_window': 100000, 'last_token_usage': {'input_tokens': 35000}}}}))
            result = dispatch({'hook_event_name': 'PreToolUse', 'tool_name': 'exec_command', 'session_id': 'test',
                               'tool_input': {'cmd': 'pwd'}, 'transcript_path': str(transcript)},
                              state_root=Path(temp, 'state'), effects=False)
            self.assertIn('35%', result['hookSpecificOutput']['additionalContext'])
            self.assertNotIn('상한', result['hookSpecificOutput']['additionalContext'])

    def test_codex_dispatch_never_applies_claude_handoff_limits(self):
        rows = [
            {'type': 'event_msg', 'payload': {'type': 'user_message', 'message': '수정해줘'}},
            {'type': 'response_item', 'payload': {'type': 'function_call', 'name': 'exec_command',
                                                'arguments': json.dumps({'cmd': 'pwd'})}},
            {'type': 'event_msg', 'payload': {'type': 'token_count', 'info': {
                'model_context_window': 258400, 'last_token_usage': {'input_tokens': 220000}}}},
        ]
        with tempfile.TemporaryDirectory() as temp:
            transcript = Path(temp, 'rollout.jsonl')
            transcript.write_text('\n'.join(json.dumps(row) for row in rows))
            common = {'session_id': 'test', 'transcript_path': str(transcript), 'runtime': 'claude'}
            # 브리지 진입점은 입력값보다 자신이 실행 중인 Codex 하네스를 우선한다.
            result = dispatch(dict(common, hook_event_name='UserPromptSubmit', prompt='새 작업을 진행해줘'),
                              state_root=Path(temp, 'state'), effects=False)
            context = result['hookSpecificOutput']['additionalContext']
            self.assertIn('220,000/258,400', context)
            self.assertNotIn('context-budget', context)
            result = dispatch(dict(common, hook_event_name='Stop', last_assistant_message='완료'),
                              state_root=Path(temp, 'state'), effects=False)
            self.assertNotEqual('block', result.get('decision'))

    def test_completed_pipeline_is_allowed_to_stop(self):
        rows = [{'type': 'response_item', 'payload': {'type': 'function_call', 'name': 'update_plan',
                 'arguments': json.dumps({'plan': [{'step': 'review', 'status': 'completed'}]})}}]
        with tempfile.TemporaryDirectory() as temp:
            transcript = Path(temp, 'rollout.jsonl')
            transcript.write_text('\n'.join(json.dumps(row) for row in rows))
            result = dispatch({'hook_event_name': 'Stop', 'session_id': 'test', 'transcript_path': str(transcript),
                               'last_assistant_message': '완료'}, state_root=Path(temp, 'state'), effects=False)
            self.assertNotEqual('block', result.get('decision'))

    def test_deleted_source_registration_is_removed_but_unrelated_skill_is_kept(self):
        with tempfile.TemporaryDirectory() as temp:
            home, source = Path(temp, 'home'), Path(temp, 'source')
            for folder in ['skills', 'commands', 'agents']:
                (source/folder).mkdir(parents=True)
            (source/'CLAUDE.md').write_text('shared instructions')
            (source/'settings.json').write_text('{"hooks": {}}')
            (source/'commands/example.md').write_text('---\ndescription: "example command"\n---\nExecute example.')
            Installer(home=home, source=source).apply()
            unrelated = home/'.agents/skills/mine/SKILL.md'
            unrelated.parent.mkdir();unrelated.write_text('my own skill')
            (source/'commands/example.md').unlink()
            Installer(home=home, source=source).apply()
            self.assertFalse((home/'.agents/skills/example/SKILL.md').exists())
            self.assertEqual('my own skill', unrelated.read_text())

    def test_moved_source_replaces_directive_and_proxy_path(self):
        # 2026-09-26 claude-config → holeman-harness 개명: 옛 경로 지시가 남은 채 새 지시가 덧붙고 mcp 프록시는 옛 경로에 남았다.
        import tomllib
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp, 'home'); (home/'.codex').mkdir(parents=True)
            (home/'.codex/config.toml').write_text('developer_instructions = "내 지시"\n')
            (home/'.claude.json').write_text('{"mcpServers": {"atlassian": {}}}')
            sources = []
            for name in ['claude-config', 'holeman-harness']:
                source = Path(temp, name)
                for folder in ['skills', 'commands', 'agents', 'codex']:
                    (source/folder).mkdir(parents=True)
                (source/'CLAUDE.md').write_text('shared instructions')
                (source/'settings.json').write_text('{"hooks": {}}')
                (source/'codex/INTEGRATION.md').write_text('integration')
                (source/'codex/mcp_proxy.py').write_text('')
                sources.append(source)
            old, new = [source.resolve() for source in sources]
            Installer(home=home, source=sources[0]).apply()
            Installer(home=home, source=sources[1]).apply()
            config = tomllib.loads((home/'.codex/config.toml').read_text())
            instructions = config['developer_instructions']
            self.assertNotIn(str(old/'codex/INTEGRATION.md'), instructions)
            self.assertEqual(1, instructions.count(str(new/'codex/INTEGRATION.md')))
            self.assertIn('내 지시', instructions)
            self.assertEqual(str(new/'codex/mcp_proxy.py'), config['mcp_servers']['atlassian']['args'][0])


if __name__ == '__main__':
    unittest.main()
