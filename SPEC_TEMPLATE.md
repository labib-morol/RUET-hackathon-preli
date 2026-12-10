# Contract — fill this in from 6:20 to 6:35, before any real code

Source of truth: the problem pack. If this table and the spec disagree, the spec wins. Fix the table.

## Global rules
| Rule | Value from spec | Spec section |
|------|-----------------|--------------|
| Base path / version prefix | | |
| Error body format (copy the exact example) | | |
| Validation error status (400? 422?) | | |
| Auth (header name, format, 401 vs 403) | | |
| Time limit per request | | |
| ID type & format (int from 1? UUID? string?) | | |
| Timestamp format | | |
| Number rounding rule | | |
| Pagination params & defaults & max | | |
| Default sort order / tie-break | | |
| Unknown fields in body: ignore or reject? | | |
| String trimming / case sensitivity | | |
| State: persists between tests? seed data? reset endpoint? | | |

## Endpoints
Copy one block per endpoint.

### `METHOD /path`
- **Purpose:**
- **Path/query params:** name · type · required · constraints
- **Request body:** field · type · required · nullable · constraints (min/max/len/enum/format)
- **Success:** status · exact body (paste the spec example)
- **Errors:** condition → status → code/message (one row per listed error)
- **Precedence** when several errors apply:
- **Side effects / state changes:**
- **Edge cases we will test:** boundaries (min-1, min, max, max+1), empty, null, wrong type, duplicate, not found, concurrent

## Ambiguity log (decide once, write it down, never re-argue)
| # | Question | Decision | Why | Decided by |
|---|----------|----------|-----|------------|
| 1 | | | | |
