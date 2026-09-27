"""파이프라인 에이전트의 모델 값을 고정한다.

판정 에이전트(리뷰·검증)는 작성 에이전트보다 상위 모델에서 돈다 — 같은 모델이면 작성자가 놓친 것을
같은 이유로 놓친다(사각지대 공유). frontmatter 의 `model` 값이 오타이거나 인식되지 않으면 에러 없이
메인 모델로 폴백하므로, 분리가 조용히 사라지는 것을 이 테스트가 잡는다.
출처: 사내 팀 하네스의 에이전트 모델 분리 테스트(원본 위치는 회사 층 UPSTREAM.md)
"""
import re
import unittest
from pathlib import Path

AGENTS = Path(__file__).resolve().parents[1]

AUTHORS = {"tdd": "opus", "kotest-writer": "opus", "code-implementer": "opus"}
JUDGES = {"code-reviewer": "fable", "verifier": "fable"}
TIER = {"sonnet": 1, "opus": 2, "fable": 3}


def model_of(name):
    text = (AGENTS / f"{name}.md").read_text(encoding="utf-8")
    front = text.split("---", 2)[1]
    match = re.search(r"^model:\s*(\S+)", front, re.MULTILINE)
    return match.group(1) if match else None


class AgentModelTest(unittest.TestCase):
    def test_values_are_pinned(self):
        for name, expected in {**AUTHORS, **JUDGES}.items():
            with self.subTest(agent=name):
                self.assertEqual(model_of(name), expected)

    def test_judges_outrank_every_author(self):
        top_author = max(TIER.get(model_of(name), 0) for name in AUTHORS)
        for name in JUDGES:
            with self.subTest(agent=name):
                self.assertGreater(TIER.get(model_of(name), 0), top_author)


if __name__ == "__main__":
    unittest.main()
