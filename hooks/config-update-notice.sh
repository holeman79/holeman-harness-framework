#!/usr/bin/env bash
# config-update-notice — SessionStart 에서 holeman-harness(코어)·holeman-harness-private(오버레이)이 원격보다 뒤처졌으면 **알리기만** 한다.
#
# 자동 pull 을 하지 않는 이유(docs/ADR.md ADR-016): 이 저장소들은 ~/.claude 로 symlink 돼 있어 다른 세션이 지금 고치고 있을 수 있다.
# 세션 시작마다 pull 하면 그 편집을 덮거나 충돌 상태로 만든다. 사람이 보고 pull 한다.
#
# · fetch 는 FETCH_HEAD 가 6시간보다 오래됐을 때만, 3초 제한(perl alarm — macOS 엔 timeout 이 없다). 네트워크 실패는 조용히 넘긴다.
# · 출력(stdout)은 SessionStart 훅 규약대로 세션 컨텍스트에 한 줄 실린다. 뒤처진 게 없으면 아무것도 안 찍는다.
# · 항상 exit 0 — 알림 훅이 세션 시작을 막으면 안 된다.
# · 원 작업 트리가 기본 브랜치(master/main)가 아니면 한 줄 경고한다 — ~/.claude 는 체크아웃된 브랜치를 그대로 쓴다.
#   2026-09-26: 이미 머지된 fix/codex-platform-invocation 에 세션들이 커밋 6개를 더 쌓고 push 해 master 와 갈라졌다.
set -u
STALE_SECS=$((6 * 3600))

core="$(cd "$(dirname "$(readlink ~/.claude/CLAUDE.md 2>/dev/null || echo ~/.claude/CLAUDE.md)")" 2>/dev/null && pwd)" || exit 0
repos=("$core")
priv="${HOLEMAN_HARNESS_PRIVATE:-${CLAUDE_CONFIG_PRIVATE:-$core/../holeman-harness-private}}"
[ -d "$priv/.git" ] && repos+=("$(cd "$priv" && pwd)")

for repo in "${repos[@]}"; do
  default=""
  for b in master main; do git -C "$repo" show-ref -q --verify "refs/heads/$b" && { default=$b; break; }; done
  branch="$(git -C "$repo" symbolic-ref -q --short HEAD 2>/dev/null)" || branch="(detached HEAD)"
  if [ -n "$default" ] && [ "$branch" != "$default" ]; then
    merged=""
    git -C "$repo" show-ref -q --verify "refs/remotes/origin/$default" \
      && git -C "$repo" merge-base --is-ancestor HEAD "origin/$default" 2>/dev/null && merged=" — 이미 $default 에 머지된 브랜치다"
    echo "[config-update-notice] $(basename "$repo") 원 작업 트리가 $default 가 아니라 $branch 에 있다${merged}. ~/.claude 는 이 브랜치를 그대로 쓰므로 여기에 커밋을 쌓지 말고, 진행 중인 작업이 없으면 사용자에게 \`git -C $repo switch $default && git -C $repo pull\` 을 권하라."
  fi
  git -C "$repo" rev-parse --abbrev-ref '@{u}' >/dev/null 2>&1 || continue
  fh="$(git -C "$repo" rev-parse --git-path FETCH_HEAD 2>/dev/null)"
  case "$fh" in /*) ;; *) fh="$repo/$fh" ;; esac
  age=$STALE_SECS
  [ -f "$fh" ] && age=$(( $(date +%s) - $(stat -f %m "$fh" 2>/dev/null || echo 0) ))
  if [ "$age" -ge "$STALE_SECS" ]; then
    GIT_SSH_COMMAND="ssh -o ConnectTimeout=3 -o BatchMode=yes" GIT_TERMINAL_PROMPT=0 \
      perl -e 'alarm 3; exec @ARGV' git -C "$repo" fetch -q 2>/dev/null || true
  fi
  behind="$(git -C "$repo" rev-list --count 'HEAD..@{u}' 2>/dev/null || echo 0)"
  if [ "${behind:-0}" -gt 0 ]; then
    echo "[config-update-notice] $(basename "$repo") 이 원격($(git -C "$repo" rev-parse --abbrev-ref '@{u}'))보다 ${behind}커밋 뒤처져 있다 — 자동으로 당기지 않는다. 다른 세션 편집이 없을 때 사용자에게 \`git -C $repo pull\` 을 권하라."
  fi
done
exit 0
