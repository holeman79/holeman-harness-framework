# db-access — 사고 기록

규칙 본문(`../SKILL.md`)에는 규칙 문장만 둔다. 규칙이 생긴 사고·수치·인용·코드 형태는 여기에 쌓는다. 새 항목은 날짜와 함께 맨 아래에.

## §4 배경 — 빈 컬렉션 가드를 DAO 첫 줄에 두는 이유 (meet-again 선례)

- 호출부는 **열린 집합**이라 새 Finder·새 일급 컬렉션이 생길 때마다 같은 가드를 복제하게 된다. DAO 는 포트당 하나로 **닫힌 집합**이고, "빈 집합으로 조회하면 빈 결과"는 쿼리의 자연스러운 정의지 비즈니스 분기가 아니다.
- 기준 레퍼런스 meet-again 이 이미 이 방식이다 — 벌크 DAO 14곳이 전부 `if (ids.isEmpty()) return emptyList()` 로 시작.
- N+1 테스트 문구도 이에 맞춘다: "대상이 0건이면 포트 0회"가 아니라 **"페이지 크기와 무관하게 포트 정확히 1회"**. 빈 목록으로도 한 번 부르는 게 정상이고, 쿼리 생략은 DAO 가 책임진다.

```kotlin
// ✅ DAO — 유일한 자리
fun find(ids: List<Long>): List<MemberEntity> {
    if (ids.isEmpty()) return emptyList()
    return MemberTable.activeRows { MemberTable.id inList ids }.map { MemberEntity.from(it) }
}

// ✅ 호출부 — 빈 목록을 그대로 넘긴다
Members(memberQueryRepository.find(qnas.memberIds()))

// ❌ 호출부에 가드 — 새 Finder·새 일급 컬렉션마다 복제된다
Members(qnas.memberIds().takeIf { it.isNotEmpty() }?.let(memberQueryRepository::find).orEmpty())
```

## 2026-09-10 — 대량 리더 OOM: 안 쓰는 컬럼까지 `selectAll` (§2 의 발단)

- 배치 리더가 조인 결과를 `selectAll()` 로 읽어 **25컬럼** + jsonb 를 Jackson 트리로 편 애그리거트 전체를 후보 객체에 실었다. 소비자(판정기·라이터)가 쓴 것은 **7컬럼**.
- 「필드 중복을 피하려고 애그리거트를 통째로 참조한다」(KDoc)는 이유는 한 회차 창이 작을 땐 무해했지만, `batchSize` 를 수십만으로 키우자 **수십만 행 × 수 KB** 로 힙을 넘겨 첫 회차가 `OutOfMemoryError: Java heap space` 로 죽고 고칠 때까지 매 회차 반복됐다.
- 행 크기를 값 컬럼 하나로 센 종이 계산을 「메모리 안전선」으로 적었던 것이 함께 틀렸다.
- 조치: 소비자가 읽는 컬럼만 투영 → 힙 약 30% 감소, 같은 `batchSize` 에서 OOM 0.

```kotlin
// ✅ 대량 리더 — 소비자가 읽는 컬럼만, 전용 읽기 모델로
Table.join(Other, …).select(Other.type, Other.value, Table.iocId, Table.state, Table.lastProbeAt)
    .where(…).orderBy(…).limit(batchSize).map(::toCandidate)   // toCandidate 는 그 컬럼만 읽는다

// ❌ 대량 리더에 selectAll — 안 쓰는 22컬럼 + jsonb 트리가 행마다 생겨 힙을 먹는다
Table.join(Other, …).selectAll().where(…).limit(batchSize).map { Entity.from(it).toDomain() }

// ✅ 단건·한 페이지 — 행 전체가 엔티티가 되는 자리는 selectAll 이 맞다
Table.selectAll().where { Table.id eq id }.limit(1).firstOrNull()?.let { Entity.from(it) }
```

## 2026-09-11 — 같은 리더, 최소 텀만 SQL 에 두고 나머지를 메모리에서 거름 (§1 의 발단)

- WHERE 의 시각 조건은 `last_probe_at < now − 최소 텀` **하나**. 행별 텀(상태별 사다리)은 가져온 뒤 판정기가 **메모리에서** 거름 → 회차마다 사다리 위 인구 전부를 `List` 로 올려 약 1% 만 남겼다.
- 뿌리는 계획서의 「텀이 설정값이라 SQL 에 박으면 정본이 둘」 — **틀린 근거**다. 정책 값을 쿼리 파라미터로 바인딩하면 정본은 한 곳인 채로 DB 가 거른다. 그 위에서 창 기아 → `batchSize` 폭증 → 09-10 OOM → 컬럼 축소가 줄줄이 따라왔다. 「창(LIMIT ≥ 인구)」·「메모리 안전선」 논의는 전부 이 설계의 파생이다.
- 사용자: "당연히 reprobe 시간이 된 대상인 애들만 db에서 가져와야지 전 IOC를 다 가져와서 어플리케이션 메모리에서 필터를 할 생각을 했다고?"
- 09-10 의 컬럼 투영은 행 **폭**을 줄인 증상 치료다. 원인(행 **수**)은 WHERE 에 `CASE state/카운터` 로 행별 텀을 넣고 값은 정책에서 바인딩하거나, `next_due_at` 컬럼을 두는 것. 리더가 시간 된 것만 읽으면 `batchSize` 는 방출 상한으로 돌아가고 창·기아·OOM 이 함께 사라진다.
