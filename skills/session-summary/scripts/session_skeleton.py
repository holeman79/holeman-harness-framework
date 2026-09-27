#!/usr/bin/env python3
"""세션 트랜스크립트에서 요약에 필요한 뼈대만 뽑는다.

원본 JSONL 은 수 MB라 통째로 읽으면 컨텍스트가 터진다. 여기서는 사람이 실제로 말한
turn 과, 그 turn 에서 벌어진 일(손댄 파일·실행한 명령의 요지·만들어진 PR)만 남긴다.
판단(굵직한 단위로 묶기, 상태 배지)은 이 스크립트가 하지 않는다 — 모델의 몫이다.

사용법:
    session_skeleton.py                     # 현재 디렉토리의 최근 세션
    session_skeleton.py <jsonl 경로>         # 특정 세션
    session_skeleton.py --session-id <uuid>  # 세션 id 로 지정
    session_skeleton.py --full               # 자르지 않고 전부
"""
import argparse
import json
import os
import pathlib
import re
import sys

PROJECTS = pathlib.Path.home() / ".claude" / "projects"
PROMPT_CLIP = 220
CMD_CLIP = 90
MAX_CMDS_PER_TURN = 8
MAX_FILES_PER_TURN = 12

# 슬래시 커맨드 래퍼·이미지 첨부처럼 사람이 타이핑한 게 아닌 줄
NOISE_RE = re.compile(
    r"^\s*(?:<local-command-caveat>|<command-message>|<command-name>|"
    r"<command-args>|<local-command-stdout>|\[Image: source:)")
PR_URL_RE = re.compile(r"https?://(?:github\.com|git\.[\w.]+)/\S*?/(?:pull|merge_requests|-/merge_requests)/\d+")


def slug(path):
    """cwd 를 프로젝트 디렉토리 이름으로 — '/a/b' → '-a-b'."""
    return str(path).replace("/", "-")


def find_transcript(session_id=None, cwd=None):
    d = PROJECTS / slug(cwd or os.getcwd())
    if not d.is_dir():
        sys.exit(f"세션 디렉토리가 없다: {d}")
    if session_id:
        f = d / f"{session_id}.jsonl"
        if not f.exists():
            sys.exit(f"그 세션 파일이 없다: {f}")
        return f
    files = sorted(d.glob("*.jsonl"), key=lambda p: p.stat().st_mtime, reverse=True)
    if not files:
        sys.exit(f"세션 파일이 하나도 없다: {d}")
    return files[0]


def text_of(content):
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(b.get("text", "") for b in content
                         if isinstance(b, dict) and b.get("type") == "text")
    return ""


def is_human_turn(rec):
    """사람이 실제로 친 turn인가.

    스킬 본문·훅 주입처럼 시스템이 넣은 user 레코드는 isMeta 가 붙는다. 이걸 안 거르면
    스킬 문서 전문이 '사용자 요청'으로 잡혀 요약이 통째로 오염된다."""
    if rec.get("type") != "user" or rec.get("isMeta"):
        return False
    txt = text_of(rec.get("message", {}).get("content"))
    return bool(txt.strip()) and not NOISE_RE.match(txt)


def tool_uses(rec):
    if rec.get("type") != "assistant":
        return []
    c = rec.get("message", {}).get("content")
    if not isinstance(c, list):
        return []
    return [b for b in c if isinstance(b, dict) and b.get("type") == "tool_use"]


def clip(s, n):
    s = " ".join(str(s).split())
    return s if len(s) <= n else s[:n - 1] + "…"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("path", nargs="?", help="트랜스크립트 jsonl 경로")
    ap.add_argument("--session-id")
    ap.add_argument("--cwd", help="프로젝트 디렉토리 (기본: 현재 디렉토리)")
    ap.add_argument("--full", action="store_true", help="자르지 않고 전부 출력")
    a = ap.parse_args()

    f = pathlib.Path(a.path) if a.path else find_transcript(a.session_id, a.cwd)
    recs = []
    for line in f.open(encoding="utf-8"):
        line = line.strip()
        if line:
            try:
                recs.append(json.loads(line))
            except json.JSONDecodeError:
                continue

    # pr-link 은 PR 하나당 수십 번 반복 기록된다(turn 마다 다시 남는다). URL 로 접는다.
    prs = {r.get("prUrl") for r in recs if r.get("type") == "pr-link" and r.get("prUrl")}

    turns, cur = [], None
    for r in recs:
        if is_human_turn(r):
            cur = {"time": (r.get("timestamp") or "")[:16].replace("T", " "),
                   "prompt": text_of(r.get("message", {}).get("content")).strip(),
                   "files": [], "cmds": [], "skills": [], "agents": [], "prs": []}
            turns.append(cur)
            continue
        if cur is None:
            continue
        def add(key, value):
            """같은 값은 한 번만. 한 turn 에서 같은 PR 링크가 명령과 응답 양쪽에 나오는 게
            흔해서, 리스트 컴프리헨션으로 한꺼번에 더하면 중복이 그대로 남는다."""
            if value and value not in cur[key]:
                cur[key].append(value)

        for t in tool_uses(r):
            name, inp = t.get("name", ""), t.get("input", {}) or {}
            if name in ("Edit", "Write", "NotebookEdit"):
                add("files", inp.get("file_path", ""))
            elif name == "Bash":
                c = inp.get("command", "")
                for u in PR_URL_RE.findall(c):
                    add("prs", u)
                add("cmds", clip(c.split("\n")[0], CMD_CLIP))
            elif name == "Skill":
                add("skills", inp.get("skill", ""))
            elif name in ("Task", "Agent"):
                add("agents", inp.get("description") or inp.get("subagent_type") or "")
        for u in PR_URL_RE.findall(text_of(r.get("message", {}).get("content"))):
            add("prs", u)

    out = [f"# 세션 뼈대 — {f.name}",
           f"# 사람 turn {len(turns)}개 · 레코드 {len(recs)}개",
           f"# (파일: {f})", ""]
    for i, t in enumerate(turns, 1):
        out.append(f"[{i}] {t['time']}  {clip(t['prompt'], 10**9 if a.full else PROMPT_CLIP)}")
        if t["skills"]:
            out.append(f"      스킬: {', '.join(t['skills'])}")
        if t["agents"]:
            out.append(f"      에이전트: {', '.join(t['agents'])}")
        if t["files"]:
            fs = t["files"] if a.full else t["files"][:MAX_FILES_PER_TURN]
            more = "" if len(fs) == len(t["files"]) else f" (+{len(t['files']) - len(fs)}개)"
            out.append(f"      파일: {', '.join(fs)}{more}")
        if t["cmds"]:
            cs = t["cmds"] if a.full else t["cmds"][:MAX_CMDS_PER_TURN]
            more = "" if len(cs) == len(t["cmds"]) else f"      … 외 {len(t['cmds']) - len(cs)}건"
            out.append("      명령: " + f"\n{' ' * 12}".join(cs))
            if more:
                out.append(more)
        if t["prs"]:
            out.append(f"      PR/MR: {', '.join(t['prs'])}")
        out.append("")
    if prs:
        out += ["# 세션에 기록된 PR 링크", *(f"  {p}" for p in sorted(prs))]

    print("\n".join(out))


if __name__ == "__main__":
    main()
