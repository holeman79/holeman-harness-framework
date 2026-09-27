# 목록/페이징 API 규칙

clean-architecture SKILL.md 에서 옮긴 상세다. 규칙 요약은 SKILL.md 가 정본이다.

## §5 목록/페이징 API 규칙 (2층 구조)

**금지**: 컨트롤러마다 `@RequestParam(defaultValue = "0")`/`"20"` 문자열 상수(또는 companion 상수)를 두는 것, bare array(`List<Response>`) 응답. 목록 API가 하나라도 생기는 순간 아래 2층 구조를 도입한다. (선례: care-market `PageableSearchQuery`/`OrderSearchRequest`, flashmart `ListingSearchRequest` — 골격 템플릿에는 넣지 않는다: 페이징 안 쓰는 프로젝트에 데드 코드가 남는다.)

**1층 — domain `common/domain`** (프레임워크 무의존, 한 번만 만들고 도메인별로 상속):

```kotlin
abstract class PageableSearchQuery(val page: Int, val size: Int) {
    init {  // 검증은 프로젝트 예외 관례를 따른다 (require → IllegalArgumentException → 400 매핑, 또는 InvalidValueException)
        require(page >= 0) { "page는 0 이상이어야 합니다." }
        require(size in 1..MAX_SIZE) { "size는 1 이상 $MAX_SIZE 이하여야 합니다." }
    }
    val offset: Long get() = page.toLong() * size
    val limit: Int get() = size
    companion object { const val MAX_SIZE = 100 }
}

class Page<T>(val content: List<T>, val totalElements: Long, val page: Int, val size: Int) {
    val numberOfElements: Int = content.size
    val totalPages: Int = if (size == 0) 0 else ((totalElements + size - 1) / size).toInt()
    val currentPage: Int = page
    val first: Boolean = page == 0
    val last: Boolean = page >= totalPages - 1
}

// 도메인별: class OrderSearchQuery(page: Int, size: Int) : PageableSearchQuery(page, size)  — 필터 필드만 추가
```

**2층 — boot `api/request`** (기본값은 Kotlin 기본값, Bean Validation으로 400 선차단):

```kotlin
data class OrderSearchRequest(
    @field:Min(0)
    val page: Int = 0,
    @field:Min(1)
    @field:Max(PageableSearchQuery.MAX_SIZE.toLong())   // 상한을 리터럴로 중복하지 않는다
    val size: Int = 20,
) {
    fun toQuery(): OrderSearchQuery = OrderSearchQuery(page = page, size = size)
}
// Controller: fun find(@Valid request: OrderSearchRequest): OrderPageResponse — @RequestParam 없이 모델 바인딩
```

- **포트/Service 시그니처는 도메인 타입**: `findPage(query: OrderSearchQuery): Page<Order>` — Spring `Page`/`Pageable`은 어댑터 내부에서만 쓰고 도메인 `Page`로 변환해 반환 (JPA면 `findAll(PageRequest)`의 `totalElements` 활용, count 쿼리 별도 작성 불필요)
- **응답은 envelope**: `{Domain}PageResponse(content, totalElements, numberOfElements, currentPage, totalPages, size, first, last)` — `Page<도메인>` → `from()` 변환

