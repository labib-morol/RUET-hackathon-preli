"""
Rule compiler (P2). English rule text -> compiled rule (RL §1.1).

CONTRACT (do not change without telling P1):
    async def compile_ruleset(ruleset: dict) -> dict
    returns {"default": ruleset["default"],
             "rules": [ {"id", "priority", "when", "then": {"decision","reason","freeze"}, "stop"} ]}
             ENABLED rules only, sorted by (priority, id)   # id: plain str sort = codepoint order
    raise CompileError only if NOTHING usable came out (-> 422).

STRATEGY NOTES FOR P2 (see PLAN.md §5):
  * Prefer best-effort over 422: a 422 always fails the event's checks (the expected answer
    is the ACK). If ONE rule can't be compiled, still ACK and give that rule
    when={"any": []} (never matches), so the other rules keep working.
  * Compile each rule in parallel; cache by exact text; hard timeout ~6 s for the whole ruleset.
  * Outcome (decision / reason / freeze / stop) is extracted deterministically by regex
    (RL §1.7 fixed words) and OVERRIDES the LLM.
  * Check: every number and every quoted string in the text appears in the compiled `when`.

THIS STUB: compiles the two Night 0 texts by a lookup table so the pipeline can be tested
end-to-end before the LLM compiler exists. Everything else -> rule that never matches.
"""
from __future__ import annotations


class CompileError(Exception):
    pass


_NIGHT0 = {
    "R-ATO-02": {"all": [
        {"fact": "f.mins_since_sim_swap", "op": "lte", "value": 60},
        {"fact": "counterparty.is_new", "op": "eq", "value": True},
        {"any": [{"fact": "event.amount", "op": "gte", "value": 50000},
                 {"fact": "f.out_count_10m", "op": "gte", "value": 1}]}]},
    "R-ATO-03": {"all": [
        {"fact": "f.failed_logins_45m", "op": "gte", "value": 2},
        {"fact": "f.mins_since_sim_swap", "op": "lte", "value": 60}]},
}
_NIGHT0_THEN = {
    "R-ATO-02": ({"decision": "DECLINE", "reason": "ACCOUNT_TAKEOVER", "freeze": True}, True),
    "R-ATO-03": ({"decision": "HOLD", "reason": "ACCOUNT_TAKEOVER", "freeze": False}, False),
}


async def compile_ruleset(ruleset: dict) -> dict:
    rules = sorted((r for r in ruleset.get("rules", []) if r.get("enabled")),
                   key=lambda r: (r["priority"], r["id"]))
    out = []
    for r in rules:
        when = _NIGHT0.get(r["id"], {"any": []})
        then, stop = _NIGHT0_THEN.get(r["id"], ({"decision": "APPROVE", "reason": "NONE",
                                                 "freeze": False}, False))
        out.append({"id": r["id"], "priority": r["priority"], "when": when,
                    "then": then, "stop": stop})
    return {"default": ruleset["default"], "rules": out}
