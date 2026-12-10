"""Edge cases against a running server: duplicates, payload mismatch, gap timeout, STALE_SEQ,
every validation code, and a rush of 20 concurrent transfers on one account.
Usage: python tests/harness/edge.py URL [tests/nights/night0.json]   (no LLM quota used:
the night's rules are cached after the first compile; session ids are random per run)."""
import json, sys, os, threading, time, copy, uuid
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from run_practice import http
B = sys.argv[1]
night = json.load(open(sys.argv[2] if len(sys.argv) > 2 else os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "..", "nights", "night0.json"), encoding="utf-8"))
RUN = uuid.uuid4().hex[:6]
ev = {d["event"]["seq"]: d["event"] for d in night["deliveries"]}
def send(e): s,h,b,j,ms = http(B,"POST","/decide",body=e,timeout=10); return s,b,ms
def S(e,sid): e=copy.deepcopy(e); e["session_id"]=sid; return e
res=[]
def check(name, got, exp):
    ok = got==exp; res.append(ok); print(("ok  " if ok else "FAIL"), name, "" if ok else f"got {got} exp {exp}")

sid="T-dup-"+RUN
send(S(ev[1],sid)); send(S(ev[2],sid))
s,b,_=send(S(ev[2],sid)); check("duplicate -> same ACK", (s,b["decision"]), (200,"ACK"))
e=S(ev[2],sid); e["device_id"]="D-other"; s,b,_=send(e); check("payload mismatch", (s,b), (409,{"error":"PAYLOAD_MISMATCH"}))
e=S(ev[2],sid); e["received_at"]="2026-12-10T22:49:00+06:00"; s,b,_=send(e); check("dup w/ diff received_at = dup", s, 200)

# lost seq 3: send 4 alone, it must wait ~1.5s then be processed; late 3 -> STALE
t0=time.time(); s,b,_=send(S(ev[4],sid)); dt=time.time()-t0
check("gap timeout processes seq 4", (s, 1.3<dt<2.5), (200, True)); print("     waited %.2fs"%dt)
s,b,_=send(S(ev[3],sid)); check("late copy of given-up seq -> STALE_SEQ", (s,b), (409,{"error":"STALE_SEQ"}))
send(S(ev[5],sid)); s,b,_=send(S(ev[6],sid))
# only 1 failed login now (seq 3 lost) -> R-ATO-03 not matched -> default APPROVE
check("after lost login: approve", (b["decision"], b["facts"].get("f.failed_logins_45m"), b["balance_after"]), ("APPROVE",1,65000))
s2,b2,_=send(S(ev[6],sid)); check("dup money event same body", b2, b)

# validation
def bad(mut, code, status=400, sid="T-dup-"+RUN):
    e=S(ev[6],sid); e["seq"]=50; mut(e); s,b,_=send(e); check(f"400 {code}", (s,b.get("error")), (status,code))
bad(lambda e: e.pop("amount"), "MISSING_FIELD")
bad(lambda e: e.update(amount=None), "MISSING_FIELD")
bad(lambda e: e.update(amount=1.5), "INVALID_FIELD")
bad(lambda e: e.update(amount=True), "INVALID_FIELD")
bad(lambda e: e.update(amount=0), "INVALID_FIELD")
bad(lambda e: e.update(rail="SWIFT"), "INVALID_FIELD")
bad(lambda e: e.update(ts="2026-12-10 23:20:00"), "INVALID_FIELD")
bad(lambda e: e.update(type="WIRE"), "UNKNOWN_TYPE")
bad(lambda e: e.update(account_id="A-999"), "UNKNOWN_ACCOUNT")
bad(lambda e: e["counterparty"].pop("first_seen"), "MISSING_FIELD")
bad(lambda e: None, "UNKNOWN_SESSION", sid="T-nosuch")
s,h,b,j,ms = http(B,"POST","/decide",body_raw="{bad",headers={"Content-Type":"application/json"}); check("malformed", (s,b), (400,{"error":"MALFORMED_JSON"}))
s,h,b,j,ms = http(B,"POST","/decide",body_raw="[1]",headers={"Content-Type":"application/json"}); check("array body", (s,b), (400,{"error":"MALFORMED_JSON"}))

# ledger: insufficient funds, then rush of 20 concurrent transfers in random order
sid="T-rush-"+RUN; send(S(ev[1],sid))
base=S(ev[6],sid); base["counterparty"]["first_seen"]="2026-01-01"
evs=[]
for i in range(20):
    e=copy.deepcopy(base); e["seq"]=2+i; e["amount"]=5000; e["ts"]="2026-12-10T23:%02d:00+06:00"%(20+i); evs.append(e)
import random; random.shuffle(evs)
out={}
def go(e): out[e["seq"]]=send(e)
th=[threading.Thread(target=go,args=(e,)) for e in evs]
[t.start() for t in th]; [t.join() for t in th]
decs=[out[k][1]["decision"] for k in sorted(out)]; bals=[out[k][1]["balance_after"] for k in sorted(out)]
check("rush: 16 approved, 4 insufficient (80000/5000)", (decs.count("APPROVE"), decs.count("DECLINE")), (16,4))
check("rush: balances strictly in seq order", bals[:17], [80000-5000*(i+1) for i in range(16)]+[0])
check("rush: reason INSUFFICIENT_FUNDS", out[21][1]["reason_codes"], ["INSUFFICIENT_FUNDS"])
print(f"\n{sum(res)}/{len(res)} passed")
