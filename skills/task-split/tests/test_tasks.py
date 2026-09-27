"""task-split 검증 스크립트(tasks.py)의 계약 검증."""
import importlib.util
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "tasks.py"
spec = importlib.util.spec_from_file_location("tasks", SCRIPT)
tasks = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tasks)

BODY = """
## 목표
무엇이 가능해진다.

## 범위
In: 이것. Out: 저것.

## 변경 대상 파일
- `a.kt`

## 테스트 요구사항
- 정상·실패

## 완료 조건
- [ ] 동작한다

## 미결 사항
없음
"""


def task(id, status="todo", depends_on="[]", applies_skills="[]", branch='""', body=BODY, extra=""):
    return (
        f'---\nid: "{id}"\ntitle: 제목 {id}\nstatus: {status}\ndepends_on: {depends_on}\n'
        f"applies_skills: {applies_skills}\nbranch: {branch}\n{extra}---\n{body}"
    )


class Fixture(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name) / "PLAN-2026-09-26-sample"
        self.dir.mkdir()
        self.skills = Path(self.tmp.name) / "skills"
        for name in ("redis-expert", "domain-driven-design"):
            (self.skills / name).mkdir(parents=True)
            (self.skills / name / "SKILL.md").write_text("x")

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, name, text):
        (self.dir / name).write_text(text, encoding="utf-8")

    def errors(self):
        return tasks.validate(self.dir, self.skills)


class ValidateTest(Fixture):
    def test_valid_chain_passes(self):
        self.write("001-a.md", task("001"))
        self.write("002-b.md", task("002", depends_on='["001"]', applies_skills='["redis-expert"]'))
        self.assertEqual(self.errors(), [])

    def test_empty_dir_is_no_target(self):
        self.assertIsNone(self.errors())

    def test_id_must_match_filename(self):
        self.write("001-a.md", task("002"))
        self.assertTrue(any("id" in e for e in self.errors()))

    def test_missing_required_field(self):
        self.write("001-a.md", task("001").replace("title: 제목 001\n", ""))
        self.assertTrue(any("title" in e for e in self.errors()))

    def test_status_enum(self):
        self.write("001-a.md", task("001", status="wip"))
        self.assertTrue(any("status" in e for e in self.errors()))

    def test_acceptance_needs_checkbox(self):
        self.write("001-a.md", task("001", body=BODY.replace("- [ ] 동작한다", "동작한다")))
        self.assertTrue(any("완료 조건" in e for e in self.errors()))

    def test_required_section_missing(self):
        self.write("001-a.md", task("001", body=BODY.replace("## 미결 사항\n없음\n", "")))
        self.assertTrue(any("미결 사항" in e for e in self.errors()))

    def test_dependency_must_exist(self):
        self.write("002-b.md", task("002", depends_on='["001"]'))
        self.assertTrue(any("001" in e for e in self.errors()))

    def test_dependency_must_be_smaller(self):
        self.write("001-a.md", task("001", depends_on='["002"]'))
        self.write("002-b.md", task("002"))
        self.assertTrue(any("작은 번호" in e for e in self.errors()))

    def test_multi_dependency_must_share_one_stack(self):
        self.write("001-a.md", task("001"))
        self.write("002-b.md", task("002"))
        self.write("003-c.md", task("003", depends_on='["001", "002"]'))
        self.assertTrue(any("스택" in e for e in self.errors()))

    def test_multi_dependency_on_one_chain_passes(self):
        self.write("001-a.md", task("001"))
        self.write("002-b.md", task("002", depends_on='["001"]'))
        self.write("003-c.md", task("003", depends_on='["001", "002"]'))
        self.assertEqual(self.errors(), [])

    def test_unknown_skill_rejected(self):
        self.write("001-a.md", task("001", applies_skills='["no-such-skill"]'))
        self.assertTrue(any("no-such-skill" in e for e in self.errors()))

    def test_block_list_yaml_is_read(self):
        self.write("001-a.md", task("001"))
        self.write("002-b.md", task("002", depends_on='\n  - "001"'))
        self.assertEqual(self.errors(), [])


class TemplateTest(Fixture):
    def test_template_satisfies_contract(self):
        template = (SCRIPT.parents[1] / "templates" / "task.md").read_text(encoding="utf-8")
        self.write("001-a.md", template.replace('"NNN"', '"001"'))
        self.assertEqual(self.errors(), [])


class NextTest(Fixture):
    def test_first_todo_branches_from_develop(self):
        self.write("001-a.md", task("001"))
        self.assertEqual(tasks.next_task(self.dir), ("NEXT", "001", "develop"))

    def test_dependent_branches_from_dependency_branch(self):
        self.write("001-a.md", task("001", status="done", branch="feat/x-001-a"))
        self.write("002-b.md", task("002", depends_on='["001"]'))
        self.assertEqual(tasks.next_task(self.dir), ("NEXT", "002", "feat/x-001-a"))

    def test_in_progress_is_resumed_first(self):
        self.write("001-a.md", task("001", status="in_progress", branch="feat/x-001-a"))
        self.write("002-b.md", task("002"))
        self.assertEqual(tasks.next_task(self.dir), ("RESUME", "001", "feat/x-001-a"))

    def test_skips_task_whose_dependency_is_blocked(self):
        self.write("001-a.md", task("001", status="needs_human"))
        self.write("002-b.md", task("002", depends_on='["001"]'))
        self.write("003-c.md", task("003"))
        self.assertEqual(tasks.next_task(self.dir), ("NEXT", "003", "develop"))

    def test_all_done(self):
        self.write("001-a.md", task("001", status="done", branch="b"))
        self.assertEqual(tasks.next_task(self.dir), ("DONE", None, None))

    def test_blocked_by_needs_human(self):
        self.write("001-a.md", task("001", status="needs_human"))
        self.write("002-b.md", task("002", depends_on='["001"]'))
        self.assertEqual(tasks.next_task(self.dir), ("BLOCKED", "001", None))

    def test_base_option_overrides_develop(self):
        self.write("001-a.md", task("001"))
        self.assertEqual(tasks.next_task(self.dir, base="main"), ("NEXT", "001", "main"))


class SetTest(Fixture):
    def test_set_updates_frontmatter_only(self):
        self.write("001-a.md", task("001"))
        tasks.set_fields(self.dir, "001", {"status": "in_progress", "branch": "feat/x-001-a"})
        text = (self.dir / "001-a.md").read_text(encoding="utf-8")
        self.assertIn("status: in_progress", text)
        self.assertIn("branch: feat/x-001-a", text)
        self.assertTrue(text.endswith(BODY))
        self.assertEqual(self.errors(), [])

    def test_set_rejects_bad_status(self):
        self.write("001-a.md", task("001"))
        with self.assertRaises(ValueError):
            tasks.set_fields(self.dir, "001", {"status": "wip"})


class StatusTest(Fixture):
    def test_status_table_lists_every_task(self):
        self.write("001-a.md", task("001", status="done", branch="b1"))
        self.write("002-b.md", task("002", depends_on='["001"]'))
        table = tasks.status_table(self.dir)
        self.assertIn("| 001 |", table)
        self.assertIn("| 002 |", table)
        self.assertIn("done", table)


if __name__ == "__main__":
    unittest.main()
