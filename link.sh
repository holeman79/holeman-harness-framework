#!/usr/bin/env bash
# holeman-harness 저장소의 항목들을 ~/.claude/ 에 symlink로 연결한다.
#
#   팀원 셋업:  git clone <repo> && cd holeman-harness && ./link.sh          (공용 코어만)
#   본인 셋업:  holeman-harness-private 을 옆에 clone 한 뒤 ./link.sh        (코어 + 오버레이 층)
#   미리보기:   ./link.sh --dry-run                                         (아무것도 바꾸지 않는다)
#
# 층(layer) — README 「층 구조」:
#   코어       이 저장소. 누구에게 줘도 되는 것만.
#   오버레이   $HOLEMAN_HARNESS_PRIVATE (기본: 이 저장소 옆 ../holeman-harness-private · 옛 이름 CLAUDE_CONFIG_PRIVATE 도 읽는다) 의
#              $HOLEMAN_HARNESS_LAYERS (기본: "s2w personal") 디렉토리들. 없으면 조용히 건너뛴다.
#   오버레이의 skills/·agents/·commands/·hooks/ 항목은 **코어 디렉토리 안에 개별 symlink** 로 끼우고
#   `.git/info/exclude` 에 적어 코어 커밋에 섞이지 않게 한다. rules/*.md 는 ~/.claude/rules/ 에 건다.
#   settings.json 만은 링크가 아니라 **생성**한다 — 코어 settings.json + 층의 settings.fragment.json 을 jq 로 합친다
#   (객체는 깊은 병합, 배열은 합집합, 스칼라는 뒤 층이 이긴다). 단일 파일이라 층으로 못 나눠 회사 IP·사내 마켓플레이스가
#   코어에 섞였던 것(2026-09-27)을 막는다. 생성본을 손으로 고쳤으면 덮지 않고 중단한다.
#
# 이미 존재하는 실파일/디렉토리는 ~/.claude/pre-link-backup-<timestamp>/ 로 대피시킨다.
set -euo pipefail

DRY=0
[ "${1:-}" = "--dry-run" ] && DRY=1

# 실제 경로(pwd -P) — 옛 이름의 호환 symlink 경로로 실행해도 링크에 옛 경로가 박히지 않게 (2026-09-26 claude-config → holeman-harness 개명).
REPO_DIR="$(cd "$(dirname "$0")" && pwd -P)"
CLAUDE_DIR="$HOME/.claude"
BACKUP_DIR="$CLAUDE_DIR/pre-link-backup-$(date +%Y%m%d-%H%M%S)"
PRIVATE_DIR="${HOLEMAN_HARNESS_PRIVATE:-${CLAUDE_CONFIG_PRIVATE:-$REPO_DIR/../holeman-harness-private}}"
LAYERS="${HOLEMAN_HARNESS_LAYERS:-${CLAUDE_CONFIG_LAYERS:-s2w personal}}"
OVERLAY_KINDS="skills agents commands hooks"

run() {
  if [ "$DRY" = 1 ]; then echo "  [dry-run] $*"; else "$@"; fi
}

ITEMS=(
  skills
  agents
  commands
  codex
  # ⚠ settings.json 이 `~/.claude/hooks/*.py` 를 경로로 부른다 — 링크가 깨지면 에러가 아니라
  #   **가드가 조용히 사라진다.** link.sh 를 돌린 뒤에는 훅이 실제로 발화하는지 확인할 것.
  hooks
  CLAUDE.md
  # settings.json 은 여기 없다 — 아래 「3. settings.json 생성」이 코어 + 층 조각을 합쳐 만든다.
  keybindings.json
  cmux-status.sh
  cmux-tab-status.sh
  guard-destructive-install.sh
  statusline-command.sh
  cb-functions.sh
)

run mkdir -p "$CLAUDE_DIR"

