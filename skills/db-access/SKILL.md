---
name: db-access
description: "리포지토리·DAO·Exposed 쿼리·배치 ItemReader 를 작성·수정·리뷰할 때 항상 참조. 거르는 조건은 DB 에서·컬럼은 소비자가 읽는 것만·대용량은 커서/키셋·N+1·exists·단건·빈 컬렉션 가드."
---

# DB 접근 규칙 (Database Access Rules)

리포지토리·DAO·Exposed 쿼리·배치 `ItemReader` 를 작성·수정·리뷰할 때 따른다. OOP·가독성은 `code-impl`, 모듈·패키지 배치는 `clean-architecture`. `@Transactional` 경계는 `code-impl` §1-2, DAO→Entity→Domain 변환은 `code-impl` §8 이 정본이다.

## 1. ⛔ 거르는 조건은 WHERE 로 — 판정은 DB 가 한다

- 행별 판정(시각 텀·상태·카운터)은 WHERE 에 둔다. 상수가 설정값이면 코드에 박지 말고 **정책 객체에서 읽어 쿼리 파라미터로 바인딩**한다 — 정본은 한 곳이다.
- SQL 로 못 옮기는 판정은 결과를 컬럼(`next_due_at` 류)으로 미리 써 두고 그 컬럼으로 거른다.
- 「종류가 적은 enum(예: 2값)은 조회 후 메모리 필터」는 **그 경우에만** 허용한다.
- 리뷰 위반 기준: `select…` 뒤 `.filter`/`.mapNotNull` 로 대량을 거른다 · 청크 스텝의 `ItemProcessor` 가 읽은 것의 대부분을 `null` 로 버린다 · WHERE 시각 조건이 「가장 짧은 간격」류 느슨한 하한뿐이다.

## 2. ⚠️ 컬럼은 소비자가 읽는 것만 — `selectAll()` 은 행 전체가 도메인 객체가 되는 자리에서만

- `selectAll()` 은 단건·한 페이지를 엔티티로 되살리는 곳에서만. 대량 경로(배치 리더 · `LIMIT` 이 설정값 · 커서 없는 스캔)는 `select(a, b, …)` + 그 컬럼만 담은 읽기 모델(`XxxCandidate`/`XxxRow`).
- jsonb·text 컬럼은 행당 KB 단위라 그 자체가 힙이다 — 대량 경로에 애그리거트 전체(`Entity.from(row).toDomain()`)를 태우지 않는다.
- 대량 경로에 `selectAll()` 을 남겨야 하면 그 줄에 `// selectAll: <행 전체가 필요한 이유>`. 이유가 안 써지면 `select` 로 바꾼다. 리뷰: `selectAll()` + 가변 `limit(` 에 이유 주석이 없으면 위반.
- §1 과 다른 축이다 — 저쪽은 행의 **수**, 여기는 행의 **폭**. 폭만 줄이고 수를 안 줄였으면 증상 치료다.

## 3. 대용량은 커서/키셋 — 결과 전체를 eager `List` 로 올리지 않는다

- 대용량 조회는 cursor 기반 NoOffset 페이징. 전체를 `List` 로 올린 뒤 잘라 쓰지 않는다.
- 단건: `.limit(1).firstOrNull()?.let { Entity.from(it) }`. `.map { }.singleOrNull()` 금지(전체 결과를 메모리에 올린다).
- exists: `limit(1).any()`. `count() > 0` 금지(전체 행을 센다).

## 4. N+1 금지 · 빈 컬렉션 가드는 DAO 첫 줄

- 반복문 안에서 DB 조회 금지 — 벌크 조회(`inList`) 후 메모리에서 조립한다.
- 벌크 조회의 빈 목록 가드 `if (ids.isEmpty()) return emptyList()` 는 **DAO 메서드 첫 줄**에만. 호출부의 `takeIf { it.isNotEmpty() }` / `?.let(repo::find).orEmpty()` 는 위반 — DAO 로 내린다. `code-impl` §1 의 Service early-return 금지와 충돌하지 않는다(DAO 는 이 조항이 우선).
- 조회 결과 0건은 정상이다 — 빈 목록에 예외를 던지지 않는다(단건은 없으면 404, 목록은 빈 결과 200).

---

사고 기록: `references/incidents.md`
