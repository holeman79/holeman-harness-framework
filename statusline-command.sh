#!/usr/bin/env bash
# Claude Code status line script
# Input: JSON via stdin

input=$(cat)

# 1. Model + context usage
model=$(echo "$input" | jq -r '.model.display_name // "Claude"')
used=$(echo "$input" | jq -r '.context_window.used_percentage // empty')
if [ -n "$used" ]; then
  ctx=$(printf "%.0f%%" "$used")
  # 30% = 사용자 상한(2026-09-06 "30% 넘으면 새 세션에서") — hooks/context-budget-guard.py 와 같은 값.
  # 20~29 노랑(곧 넘는다), 30+ 빨강 + 표식.
  u="${used%.*}"
  if   [ "$u" -ge 30 ]; then ctxtag=$(printf '\033[31m[ctx:%s ⛔새세션]\033[0m' "$ctx")
  elif [ "$u" -ge 20 ]; then ctxtag=$(printf '\033[33m[ctx:%s]\033[0m' "$ctx")
  else                       ctxtag="[ctx:${ctx}]"
  fi
  model_part="${model} ${ctxtag}"

  # 훅이 읽을 수 있게 창 크기·사용량을 세션별 파일로 남긴다 — 훅 stdin 엔 context_window 가 안 온다.
  # 분모(창 크기)를 여기서 넘겨야 화면의 % 와 훅의 판정이 같은 기준이 된다.
  sid=$(echo "$input" | jq -r '.session_id // empty')
  if [ -n "$sid" ]; then
    mkdir -p ~/.claude/ctx
    echo "$input" | jq -c --arg t "$(date +%s)" \
      '{session_id, used_percentage: .context_window.used_percentage, context_window_size: .context_window.context_window_size, total_input_tokens: .context_window.total_input_tokens, updated_at: ($t|tonumber)}' \
      > ~/.claude/ctx/"$sid".json 2>/dev/null
    find ~/.claude/ctx -name '*.json' -mtime +7 -delete 2>/dev/null   # 지난 세션 찌꺼기 정리
  fi
else
  model_part="${model}"
fi

# Current working directory (used only for git lookup; not displayed)
cwd=$(echo "$input" | jq -r '.workspace.current_dir // .cwd // ""')
[ -z "$cwd" ] && cwd="$PWD"

# 2. Rate-limit usage (Claude.ai Pro/Max only; present after first API response)
#    Shows "5h:24%(2h12m)" colored by usage: <50% green, <80% yellow, else red.
now=$(date +%s)

# fmt_reset <resets_at_epoch> -> "(2d21h)" / "(2h12m)" / "(45m)" / "" when unknown/past
fmt_reset() {
  local rst="$1" diff d h m
  [ -z "$rst" ] || [ "$rst" = "null" ] && { printf ''; return; }
  diff=$(( rst - now ))
  [ "$diff" -le 0 ] && { printf ''; return; }
  d=$(( diff / 86400 )); h=$(( (diff % 86400) / 3600 )); m=$(( (diff % 3600) / 60 ))
  if   [ "$d" -gt 0 ]; then printf '(%dd%02dh)' "$d" "$h"
  elif [ "$h" -gt 0 ]; then printf '(%dh%02dm)' "$h" "$m"
  else                      printf '(%dm)' "$m"
  fi
}

# color_pct <percentage> -> ANSI color escape for that usage level
color_pct() {
  local p="${1%.*}"
  if   [ "$p" -ge 80 ]; then printf '\033[31m'   # red
  elif [ "$p" -ge 50 ]; then printf '\033[33m'   # yellow
  else                       printf '\033[32m'   # green
  fi
}
RESET='\033[0m'

# seg <label> <pct> <resets_at> -> "label:24%(2h12m)" colored, or "" if pct empty
seg() {
  local label="$1" pct="$2" rst="$3"
  [ -z "$pct" ] && { printf ''; return; }
  printf '%b%s:%.0f%%%s%b' "$(color_pct "$pct")" "$label" "$pct" "$(fmt_reset "$rst")" "$RESET"
}

usage_part=""
five_h=$(echo "$input"   | jq -r '.rate_limits.five_hour.used_percentage // empty')
five_rs=$(echo "$input"  | jq -r '.rate_limits.five_hour.resets_at // empty')
seven_d=$(echo "$input"  | jq -r '.rate_limits.seven_day.used_percentage // empty')
seven_rs=$(echo "$input" | jq -r '.rate_limits.seven_day.resets_at // empty')
five_seg=$(seg "5h" "$five_h" "$five_rs")
seven_seg=$(seg "7d" "$seven_d" "$seven_rs")
[ -n "$five_seg" ]  && usage_part="$five_seg"
[ -n "$seven_seg" ] && usage_part="${usage_part:+$usage_part }$seven_seg"

# 3. Project name + git branch
#    Project is always shown (basename of workspace.project_dir), branch only inside a repo.
git_part=""
proj_dir=$(echo "$input" | jq -r '.workspace.project_dir // empty')
repo_name=$(echo "$input" | jq -r '.workspace.repo.name // empty')
proj_name=""
[ -n "$proj_dir" ] && proj_name=$(basename "$proj_dir")
[ -z "$proj_name" ] && proj_name="$repo_name"
[ -z "$proj_name" ] && [ -n "$cwd" ] && proj_name=$(basename "$cwd")

# branch --show-current works on unborn branches; fall back to short SHA when detached
branch=$(git -C "$cwd" --no-optional-locks branch --show-current 2>/dev/null)
if [ -z "$branch" ] && git -C "$cwd" --no-optional-locks rev-parse --git-dir >/dev/null 2>&1; then
  branch=$(git -C "$cwd" --no-optional-locks rev-parse --short HEAD 2>/dev/null)
  [ -n "$branch" ] && branch="@${branch}"   # detached HEAD -> @<sha>
fi

[ -n "$proj_name" ] && git_part=$(printf '\033[36m%s\033[0m' "$proj_name")
[ -n "$branch" ]    && git_part="${git_part:+$git_part }⎇ ${branch}"

# Assemble — model | usage(5h/7d) | git
line="${model_part}"
[ -n "$usage_part" ] && line="${line}  |  ${usage_part}"
[ -n "$git_part" ]   && line="${line}  |  ${git_part}"

printf "%s" "$line"
