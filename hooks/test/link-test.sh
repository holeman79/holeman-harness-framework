#!/usr/bin/env bash
# link.sh 회귀 — 임시 HOME 에 코어·오버레이를 연결한 뒤 두 저장소를 개명(옛 이름은 호환 symlink)하고 다시 연결한다.
# 실행: bash hooks/test/link-test.sh [검사할 link.sh 경로]
# 2026-09-26 claude-config → holeman-harness 개명: 코어 안 오버레이 링크가 옛 경로를 가리키면 link.sh 가 「충돌」로 중단했다.
set -u
unset $(git rev-parse --local-env-vars)   # git 훅 안에서 불려도 GIT_DIR 등을 물려받아 바깥 저장소를 치지 않게
unset HOLEMAN_HARNESS_PRIVATE CLAUDE_CONFIG_PRIVATE HOLEMAN_HARNESS_LAYERS CLAUDE_CONFIG_LAYERS
LINK="${1:-$(cd "$(dirname "$0")/../.." && pwd)/link.sh}"
T="$(cd "$(mktemp -d)" && pwd -P)"; trap 'rm -rf "$T"' EXIT   # macOS 의 /var → /private/var 를 풀어 둔다
export HOME="$T/home"; mkdir -p "$HOME"
OLD="$T/p/claude-config"; OLDP="$T/p/claude-config-private"
NEW="$T/p/holeman-harness"; NEWP="$T/p/holeman-harness-private"
mkdir -p "$OLD/skills/core-skill" "$OLDP/s2w/skills/foo" "$OLDP/personal/rules"
cp "$LINK" "$OLD/link.sh"; echo core > "$OLD/CLAUDE.md"; echo s > "$OLD/skills/core-skill/SKILL.md"
echo foo > "$OLDP/s2w/skills/foo/SKILL.md"; echo rule > "$OLDP/personal/rules/personal.md"
git init -q "$OLD"
# 옛 이름으로 한 번 연결한 상태를 만든다 — 기본 private 경로는 코드 버전마다 다르므로 옛 이름을 명시한다
CLAUDE_CONFIG_PRIVATE="$OLDP" bash "$OLD/link.sh" >/dev/null 2>&1 || { echo "  ❌ 준비: 옛 이름 첫 연결 실패"; exit 1; }

mv "$OLD" "$NEW"; ln -s holeman-harness "$OLD"; mv "$OLDP" "$NEWP"; ln -s holeman-harness-private "$OLDP"

pass=0; fail=0
eq() {  # $1=설명 $2=실제 $3=기대
  if [ "$2" = "$3" ]; then echo "  ✅ $1"; pass=$((pass+1)); else echo "  ❌ $1 — 실제 '$2' · 기대 '$3'"; fail=$((fail+1)); fi
}

out="$(bash "$NEW/link.sh" 2>&1)"; rc=$?
eq "개명 뒤 새 경로에서 link.sh 가 중단 없이 끝난다" "$rc" 0
eq "코어 안 오버레이 링크가 새 private 경로를 가리킨다" "$(readlink "$NEW/skills/foo")" "$NEWP/s2w/skills/foo"
eq "~/.claude 코어 링크가 새 경로를 가리킨다" "$(readlink "$HOME/.claude/CLAUDE.md")" "$NEW/CLAUDE.md"
eq "rules 링크가 새 private 경로를 가리킨다" "$(readlink "$HOME/.claude/rules/personal.md")" "$NEWP/personal/rules/personal.md"

bash "$OLD/link.sh" >/dev/null 2>&1; rc=$?
eq "옛 이름(호환 symlink) 경로로 실행해도 끝난다" "$rc" 0
eq "옛 경로로 실행해도 실제 경로를 건다" "$(readlink "$HOME/.claude/CLAUDE.md")" "$NEW/CLAUDE.md"

# 진짜 충돌(다른 실체를 가리키는 링크)은 여전히 중단해야 한다
mkdir -p "$T/elsewhere"; rm "$NEW/skills/foo"; ln -s "$T/elsewhere" "$NEW/skills/foo"
bash "$NEW/link.sh" >/dev/null 2>&1; rc=$?
[ $rc != 0 ] && { echo "  ✅ 다른 실체를 가리키는 링크는 여전히 충돌로 중단"; pass=$((pass+1)); } || { echo "  ❌ 진짜 충돌인데 rc=0"; fail=$((fail+1)); }

