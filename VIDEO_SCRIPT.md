# Explanation video — 3 minutes or less (it's the tie-breaker; judges compare teams with equal scores)

Record from 9:30 to 9:45 against the **live URL**. Screen + voice, 1080p. Rehearse once.

| Time | Show | Say |
|------|------|-----|
| 0:00–0:15 | README top | Team name, what the API does in one sentence, live URL. |
| 0:15–0:45 | Architecture (`app/` tree) | Request → validation → logic → one error path. Why single worker + locked store. |
| 0:45–1:30 | Core logic file | The hard part of the problem: the algorithm, its complexity, the edge cases it handles. **This is what separates us.** |
| 1:30–2:15 | Terminal: `run_practice.py` vs the live URL, all green; then `fuzz.py` with no crashes | "We didn't stop at the practice set: here are the hidden-style cases we tested." |
| 2:15–2:40 | `curl` one tricky case live (e.g. wrong type → exact spec error) | Show that one spec detail we got right that others will miss. |
| 2:40–3:00 | Ambiguity log | "Where the spec was unclear, we decided X because Y." Close. |

Tips: zoom the terminal font to 18+, no notifications on screen, no secrets visible.
Upload unlisted (YouTube / Drive with anyone-can-view), and **test the link in incognito**.
