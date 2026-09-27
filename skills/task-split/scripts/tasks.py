#!/usr/bin/env python3
"""tasks.py — task-split 산출물(task 파일)의 검증·현황·다음 task 계산.

판단을 모델에 맡기지 않고 frontmatter 만 읽어 결정론적으로 계산한다
(출처: 사내 팀 하네스 `prd-init/scripts/validate-tasks.sh` · `loop/scripts/next-action.sh`).

사용:
  tasks.py validate <task 디렉토리>   0 통과 / 1 위반 / 2 검증 대상 없음(task 파일 0개 — 위반 아님)
  tasks.py status   <task 디렉토리>   frontmatter 집계 표 (인덱스 파일을 두지 않는 대신)
  tasks.py next     <task 디렉토리> [--base develop]
      NEXT <id> <분기 기준 브랜치>   착수할 task — 의존이 모두 done 인 가장 작은 todo
      DONE                          남은 task 없음
      BLOCKED <id>                  needs_human task 가 남은 task 를 막고 있다
      RESUME <id> <브랜치>          in_progress 로 남은 task — 중단된 순회를 이어서 한다(먼저 처리)
  tasks.py set      <task 디렉토리> <id> key=value ...   frontmatter 값 갱신 (status·branch)

task 디렉토리 = 계획서와 같은 이름의 디렉토리 (`docs/plans/PLAN-…/`), 파일 = `NNN-<이름>.md`.
"""
import os
import re
import sys
from pathlib import Path

STATUSES = ("todo", "in_progress", "done", "needs_human")
REQUIRED_FIELDS = ("id", "title", "status", "depends_on", "applies_skills")
REQUIRED_SECTIONS = ("목표", "범위", "변경 대상 파일", "테스트 요구사항", "완료 조건", "미결 사항")
FILE_RE = re.compile(r"^(\d{3})-[a-z0-9-]+\.md$")
DEFAULT_SKILLS = Path(os.path.expanduser("~/.claude/skills"))


def split_front(text):
    if not text.startswith("---\n"):
        return None, text
    end = text.find("\n---\n", 4)
    if end < 0:
        return None, text
    return text[4:end + 1], text[end + 5:]


def parse_front(front):
    """이 템플릿이 쓰는 YAML 부분집합만 읽는다: 스칼라, 인라인 리스트, 블록 리스트."""
    fields, key = {}, None
    for line in front.splitlines():
        item = re.match(r"^\s+-\s*(.+)$", line)
        if item and key is not None:
            fields[key] = (fields[key] or []) + [unquote(item.group(1))]
            continue
        m = re.match(r"^([A-Za-z_]+):\s*(.*)$", line)
        if not m:
            continue
        key, raw = m.group(1), strip_comment(m.group(2))
        if raw.startswith("["):
            fields[key] = [unquote(v) for v in raw.strip("[]").split(",") if v.strip()]
        elif raw == "":
            fields[key] = None
        else:
            fields[key] = unquote(raw)
    return fields


def strip_comment(raw):
    return re.sub(r"\s+#.*$", "", raw).strip()


def unquote(v):
    return v.strip().strip('"').strip("'")


def load(task_dir):
    tasks = {}
    for path in sorted(Path(task_dir).glob("[0-9][0-9][0-9]-*.md")):
        front, body = split_front(path.read_text(encoding="utf-8"))
        fields = parse_front(front) if front is not None else None
        tasks[path.name[:3]] = {"path": path, "fields": fields, "body": body}
    return tasks


def as_list(value):
    return value if isinstance(value, list) else []


def sections(body):
    found = {}
    parts = re.split(r"^##\s+(.+?)\s*$", body, flags=re.MULTILINE)
    for i in range(1, len(parts), 2):
        found[parts[i]] = parts[i + 1]
    return found


def ancestors(tasks, tid, seen=None):
    seen = set() if seen is None else seen
    fields = tasks.get(tid, {}).get("fields") or {}
    for dep in as_list(fields.get("depends_on")):
        if dep not in seen and dep < tid:
            seen.add(dep)
            ancestors(tasks, dep, seen)
    return seen