# ── settings.json 층 병합 ── 2026-09-27: 단일 파일이라 코어에 통째로 두다 회사 IP·사내 마켓플레이스가 코어 이력에 남았다.
# 코어 settings.json + 층의 settings.fragment.json 을 합쳐 ~/.claude/settings.json 을 **생성**한다(심볼릭 링크 아님).
S="$T/s"; export HOME="$S/home"; mkdir -p "$HOME/.claude" "$S/core" "$S/priv/acme" "$S/priv/personal"
cp "$LINK" "$S/core/link.sh"; git init -q "$S/core"
cat > "$S/core/settings.json" <<'JSON'
{"permissions":{"allow":["Bash(ls:*)","Bash(cat:*)"]},"hooks":{"Stop":[{"hooks":[{"type":"command","command":"core-stop"}]}]},
 "enabledPlugins":{"core-plugin@official":true},"theme":"dark"}
JSON
cat > "$S/priv/acme/settings.fragment.json" <<'JSON'
{"permissions":{"allow":["Bash(cat:*)","Bash(ssh someone@acme-host:*)"]},"enabledPlugins":{"acme-plugin@acme-market":true},
 "extraKnownMarketplaces":{"acme-market":{"source":{"source":"git","url":"https://git.example.invalid/m.git"}}},
 "hooks":{"Stop":[{"hooks":[{"type":"command","command":"acme-stop"}]}]}}
JSON
echo '{"theme":"light"}' > "$S/priv/personal/settings.fragment.json"
ln -s "$S/core/settings.json" "$HOME/.claude/settings.json"   # 옛 방식: 코어로의 심볼릭 링크
run_link() { HOLEMAN_HARNESS_PRIVATE="$S/priv" HOLEMAN_HARNESS_LAYERS="acme personal" bash "$S/core/link.sh" "$@" 2>&1; }
G="$HOME/.claude/settings.json"

out="$(run_link --dry-run)"; rc=$?
eq "dry-run 은 끝나고" "$rc" 0
eq "dry-run 은 옛 링크를 건드리지 않는다" "$(readlink "$G")" "$S/core/settings.json"

out="$(run_link)"; rc=$?
eq "층 병합 link.sh 가 끝난다" "$rc" 0
eq "~/.claude/settings.json 은 심볼릭 링크가 아닌 생성 파일" "$([ -f "$G" ] && [ ! -L "$G" ] && echo file)" file
eq "배열은 합집합(순서 유지·중복 없음)" "$(jq -c .permissions.allow "$G" 2>/dev/null)" '["Bash(ls:*)","Bash(cat:*)","Bash(ssh someone@acme-host:*)"]'
eq "객체는 깊은 병합" "$(jq -c .enabledPlugins "$G" 2>/dev/null)" '{"core-plugin@official":true,"acme-plugin@acme-market":true}'
eq "층만 가진 키도 들어온다" "$(jq -r '.extraKnownMarketplaces["acme-market"].source.url' "$G" 2>/dev/null)" "https://git.example.invalid/m.git"
eq "훅 배열도 합집합" "$(jq -c '[.hooks.Stop[].hooks[].command]' "$G" 2>/dev/null)" '["core-stop","acme-stop"]'
eq "스칼라는 뒤 층(LAYERS 순서)이 이긴다" "$(jq -r .theme "$G" 2>/dev/null)" light
eq "코어 settings.json 은 그대로" "$(jq -r .theme "$S/core/settings.json")" dark

out="$(run_link)"; rc=$?
eq "다시 돌려도 끝난다(멱등)" "$rc" 0

# 생성본을 손으로 고쳤으면(/config·플러그인 토글 등) 덮어 잃지 않게 중단한다
jq '.theme="solarized"' "$G" > "$S/tmp.json" && cat "$S/tmp.json" > "$G"
out="$(run_link)"; rc=$?
[ $rc != 0 ] && { echo "  ✅ 생성본이 손으로 바뀌었으면 중단"; pass=$((pass+1)); } || { echo "  ❌ 손 수정본인데 rc=0"; fail=$((fail+1)); }
eq "중단 시 손 수정본은 보존" "$(jq -r .theme "$G" 2>/dev/null)" solarized

# 층이 없으면(팀원 머신) 코어 그대로
rm -f "$G" "$HOME/.claude/.settings.generated.json"
HOLEMAN_HARNESS_PRIVATE="$S/none" bash "$S/core/link.sh" >/dev/null 2>&1; rc=$?
eq "층 없음: 끝난다" "$rc" 0
eq "층 없음: 코어 내용과 같다" "$(jq -S -c . "$G" 2>/dev/null)" "$(jq -S -c . "$S/core/settings.json")"

echo; echo "결과: 통과 $pass · 실패 $fail"
[ $fail = 0 ]
