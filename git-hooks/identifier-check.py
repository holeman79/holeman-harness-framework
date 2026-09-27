#!/usr/bin/env python3
"""identifier-check — 공용 코어에 회사·개인 식별자가 새로 들어오는 것을 커밋 단계에서 막는다.

배경 (2026-09-23 공용화, docs/ADR.md):
  이 저장소는 팀원·다른 사람에게 주는 공용 코어다. 그런데 규칙의 배경·예시를 적다 보면
  회사 프로젝트명·Jira 키·MR 번호·운영 수치·개인 절대경로가 자연스럽게 섞여 들어온다
  (공용화 직전 실측: 코어 곳곳에 수십 줄). 글로 "적지 마라"라고 두면 또 들어오므로 기계로 잰다.

무엇을 보나:
  · `git diff --cached -U0` 의 **추가된 줄만** — 기존 줄은 건드리지 않는다(과거 이력으로 커밋이 막히지 않게).
  · 내장 패턴(누구의 저장소에서도 식별자인 모양):
      - 개인 절대경로  `/Users/<계정>`   (허용: `/Users/someone`, `/Users/<…>`)
      - Jira 키 모양   대문자 접두어-숫자  (허용 접두어: ALLOWED_KEY_PREFIXES)
      - MR 번호 모양   느낌표+숫자         (허용: `!456` — 가상 예시)
      - 사설 IP        10/8 · 172.16/12 · 192.168/16  (사내 호스트 주소. 2026-09-27: settings.json 권한 규칙으로 들어와
                       3커밋 동안 못 잡았다 — 사내 도메인은 오버레이 금지어가 맡는다)
  · 금지어 목록 — **코어에 쓰지 않는다.** 목록 자체가 식별자이기 때문이다.
    오버레이 저장소(`$HOLEMAN_HARNESS_PRIVATE` — 옛 이름 `$CLAUDE_CONFIG_PRIVATE` 도 읽는다, 기본 `<코어>/../holeman-harness-private`)의
    `*/forbidden-words.txt` 를 읽는다(한 줄에 하나, `#` 주석, 대소문자 무시·부분 일치).
    오버레이가 없는 팀원 머신에선 내장 패턴만 돈다.

우회:
  의도적인 예시라면 그 줄 어딘가에 `identifier-ok` 를 적는다(주석 안이어도 된다).

실행:
  git-hooks/pre-commit 이 부른다. 직접: `python3 git-hooks/identifier-check.py` (스테이징 기준, 위반 시 exit 1)
  테스트용으로 diff 를 stdin 으로 줄 수 있다: `... --diff -`.
"""
import os
import re
import subprocess
import sys

ALLOWED_KEY_PREFIXES = {
    "ADR", "UTF", "SHA", "ISO", "RFC", "PROJ", "CVE", "PEP", "JEP", "KIP", "HTTP", "TLS", "X", "ES",
    "PLAN",  # plan-creation 계획서 파일명 PLAN-{날짜}-{요약} — 티켓 키가 아니다
}
HOME_RE = re.compile(r"/Users/(?!someone\b|<)([A-Za-z0-9._-]+)")
KEY_RE = re.compile(r"\b([A-Z][A-Z0-9]{1,9})-(\d{2,})\b")
MR_RE = re.compile(r"(?<![\w!])!(\d{2,})\b")
MR_ALLOWED = {"456"}
# 앞뒤가 숫자·점으로 이어지면 버전 문자열(v1.10.0.2)이지 주소가 아니다.
PRIVATE_IP_RE = re.compile(
    r"(?<![\w.])(10\.\d{1,3}|172\.(?:1[6-9]|2\d|3[01])|192\.168)\.\d{1,3}\.\d{1,3}(?![\w]|\.\d)"
)
BYPASS = "identifier-ok"


def repo_root():
    return subprocess.run(["git", "rev-parse", "--show-toplevel"], capture_output=True, text=True, check=True).stdout.strip()


def load_forbidden(root):
    private = os.environ.get("HOLEMAN_HARNESS_PRIVATE") or os.environ.get("CLAUDE_CONFIG_PRIVATE") or os.path.join(root, "..", "holeman-harness-private")
    words = []
    if not os.path.isdir(private):
        return words
    for layer in sorted(os.listdir(private)):
        path = os.path.join(private, layer, "forbidden-words.txt")
        if not os.path.isfile(path):
            continue
        for line in open(path, encoding="utf-8"):
            w = line.split("#", 1)[0].strip()
            if w:
                words.append(w)
    return words


def added_lines(diff_text):
    """(파일, 새 줄 번호, 내용) — 추가된 줄만."""
    path, lineno = None, 0
    for raw in diff_text.splitlines():
        if raw.startswith("+++ "):
            path = raw[6:] if raw.startswith("+++ b/") else None
            continue
        if raw.startswith("@@"):
            m = re.search(r"\+(\d+)", raw)
            lineno = int(m.group(1)) if m else 0
            continue
        if path is None:
            continue
        if raw.startswith("+"):
            yield path, lineno, raw[1:]
            lineno += 1


def violations(line, forbidden):
    found = []
    for m in HOME_RE.finditer(line):
        found.append(f"개인 절대경로 `/Users/{m.group(1)}` — `~` 나 `$HOME` 으로")
    for m in KEY_RE.finditer(line):
        if m.group(1) not in ALLOWED_KEY_PREFIXES:
            found.append(f"티켓 키 모양 `{m.group(0)}` — 가상 예시는 `PROJ-123`")
    for m in MR_RE.finditer(line):
        if m.group(1) not in MR_ALLOWED:
            found.append(f"MR 번호 모양 `!{m.group(1)}` — 가상 예시는 `!456`")
    for m in PRIVATE_IP_RE.finditer(line):
        found.append(f"사설 IP `{m.group(0)}` — 사내 호스트는 holeman-harness-private 층으로")
    low = line.lower()
    for w in forbidden:
        if w.lower() in low:
            found.append(f"금지어 `{w}` (오버레이 forbidden-words.txt)")
    return found


def main():
    if len(sys.argv) >= 3 and sys.argv[1] == "--diff":
        diff = sys.stdin.read() if sys.argv[2] == "-" else open(sys.argv[2], encoding="utf-8").read()
    else:
        diff = subprocess.run(["git", "diff", "--cached", "-U0", "--no-color", "--no-ext-diff"],
                              capture_output=True, text=True, check=True).stdout
    try:
        root = repo_root()
    except subprocess.CalledProcessError:
        root = os.getcwd()
    forbidden = load_forbidden(root)
    hits = []
    for path, n, text in added_lines(diff):
        if BYPASS in text:
            continue
        for v in violations(text, forbidden):
            hits.append(f"  {path}:{n}  {v}")
    if hits:
        print("✖ [identifier-check] 공용 코어에 식별자가 들어오려 한다 — 커밋 중단.", file=sys.stderr)
        print("\n".join(hits), file=sys.stderr)
        print("  → 회사·개인 전용이면 holeman-harness-private 층으로, 예시면 가상값으로. "
              "의도적 예시는 그 줄에 `identifier-ok`.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