# ── 1. 코어 ──────────────────────────────────────────────────────────────
for item in "${ITEMS[@]}"; do
  src="$REPO_DIR/$item"
  dst="$CLAUDE_DIR/$item"

  if [ ! -e "$src" ]; then
    echo "skip (repo에 없음): $item"
    continue
  fi

  if [ -L "$dst" ]; then
    run rm "$dst"
  elif [ -e "$dst" ]; then
    run mkdir -p "$BACKUP_DIR"
    run mv "$dst" "$BACKUP_DIR/$item"
    echo "backup: $item -> $BACKUP_DIR/"
  fi

  run ln -sn "$src" "$dst"
  echo "link:   ~/.claude/$item -> $src"
done

# ── 2. 오버레이 층 ────────────────────────────────────────────────────────
EXCLUDE_FILE="$(git -C "$REPO_DIR" rev-parse --git-path info/exclude)"
case "$EXCLUDE_FILE" in /*) ;; *) EXCLUDE_FILE="$REPO_DIR/$EXCLUDE_FILE" ;; esac

exclude_add() {  # $1 = 코어 루트 기준 상대경로
  local line="/$1"
  if [ -f "$EXCLUDE_FILE" ] && grep -qxF "$line" "$EXCLUDE_FILE"; then return; fi
  if [ "$DRY" = 1 ]; then echo "  [dry-run] exclude += $line"; return; fi
  mkdir -p "$(dirname "$EXCLUDE_FILE")"
  echo "$line" >> "$EXCLUDE_FILE"
}

# 오버레이 디렉토리 $1 의 항목을 코어 디렉토리 $2 에 끼운다. 같은 이름의 실디렉토리가 코어에 있으면 안으로 내려간다.
# 같은 이름의 실파일이 코어에 있으면 **덮지 않고 중단** — 코어와 층이 같은 자산을 둘 다 가지면 어느 쪽이 진짜인지 모른다.
overlay_into() {
  local src_dir="$1" dst_dir="$2" entry name src dst rel
  for src in "$src_dir"/* "$src_dir"/.[!.]*; do
    [ -e "$src" ] || continue
    name="$(basename "$src")"
    case "$name" in __pycache__|.DS_Store) continue ;; esac
    dst="$dst_dir/$name"
    rel="${dst#"$REPO_DIR"/}"
    if [ -d "$src" ] && [ -d "$dst" ] && [ ! -L "$dst" ]; then
      overlay_into "$src" "$dst"
    elif [ -L "$dst" ]; then
      if [ "$(readlink "$dst")" != "$src" ]; then
        # 저장소를 옮기거나 개명해 옛 경로가 호환 symlink 로 남은 경우 — 같은 실체면 새 경로로 다시 건다.
        if [ "$(realpath "$dst" 2>/dev/null)" = "$(realpath "$src")" ]; then
          run ln -sfn "$src" "$dst"; echo "relink: $rel -> $src"
        else
          echo "✖ 충돌: $rel 은 이미 다른 곳($(readlink "$dst"))을 가리키는 symlink 다 — 중단" >&2; exit 1
        fi
      fi
      exclude_add "$rel"
    elif [ -e "$dst" ]; then
      echo "✖ 충돌: $rel 이 코어에 실파일로 있다 — 오버레이 $src 와 겹친다. 한쪽으로 합친 뒤 다시 실행 — 중단" >&2; exit 1
    else
      run ln -sn "$src" "$dst"
      exclude_add "$rel"
      echo "overlay: $rel -> $src"
    fi
  done
}

# 이전 실행이 끼운 오버레이 링크 중 원본이 사라진 것(층에서 삭제·이동됨)은 치운다.
prune_stale() {
  local kind link
  for kind in $OVERLAY_KINDS; do
    [ -d "$REPO_DIR/$kind" ] || continue
    while IFS= read -r link; do
      [ -e "$link" ] && continue
      case "$(readlink "$link")" in
        "$PRIVATE_DIR"/*|*/holeman-harness-private/*|*/claude-config-private/*) run rm "$link"; echo "prune:  ${link#"$REPO_DIR"/} (원본 없음)" ;;
      esac
    done < <(find "$REPO_DIR/$kind" -type l)
  done
}

# 링크 자리에 실파일·실디렉토리가 있으면: 원본과 내용이 같을 때만 백업으로 치우고 링크한다.
# 다르면 **중단** — 이 머신에만 있는 메모리·권한을 덮어 잃지 않게. 먼저 층으로 옮겨 합친 뒤 다시 실행.
link_state() {  # $1=원본(층) $2=링크 자리 $3=표시 이름
  local src="$1" dst="$2" label="$3"
  [ -e "$src" ] || return 0
  if [ -L "$dst" ]; then
    [ "$(readlink "$dst")" = "$src" ] && return 0
    run rm "$dst"
  elif [ -e "$dst" ]; then
    if ! diff -rq "$dst" "$src" >/dev/null 2>&1; then
      echo "✖ $label: $dst 가 층 원본($src)과 내용이 다르다 — 덮지 않고 중단. 차이를 층으로 합친 뒤 다시 실행" >&2; exit 1
    fi
    run mkdir -p "$BACKUP_DIR/state"
    run mv "$dst" "$BACKUP_DIR/state/$(printf '%s' "$label" | tr '/ ' '__')"
    echo "backup: $label -> $BACKUP_DIR/state/"
  fi
  run mkdir -p "$(dirname "$dst")"
  run ln -sn "$src" "$dst"
  echo "state:  $label -> $src"
}

# 개인 층의 머신 상태 — 메모리(Claude Code 는 프로젝트 절대경로를 이름에 넣어 저장한다 → $HOME 으로 이 머신의 이름을 계산),
# 에이전트 메모리, $HOME 프로젝트 로컬 권한(settings.local.json — 전역 아님, $HOME 에서 연 세션에만 적용된다).
link_personal_state() {
  local pdir="$1" name rel enc
  [ -d "$pdir" ] || return 0
  if [ -f "$pdir/memory/map.tsv" ]; then
    while IFS=$'\t' read -r name rel; do
      case "$name" in ''|'#'*) continue ;; esac
      enc="$(printf '%s' "$HOME/$rel" | sed 's/[^A-Za-z0-9-]/-/g')"
      link_state "$pdir/memory/$name" "$CLAUDE_DIR/projects/$enc/memory" "memory/$name"
    done < "$pdir/memory/map.tsv"
  fi
  link_state "$pdir/agent-memory" "$CLAUDE_DIR/agent-memory" "agent-memory"
  link_state "$pdir/settings.local.json" "$CLAUDE_DIR/settings.local.json" "settings.local.json"
}

if [ -d "$PRIVATE_DIR" ]; then
  PRIVATE_DIR="$(cd "$PRIVATE_DIR" && pwd -P)"
  prune_stale
  for layer in $LAYERS; do
    ldir="$PRIVATE_DIR/$layer"
    [ -d "$ldir" ] || { echo "skip (층 없음): $layer"; continue; }
    for kind in $OVERLAY_KINDS; do
      [ -d "$ldir/$kind" ] && overlay_into "$ldir/$kind" "$REPO_DIR/$kind"
    done
    if [ -d "$ldir/rules" ]; then
      run mkdir -p "$CLAUDE_DIR/rules"
      for src in "$ldir"/rules/*.md; do
        [ -e "$src" ] || continue
        dst="$CLAUDE_DIR/rules/$(basename "$src")"
        if [ -e "$dst" ] && [ ! -L "$dst" ]; then
          echo "✖ 충돌: ~/.claude/rules/$(basename "$src") 가 실파일이다 — 중단" >&2; exit 1
        fi
        run ln -sfn "$src" "$dst"
        echo "rules:  ~/.claude/rules/$(basename "$src") -> $src"
      done
    fi
  done
  link_personal_state "$PRIVATE_DIR/personal"
else
  echo "overlay: 없음 ($PRIVATE_DIR) — 공용 코어만 연결했다"
fi

# ── 3. settings.json 생성 ─────────────────────────────────────────────────
# 생성본 옆에 마지막 생성 내용(.settings.generated.json)을 둔다 — 둘이 다르면 누가 생성본을 고친 것이다
# (/config·플러그인 토글·update-config 는 ~/.claude/settings.json 에 직접 쓴다). 덮으면 그 수정이 사라지므로 중단한다.
SETTINGS_MERGE='
def m($a; $b):
  if ($a|type) == "object" and ($b|type) == "object" then
    reduce ($b|keys_unsorted[]) as $k ($a; .[$k] = (if has($k) then m(.[$k]; $b[$k]) else $b[$k] end))
  elif ($a|type) == "array" and ($b|type) == "array" then
    reduce $b[] as $x ($a; if any(.[]; . == $x) then . else . + [$x] end)
  else $b end;
reduce .[1:][] as $f (.[0]; m(.; $f))'

generate_settings() {
  local core="$REPO_DIR/settings.json" dst="$CLAUDE_DIR/settings.json" snap="$CLAUDE_DIR/.settings.generated.json"
  local parts=("$core") layer frag merged
  [ -f "$core" ] || { echo "skip (repo에 없음): settings.json"; return 0; }
  if [ -d "$PRIVATE_DIR" ]; then
    for layer in $LAYERS; do
      frag="$PRIVATE_DIR/$layer/settings.fragment.json"
      [ -f "$frag" ] && parts+=("$frag")
    done
  fi
  merged="$(jq -s "$SETTINGS_MERGE" "${parts[@]}")"   # 조각이 깨진 JSON 이면 여기서 set -e 로 멈춘다 — 반쯤 쓴 파일을 남기지 않는다
  if [ -L "$dst" ]; then
    run rm "$dst"                                      # 옛 방식(코어로의 심볼릭 링크)
  elif [ -f "$dst" ]; then
    if [ -f "$snap" ]; then
      if ! cmp -s "$dst" "$snap"; then
        echo "✖ settings.json: ~/.claude/settings.json 이 마지막 생성본과 다르다 — 누가 직접 고쳤다. 덮지 않고 중단." >&2
        echo "  차이(diff $snap $dst)를 코어 settings.json 이나 층 settings.fragment.json 으로 옮긴 뒤 다시 실행" >&2
        exit 1
      fi
    elif [ "$(jq -S -c . "$dst" 2>/dev/null)" != "$(printf '%s' "$merged" | jq -S -c .)" ]; then
      run mkdir -p "$BACKUP_DIR"
      run mv "$dst" "$BACKUP_DIR/settings.json"
      echo "backup: settings.json -> $BACKUP_DIR/ (생성 기록 없는 실파일)"
    fi
  fi
  if [ "$DRY" = 1 ]; then
    echo "  [dry-run] generate ~/.claude/settings.json <- ${parts[*]}"
    return 0
  fi
  printf '%s\n' "$merged" > "$dst"
  cp "$dst" "$snap"
  echo "gen:    ~/.claude/settings.json <- ${parts[*]}"
}
generate_settings

# ── 4. git 훅 ────────────────────────────────────────────────────────────
# 레포 git 훅(pre-commit: CLAUDE.md 200줄 한도)을 클론에 건다 — .git/hooks 는 버전 관리가 안 되므로 경로로 가리킨다.
run git -C "$REPO_DIR" config core.hooksPath git-hooks
echo "git:    core.hooksPath=git-hooks (pre-commit: master 직접 커밋·CLAUDE.md 한도·짝 테스트·식별자)"

echo
[ "$DRY" = 1 ] && echo "dry-run — 아무것도 바꾸지 않았다." || echo "완료. 백업이 생겼다면: $BACKUP_DIR"