def validate(task_dir, skills_dir=DEFAULT_SKILLS):
    """위반 목록. task 파일이 없으면 None(검증 대상 없음)."""
    tasks = load(task_dir)
    if not tasks:
        return None
    errors = []
    for tid, t in tasks.items():
        name, fields = t["path"].name, t["fields"]
        if not FILE_RE.match(name):
            errors.append(f"{name}: 파일명은 NNN-<kebab-이름>.md")
        if fields is None:
            errors.append(f"{name}: frontmatter(--- 블록) 없음")
            continue
        for key in REQUIRED_FIELDS:
            if key not in fields:
                errors.append(f"{name}: 필수 필드 {key} 없음")
        if fields.get("id") != tid:
            errors.append(f"{name}: id({fields.get('id')})가 파일명 번호({tid})와 다름")
        if fields.get("status") not in STATUSES:
            errors.append(f"{name}: status 는 {'|'.join(STATUSES)} 중 하나 (현재 {fields.get('status')})")
        found = sections(t["body"])
        for sec in REQUIRED_SECTIONS:
            if sec not in found:
                errors.append(f"{name}: 절 '## {sec}' 없음")
        if "완료 조건" in found and not re.search(r"^\s*-\s\[[ xX]\]\s+\S", found["완료 조건"], re.MULTILINE):
            errors.append(f"{name}: 완료 조건에 체크박스 항목(- [ ] …)이 최소 1개 필요")
        deps = as_list(fields.get("depends_on"))
        for dep in deps:
            if dep not in tasks:
                errors.append(f"{name}: depends_on 대상 {dep} 없음")
            elif dep >= tid:
                errors.append(f"{name}: depends_on {dep} — 자기보다 작은 번호만 허용(순환 방지)")
        valid = [d for d in deps if d in tasks and d < tid]
        if len(valid) > 1:
            top = max(valid)
            reach = ancestors(tasks, top)
            for dep in valid:
                if dep != top and dep not in reach:
                    errors.append(f"{name}: depends_on {dep} 가 {top} 의 조상이 아님 — 한 스택 사슬 위에 있어야 분기 기준을 하나로 정할 수 있다")
        for skill in as_list(fields.get("applies_skills")):
            if not (Path(skills_dir) / skill / "SKILL.md").is_file():
                errors.append(f"{name}: applies_skills '{skill}' 스킬 없음 ({skills_dir})")
    return errors


def next_task(task_dir, base="develop"):
    tasks = load(task_dir)
    status = {tid: (t["fields"] or {}).get("status") for tid, t in tasks.items()}
    pending = [tid for tid, s in status.items() if s != "done"]
    if not pending:
        return ("DONE", None, None)
    started = sorted(tid for tid in pending if status[tid] == "in_progress")
    if started:
        return ("RESUME", started[0], (tasks[started[0]]["fields"] or {}).get("branch") or None)
    for tid in sorted(pending):
        fields = tasks[tid]["fields"] or {}
        if status[tid] != "todo":
            continue
        deps = as_list(fields.get("depends_on"))
        if all(status.get(d) == "done" for d in deps):
            if not deps:
                return ("NEXT", tid, base)
            return ("NEXT", tid, (tasks[max(deps)]["fields"] or {}).get("branch") or base)
    blocked = sorted(tid for tid, s in status.items() if s == "needs_human")
    if blocked:
        return ("BLOCKED", blocked[0], None)
    return ("WAIT", None, None)


def set_fields(task_dir, tid, updates):
    if "status" in updates and updates["status"] not in STATUSES:
        raise ValueError(f"status 는 {'|'.join(STATUSES)} 중 하나")
    path = load(task_dir)[tid]["path"]
    front, body = split_front(path.read_text(encoding="utf-8"))
    lines = front.splitlines()
    for key, value in updates.items():
        idx = next((i for i, l in enumerate(lines) if l.startswith(f"{key}:")), None)
        if idx is None:
            lines.append(f"{key}: {value}")
        else:
            lines[idx] = f"{key}: {value}"
    path.write_text("---\n" + "\n".join(lines) + "\n---\n" + body, encoding="utf-8")


def status_table(task_dir):
    rows = ["| id | 제목 | 상태 | 의존 | 브랜치 |", "|---|---|---|---|---|"]
    for tid, t in load(task_dir).items():
        f = t["fields"] or {}
        rows.append(f"| {tid} | {f.get('title', '')} | {f.get('status', '')} | "
                    f"{', '.join(as_list(f.get('depends_on'))) or '—'} | {f.get('branch') or '—'} |")
    return "\n".join(rows)


def main(argv):
    if len(argv) < 3:
        print(__doc__, file=sys.stderr)
        return 2
    cmd, task_dir = argv[1], Path(argv[2])
    if cmd == "validate":
        errors = validate(task_dir)
        if errors is None:
            print(f"검증 대상 없음: {task_dir}")
            return 2
        for e in errors:
            print(f"  ❌ {e}", file=sys.stderr)
        print("통과" if not errors else f"위반 {len(errors)}건")
        return 1 if errors else 0
    if cmd == "status":
        print(status_table(task_dir))
        return 0
    if cmd == "next":
        base = argv[argv.index("--base") + 1] if "--base" in argv else "develop"
        kind, tid, branch = next_task(task_dir, base)
        print(" ".join(x for x in (kind, tid, branch) if x))
        return 0
    if cmd == "set":
        updates = dict(a.split("=", 1) for a in argv[4:])
        set_fields(task_dir, argv[3], updates)
        return 0
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
