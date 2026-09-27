# Claude session bookmarks — POSIX sh 호환 (함수명은 underscore, 명령어는 하이픈 wrapper)
# PATH 실행파일(~/.local/bin/cb*)이 이 파일을 source 후 cb_* 함수 호출.
CLAUDE_BOOKMARKS="$HOME/.claude/session-bookmarks.txt"

# 현재 Claude 세션의 작업 디렉토리 (claude 를 띄운 원래 디렉토리)
#   1) cmux: CMUX_AGENT_LAUNCH_CWD   2) 부모 claude: lsof   3) fallback PWD
_cb_base_dir() {
  base="${CMUX_AGENT_LAUNCH_CWD:-}"
  if [ -z "$base" ] && ps -o comm= -p "$PPID" 2>/dev/null | grep -q claude; then
    base=$(lsof -a -p "$PPID" -d cwd -Fn 2>/dev/null | sed -n 's/^n//p' | head -1)
  fi
  [ -z "$base" ] && base="$PWD"
  echo "$base"
}

cb_save() {
  name="$1"
  [ -z "$name" ] && { echo "usage: cb-save <name>"; return 1; }
  base=$(_cb_base_dir)
  proj_dir="$HOME/.claude/projects/$(echo "$base" | sed 's|/|-|g')"
  uuid=$(ls -t "$proj_dir"/*.jsonl 2>/dev/null | head -1 | xargs -n1 basename 2>/dev/null | sed 's/\.jsonl$//')
  [ -z "$uuid" ] && { echo "no session in $base"; return 1; }
  touch "$CLAUDE_BOOKMARKS"
  grep -v "^$name	" "$CLAUDE_BOOKMARKS" > "$CLAUDE_BOOKMARKS.tmp" 2>/dev/null
  printf "%s\t%s\t%s\n" "$name" "$uuid" "$base" >> "$CLAUDE_BOOKMARKS.tmp"
  mv "$CLAUDE_BOOKMARKS.tmp" "$CLAUDE_BOOKMARKS"
  echo "saved: $name → $uuid  ($base)"
}

cb_resume() {
  name="$1"
  [ -z "$name" ] && { cb_list; return 0; }
  line=$(awk -F'\t' -v n="$name" '$1==n {print; exit}' "$CLAUDE_BOOKMARKS" 2>/dev/null)
  [ -z "$line" ] && { echo "bookmark not found: $name"; cb_list; return 1; }
  uuid=$(echo "$line" | awk -F'\t' '{print $2}')
  dir=$(echo "$line" | awk -F'\t' '{print $3}')
  # 일회용: 재개 직전에 북마크 제거
  grep -v "^$name	" "$CLAUDE_BOOKMARKS" > "$CLAUDE_BOOKMARKS.tmp" 2>/dev/null
  mv "$CLAUDE_BOOKMARKS.tmp" "$CLAUDE_BOOKMARKS"
  cd "$dir" && exec claude --resume "$uuid"
}

cb_list() {
  [ ! -s "$CLAUDE_BOOKMARKS" ] && { echo "no bookmarks"; return 0; }
  printf "%-30s  %-38s  %s\n" "NAME" "UUID" "DIR"
  awk -F'\t' '{printf "%-30s  %-38s  %s\n", $1, $2, $3}' "$CLAUDE_BOOKMARKS"
}

cb_help() {
  cat <<EOF
Claude session bookmarks (전역 — PATH 실행파일, rc 파일 불필요)

  cb-save <name>   현재 Claude 세션에 이름 붙임 (claude 시작 디렉토리 자동 감지)
  cb <name>        북마크된 세션 재개 (cd + claude --resume 자동)
  cb               (인자 없음) 북마크 목록 표시
  cb-list          북마크 목록
  cb-help          이 도움말

저장 위치: $CLAUDE_BOOKMARKS
EOF
}
