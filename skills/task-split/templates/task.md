---
id: "NNN"                 # 파일명 접두사와 일치 (3자리, gap 없이)
title: <태스크 제목>
status: todo              # todo | in_progress | done | needs_human
                          #   in_progress·done 은 /tdd-pipeline 이 기록한다. needs_human 은 검증 FAIL 캡 소진 때만.
depends_on: []            # 선행 task id (자기보다 작은 번호만). 둘 이상이면 한 스택 사슬 위에 있어야 한다
applies_skills: []        # 조건부 코딩 스킬만 — domain-driven-design · redis-expert · rest-docs-writing …
                          #   항상 읽는 code-impl · clean-code · clean-architecture · db-access · kotest-writing 은 적지 않는다
branch: ""                # /tdd-pipeline 이 착수 시 기록
---

# NNN — <태스크 제목>

## 목표

<이 task 가 끝나면 무엇이 가능해지는지 한 문장>

## 범위

**In**
- <이 task 에서 구현하는 것>

**Out**
- <다루지 않는 것 — 어느 task 가 맡는지 번호로>

## 변경 대상 파일

| 파일 / 모듈 | 변경 유형 | 설명 |
|---|---|---|
| `<path>` | 신규 / 수정 | <무엇을> |

## 테스트 요구사항

- <정상 / 경계 / 실패 시나리오>

## 완료 조건

> 비울 수 없다. `verifier` 가 항목마다 `파일:라인` 증거로 PASS/FAIL 을 판정한다 — **코드를 읽어 판정할 수 있는 문장**으로 쓴다.

- [ ] <관측 가능한 수용 기준>

## 미결 사항

<없으면 "없음">
