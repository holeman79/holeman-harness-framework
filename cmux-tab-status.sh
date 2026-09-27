#!/usr/bin/env bash
# cmux-tab-status.sh — Claude 상태를 **탭 제목 앞 글리프**로 보여준다.
# 사용: cmux-tab-status.sh <turn-start|working|waiting|choice|done>
#   turn-start  턴 시작(UserPromptSubmit) — 🔴
#   working     도구 호출(PreToolUse)     — 🔴 (권한 승인 뒤 ⚡ 가 남지 않게 되돌린다)
#   waiting     권한 요청(Notification)   — ⚡
#   choice      선택지(PreToolUse:AskUserQuestion) — ❓ (읽고 골라야 하는 것 · 예/아니오인 권한과 구분)
#   done        턴 종료(Stop)             — ✅
#
# 왜 (2026-09-11 사용자): "가끔 작업하다보면 탭으로 멀티로 작업할 때가 있는데
#   탭별로 작업 중인지 완료인지 알 수가 없어."
#   워크스페이스 색(cmux-status.sh)은 워크스페이스 단위라, 한 워크스페이스에 탭이 14개면 구분이 안 된다.
#
# cmux 는 탭 제목을 스스로 관리할 때 이미 글리프를 붙인다(◐ ◑ 작업 중 · ✳ 대기).
# 그런데 사용자가 탭 이름을 **직접 지으면** 그 자동 갱신이 멈춘다 — 이 스크립트는 그 탭들만 채운다.
# cmux 에 탭 색·배지 기능은 없어서 지속적으로 쓸 수 있는 통로는 제목뿐이다(2026-09-11 CLI 실측).

[ -n "$CMUX_SURFACE_ID" ] || exit 0            # cmux 터미널 밖이면 no-op
cmux_bin="${CMUX_BUNDLED_CLI_PATH:-cmux}"
command -v "$cmux_bin" >/dev/null 2>&1 || exit 0

case "$1" in
  turn-start|working) glyph="🔴" ;;   # 작업 중
  waiting) glyph="⚡" ;;   # 사용자 차례 (권한 요청)
  choice)  glyph="❓" ;;   # 사용자 차례 (선택지)
  done)    glyph="✅" ;;   # 끝나서 대기
  *) exit 0 ;;
esac

state_dir="${TMPDIR:-/tmp}/claude-cmux-tab"
cache="$state_dir/${CMUX_SURFACE_ID}"
mkdir -p "$state_dir" 2>/dev/null || exit 0

# 우리가 붙이는 글리프를 벗겨 원래 이름을 되찾는다.
# ⚠ bash 의 [🔴⚡✅] 같은 문자클래스는 멀티바이트를 바이트 단위로 다뤄 어긋난다 — 반드시 따옴표 대안 목록으로 쓴다.
# "● " 는 옛 글리프(2026-09-11 오전)다 — 이미 붙은 탭이 남아 있을 수 있어 계속 벗겨 준다.
strip_ours() {
  case "$1" in
    "🔴 "*|"● "*|"⚡ "*|"❓ "*|"✅ "*) printf '%s' "${1#* }" ;;
    *)                  printf '%s' "$1" ;;
  esac
}

read_title_from_cmux() {
  CMUX_QUIET=1 "$cmux_bin" tree --all --id-format both 2>/dev/null \
    | grep -F "$CMUX_SURFACE_ID" \
    | sed -n 's/.*\[terminal\] "\([^"]*\)".*/\1/p' | head -1
}

# ⛔ 캐시는 **폴백일 뿐이다.** 매 이벤트에서 현재 제목을 읽어 캐시를 맞춘다.
# 왜 (2026-09-16 사용자 질책 · 실측 재현): 캐시를 턴 시작에만 갱신했더니,
#   턴 도중에 사용자가 탭 이름을 바꾸면 다음 이벤트(도구 호출·권한·종료)가
#   캐시의 **옛 이름**으로 덮어써 "바꿔도 조금 있으면 원래대로" 증상이 났다.
#   되돌려진 옛 이름이 다음 턴 시작에 다시 캐시돼 **영구 고착**까지 갔다.
#   비용 걱정은 근거가 틀렸다 — `cmux tree --all` 실측 34ms(5회 평균, 2026-09-16)다.
#   옛 주석의 "71ms" 는 낡은 값. 도구 호출마다 불러도 체감이 없으니 정확성을 택한다.
title=$(read_title_from_cmux)
if [ -n "$title" ]; then
  base=$(strip_ours "$title")
  # cmux 가 스스로 관리하는 제목이면 건드리지 않는다.
  #   ◐ ◑ ✳  = cmux/Claude 가 붙인 상태 글리프 (이미 상태가 보인다)
  #   … / ~   = 경로 자동 제목 (rename 하면 자동 갱신이 영구히 멈춘다)
  # ⚠ ◐(U+25D0) 와 ◑(U+25D1) 는 **다른 글자**다. 2026-09-11 판은 ◐ 만 막아
  #   cmux 가 실제로 쓰는 ◑ 제목("◑ Claude Code")을 가로채 얼려 버렸다 — 둘 다 막는다.
  case "$base" in
    "◐ "*|"◑ "*|"✳ "*|…*|/*|~*) printf -- '-SKIP-' > "$cache"; exit 0 ;;
  esac
  printf '%s' "$base" > "$cache"
else
  base=$(cat "$cache" 2>/dev/null)   # tree 응답이 없을 때만 캐시로 폴백
fi

[ "$base" = "-SKIP-" ] && exit 0
[ -n "$base" ] || exit 0

# 선택지(❓)가 권한(⚡)에 덮이지 않게 한다.
# 선택지가 뜰 때 Notification 이 같이 발화하는지는 이벤트 순서에 달렸고 버전에 따라 달라질 수 있다 —
# 순서를 알아내는 대신, **최근 10초 안에 choice 였으면 waiting 이 덮지 않는다**로 순서와 무관하게 만든다.
# 둘 다 "사용자 차례"지만, 권한은 예/아니오이고 선택지는 읽고 골라야 해서 들이는 시간이 다르다.
last="$state_dir/${CMUX_SURFACE_ID}.state"
now=$(date +%s)
if [ "$1" = "waiting" ] && [ -f "$last" ]; then
  read -r prev_state prev_at < "$last" 2>/dev/null
  if [ "$prev_state" = "choice" ] && [ $(( now - ${prev_at:-0} )) -lt 10 ]; then
    exit 0
  fi
fi
printf '%s %s' "$1" "$now" > "$last"

# ⛔ 실패를 `|| true` 로 삼키지 않는다 — 2026-09-16 조사에서 rename 실패가
#   흔적조차 안 남아 원인 추적이 한참 늦어졌다. 훅이 Claude 를 막으면 안 되므로
#   실패해도 exit 0 이되, 마지막 50줄만 남기는 로그에 사유를 적는다.
errlog="$state_dir/rename-errors.log"
if ! out=$("$cmux_bin" rename-tab --surface "$CMUX_SURFACE_ID" -- "$glyph $base" 2>&1); then
  printf '%s\t%s\t%s\t%s\n' "$(date +%FT%T)" "$CMUX_SURFACE_ID" "$glyph $base" "$out" >> "$errlog"
  tail -n 50 "$errlog" > "$errlog.tmp" 2>/dev/null && mv "$errlog.tmp" "$errlog"
fi
exit 0
