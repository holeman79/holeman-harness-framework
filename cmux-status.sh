#!/usr/bin/env bash
# cmux-status.sh — Claude 에이전트 상태에 따라 현재 cmux 워크스페이스 색을 입힌다.
# 사용: cmux-status.sh <working|waiting|idle>
# cmux 터미널 밖(일반 셸/CI 등)에서는 아무것도 하지 않는다.

# CMUX_WORKSPACE_ID 는 cmux 터미널에서만 자동 주입됨 → 없으면 no-op
[ -n "$CMUX_WORKSPACE_ID" ] || exit 0

# 번들 CLI 절대경로 우선(가장 안정적), 없으면 PATH 상의 cmux
cmux_bin="${CMUX_BUNDLED_CLI_PATH:-cmux}"
command -v "$cmux_bin" >/dev/null 2>&1 || exit 0

case "$1" in
  working) color="Amber"    ;;  # 작업 중
  waiting) color="Green"    ;;  # 대기 중 (사용자 차례)
  idle)    color="Charcoal" ;;  # 유휴 (원래 기본색)
  *)       exit 0 ;;
esac

# 타깃 워크스페이스 결정.
# 주의: CMUX_WORKSPACE_ID 는 세션 '시작 시점'에 박힌 값이라, 탭을 다른 워크스페이스로
# 옮기면 옛 워크스페이스를 가리킨 채 stale 해진다. 이동에도 UUID가 불변인 surface 를
# tree 에서 역추적해 '현재' 속한 워크스페이스를 구하고, 실패 시 env 값으로 폴백한다.
# (current-workspace 는 'window의 선택된 워크스페이스'라 선택 기준 → 사용 불가)
target="$CMUX_WORKSPACE_ID"
sid="${CMUX_SURFACE_ID:-$CMUX_PANEL_ID}"
if [ -n "$sid" ]; then
  ws=$(CMUX_QUIET=1 "$cmux_bin" tree --all --id-format both 2>/dev/null | awk -v sid="$sid" '
    / workspace workspace:/ { for (i = 1; i <= NF; i++) if ($i ~ /^workspace:[0-9]+$/) ws = $(i + 1) }
    index($0, sid) { print ws; exit }
  ')
  [ -n "$ws" ] && target="$ws"
fi

"$cmux_bin" workspace-action --action set-color --color "$color" --workspace "$target" >/dev/null 2>&1 || true
