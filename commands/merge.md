현재 브랜치의 PR을 merge하고 정리한 뒤, 지정한 브랜치로 돌아가줘.

돌아갈 브랜치: $ARGUMENTS

돌아갈 브랜치가 비어있으면 기본값으로 develop 브랜치를 사용한다.

## 1단계: PR merge
1. 현재 브랜치에 열린 PR이 있는지 gh pr view로 확인
2. PR이 이미 merged 상태이거나 closed 상태이면 이 단계를 건너뛰고 2단계로 진행
3. PR이 없으면 이 단계를 건너뛰고 2단계로 진행
4. PR이 open 상태이면 **머지 전에 base 와 합친 상태로 저장소 회귀 테스트 전체를 돌린다** — PR 이 CLEAN(충돌 없음)이어도 그 PR 이 안 돌린 옛 테스트가 깨질 수 있다. 임시 worktree 에 base 를 체크아웃하고 `git merge --no-commit <PR 브랜치>` 한 뒤 테스트(예: holeman-harness 는 `hooks/test/*.sh` + `python3 -m unittest`)를 실행. 하나라도 실패하면 머지하지 않고 보고한다. **테스트한 base sha 를 기록해 둔다.**
5. 통과하면 **머지 버튼 직전에 `git fetch` 로 base sha 를 다시 확인한다** — 테스트한 sha 와 다르면(다른 세션이 그 사이 base 에 머지함) 새 base 로 4번을 다시 돈다. 같을 때만 gh pr merge로 merge (--merge 옵션 사용). GitHub 이 아닌 저장소는 회사 층 관례(머지 방식·API)를 따른다
   - 2026-09-27: 4번 테스트(3분) 사이 다른 세션이 base 에 다른 PR 을 머지해, 테스트하지 않은 조합으로 머지됐다(사후 전체 빌드 GREEN 으로 확인)

## 2단계: 브랜치 이동
1. 현재 브랜치 이름을 기억해둘 것 (3단계에서 삭제용)
2. 지정한 브랜치(또는 develop)로 checkout
3. git pull로 최신화

## 3단계: 작업 브랜치 삭제
1. merge된 작업 브랜치를 로컬에서 삭제 (git branch -d)
2. 리모트에서도 삭제 (git push origin --delete), 이미 삭제되었으면 무시

## 4단계: api-todo 업데이트
1. docs/api-todo.md 파일이 존재하면 수행
2. merge된 PR에 포함된 API가 api-todo.md에 TODO로 남아있으면 완료된 API 테이블로 이동
3. 해당 도메인 섹션의 TODO가 모두 완료되면 도메인 헤더는 남기고 `> 작업할 내용 없음`으로 표시
4. 변경사항이 있으면 커밋

## 주의사항
- 1단계 4번의 합친 상태 테스트는 생략하지 않는다 — 2026-09-24 충돌 없는 PR(#17)을 그대로 머지했다가 그 PR 이 안 돌린 짝 테스트 2건이 master 에서 깨졌다
- merge 실패 시 원인을 알려주고 작업 중단
- 브랜치 삭제 전에 현재 브랜치가 아닌지 확인 (이미 checkout한 후여야 함)
