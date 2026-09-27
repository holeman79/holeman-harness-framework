#!/bin/bash
# PreToolUse(Bash) 가드 — 폰 앱 데이터를 지울 수 있는 명령을 기계적으로 차단.
# 배경: 2026-07-10 `flutter install`이 구버전을 언인스톨하며 오늘의 호구
# 로컬 데이터(모임·멤버·기록)를 날림. 같은 사고 2회째 → 메모리가 아니라
# 훅으로 차단한다. exit 2 = 해당 도구 호출 차단 + stderr 를 Claude 에게 전달.
input=$(cat)
cmd=$(printf '%s' "$input" | python3 -c "import sys,json; print(json.load(sys.stdin).get('tool_input',{}).get('command',''))" 2>/dev/null) || exit 0

block() { echo "$1" >&2; exit 2; }

case "$cmd" in
  *"flutter install"*)
    block "차단됨(데이터 보호 훅): 'flutter install'은 APK가 다르면 말없이 구버전을 언인스톨해 shared_preferences(모임·멤버·기록)를 삭제한다(2026-07-10 실제 사고). 대신 'flutter build apk' 후 'adb install -r <apk>' 또는 'flutter run -d <device>'를 쓸 것." ;;
esac

if printf '%s' "$cmd" | grep -Eq '(^|[^[:alnum:]])adb .*uninstall|pm[[:space:]]+uninstall|pm[[:space:]]+clear'; then
  block "차단됨(데이터 보호 훅): uninstall/pm clear는 앱 로컬 데이터를 영구 삭제한다. 정말 필요하면 사용자에게 직접 실행을 요청할 것."
fi

exit 0
