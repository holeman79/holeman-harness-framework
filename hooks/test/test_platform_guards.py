"""플랫폼별 호출·인계·컨텍스트 정책의 회귀 검증."""
import importlib.util
import io
import json
from pathlib import Path
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

HOOKS = Path(__file__).resolve().parents[1]


def load(name):
    spec = importlib.util.spec_from_file_location(name, HOOKS / (name + '.py'))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def invoke(module, payload):
    output = io.StringIO()
    with patch('sys.stdin', io.StringIO(json.dumps(payload))), redirect_stdout(output):
        try:
            module.main()
        except SystemExit as signal:
            if signal.code not in (0, None):
                raise
    return json.loads(output.getvalue()) if output.getvalue().strip() else {}


class PlatformGuardTests(unittest.TestCase):
    def test_registered_invocations_are_commands(self):
        guard = load('question-guard')
        for text in ('$tdd-pipeline /tmp/HANDOFF.md', '/tdd-pipeline /tmp/HANDOFF.md',
                     '$command-plan 다음 계획', '$session-handoff', '/implement 계획'):
            with self.subTest(text=text):
                self.assertEqual('command', guard.classify(text))

    def test_references_are_not_implementation_approval(self):
        guard = load('question-guard')
        for text in ('$PATH', '$not-a-registered-skill', '/tmp/file.md',
                     '> $tdd-pipeline /tmp/HANDOFF.md',
                     '```text\n$tdd-pipeline /tmp/HANDOFF.md\n```',
                     '`$tdd-pipeline`', '$tdd-pipeline 이게 뭔가요?'):
            with self.subTest(text=text):
                self.assertIn(guard.classify(text), ('neutral', 'question'))

    def test_quote_does_not_turn_explicit_continuation_into_a_question(self):
        guard = load('question-guard')
        text = '> 승인한 수정을 어디서 진행할까요?\n\n이 세션에서 계속'
        self.assertEqual('command', guard.classify(text))
        self.assertEqual('command', guard.classify('이 세션에서 계속. 승인한 수정을 진행해.'))
        self.assertEqual('question', guard.classify('> 수정해줘\n\n왜 그래?'))
        self.assertEqual('mixed', guard.classify('응 진행해. 근데 어떻게 할까?'))

    def test_real_pipeline_requests_remain_recognized(self):
        guard = load('tdd-pipeline-guard')
        for text in ('$tdd-pipeline /tmp/HANDOFF.md', '/tdd-pipeline /tmp/HANDOFF.md',
                     'TDD 파이프라인으로 다음 기능을 구현해줘', '파이프라인 태워줘',
                     'TDD 파이프라인으로 구현해줘. 머지는 하지 마.'):
            with self.subTest(text=text):
                self.assertTrue(guard.pipeline_named(text.lower()))

    def test_pipeline_mentions_and_questions_do_not_invoke(self):
        guard = load('tdd-pipeline-guard')
        for text in ('Codex는 /tdd-pipeline이 아니라 $tdd-pipeline인데 다르게 표기할 수 있나?',
                     '/tdd-pipeline 이게 뭔가요?', '파이프라인으로 구현해줄 수 있어?',
                     '> /tdd-pipeline /tmp/HANDOFF.md',
                     '```text\n$tdd-pipeline /tmp/HANDOFF.md\n```',
                     '`/tdd-pipeline` 표기를 수정해줘', '기능을 구현할 수 있나?'):
            with self.subTest(text=text):
                self.assertFalse(guard.pipeline_named(text.lower()))
                self.assertEqual({}, invoke(guard, {'hook_event_name': 'UserPromptSubmit', 'prompt': text}))

    def test_pipeline_guidance_uses_runtime_spelling(self):
        guard = load('tdd-pipeline-guard')
        for runtime, call in (('codex', '$tdd-pipeline'), ('claude', '/tdd-pipeline')):
            result = invoke(guard, {'hook_event_name': 'UserPromptSubmit',
                                   'runtime': runtime, 'prompt': call + ' /tmp/HANDOFF.md'})
            self.assertIn('준수 (' + call + ')', result['hookSpecificOutput']['additionalContext'])

    def test_handoff_accepts_both_platform_prompt_blocks(self):
        guard = load('handoff-pipeline-guard')
        for call in ('$tdd-pipeline', '/tdd-pipeline'):
            document = '## 시작 프롬프트\n```text\n' + call + ' /tmp/HANDOFF.md\n\n구현해줘.\n```'
            self.assertEqual([], guard.missing_parts(document))

    def test_handoff_rejects_mentions_outside_start_prompt(self):
        guard = load('handoff-pipeline-guard')
        for call in ('$tdd-pipeline', '/tdd-pipeline'):
            document = '## 시작 프롬프트\n```text\n진행해줘.\n```\n## 참고\n' + call + ' /tmp/HANDOFF.md'
            self.assertTrue(guard.missing_parts(document))

    def test_handoff_errors_use_runtime_spelling(self):
        guard = load('handoff-pipeline-guard')
        for runtime, call in (('codex', '$tdd-pipeline'), ('claude', '/tdd-pipeline')):
            result = invoke(guard, {'runtime': runtime, 'tool_name': 'Write', 'tool_input': {
                'file_path': '/tmp/HANDOFF.md', 'content': '구현 테스트 후 커밋'}})
            self.assertIn(call + ' <이 문서의 절대경로>', result['hookSpecificOutput']['permissionDecisionReason'])

    def test_codex_context_is_informational_at_all_usage_levels(self):
        guard = load('context-budget-guard')
        with tempfile.TemporaryDirectory() as temp, patch.object(guard, 'CTX_DIR', temp):
            for used in (25840, 80000, 150000, 250000):
                Path(temp, 'session.json').write_text(json.dumps({
                    'context_window_size': 258400, 'total_input_tokens': used}))
                payload = {'runtime': 'codex', 'session_id': 'session', 'prompt': '새 작업을 구현해줘.'}
                for event in ('UserPromptSubmit', 'PreToolUse', 'Stop'):
                    with self.subTest(used=used, event=event):
                        result = invoke(guard, dict(payload, hook_event_name=event))
                        self.assertNotEqual('block', result.get('decision'))
                        context = result.get('hookSpecificOutput', {}).get('additionalContext', '')
                        for warning in ('상한', '인계', '금지', '새 세션 권장'):
                            self.assertNotIn(warning, context)
                        if event == 'UserPromptSubmit':
                            self.assertIn(f'{used:,}/258,400', context)

    def test_codex_stop_after_work_does_not_require_handoff(self):
        guard = load('context-budget-guard')
        with tempfile.TemporaryDirectory() as temp, patch.object(guard, 'CTX_DIR', temp):
            transcript = Path(temp, 'turn.jsonl')
            rows = [
                {'type': 'user', 'message': {'content': '구현해줘'}},
                {'type': 'assistant', 'message': {'content': [{'type': 'tool_use', 'name': 'Edit'}],
                                                'usage': {'input_tokens': 200000}}},
            ]
            transcript.write_text('\n'.join(json.dumps(row) for row in rows))
            Path(temp, 'session.json').write_text(json.dumps({'context_window_size': 258400}))
            payload = {'hook_event_name': 'Stop', 'session_id': 'session', 'transcript_path': str(transcript)}
            self.assertEqual({}, invoke(guard, dict(payload, runtime='codex')))
            self.assertEqual('block', invoke(guard, payload)['decision'])

    def test_codex_does_not_guess_window_from_claude_settings(self):
        guard = load('context-budget-guard')
        with tempfile.TemporaryDirectory() as temp, patch.object(guard, 'CTX_DIR', temp):
            Path(temp, 'session.json').write_text(json.dumps({'total_input_tokens': 80000}))
            result = invoke(guard, {'runtime': 'codex', 'session_id': 'session', 'hook_event_name': 'UserPromptSubmit'})
            self.assertEqual({}, result)


if __name__ == '__main__':
    unittest.main()
