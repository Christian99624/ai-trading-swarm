"""Round trips and their costs from the three exports. python3 analyze.py DIR > report.txt"""
import csv, gzip, io, json, sys
from collections import defaultdict
from datetime import datetime

D = sys.argv[1]
load = lambda n: json.loads(gzip.open(f"{D}/{n}.json.gz").read())
demo, prop, hl = load("demo"), load("prop"), load("hl")
f = lambda v: float(v) if v not in (None, "") else 0.0


def ms(s):
    return datetime.fromisoformat(str(s).replace("Z", "+00:00")).timestamp() * 1000


def bybit(raw):
    """-> fills [(t, sym, sign, px, qty, fee, kind, ref, ours)], funding [(t, sym, paid)]"""
    seen, orders = set(), {o["orderId"]: o for o in raw["orders"] if "orderId" in o}
    byo, funding, kinds = {}, [], defaultdict(int)
    for e in raw["executions"]:
        if "execId" not in e or e["execId"] in seen:
            continue
        seen.add(e["execId"])
        kinds[e.get("execType")] += 1
        if e.get("execType") == "Funding":
            funding.append((f(e["execTime"]), e["symbol"], f(e["execFee"])))
            continue
        g = byo.setdefault(e["orderId"], {"t": f(e["execTime"]), "sym": e["symbol"], "sg": 1 if e["side"] == "Buy" else -1,
                                          "q": 0, "v": 0, "fee": 0, "maker": e.get("isMaker"), "mark": f(e.get("markPrice")), "e": e})
        q = f(e["execQty"]); g["q"] += q; g["v"] += q * f(e["execPrice"]); g["fee"] += f(e["execFee"])
        g["t"] = min(g["t"], f(e["execTime"]))
    fills, noref = [], 0
    for oid, g in byo.items():
        o, e = orders.get(oid, {}), g["e"]
        so = str(e.get("stopOrderType") or o.get("stopOrderType") or "")
        trig, last = f(o.get("triggerPrice")), f(o.get("lastPriceOnCreated"))
        if "StopLoss" in so or "Trailing" in so:
            kind, ref = "stop", trig
        elif "TakeProfit" in so:
            kind, ref = "take", trig
        elif e.get("orderType") == "Limit":
            kind, ref = "limit", g["v"] / g["q"]
        else:
            kind, ref = "market", last or g["mark"]
        noref += not ref
        fills.append(dict(t=g["t"], sym=g["sym"], sg=g["sg"], px=g["v"] / g["q"], q=g["q"], fee=g["fee"], kind=kind,
                          ref=ref or None, mark=g["mark"], link=str(e.get("orderLinkId") or "")))
    return fills, funding, dict(kinds), noref


def hyper(raw):
    orders = {}
    for x in raw["orders"]:
        o = x["order"]; orders.setdefault(o["oid"], o)
    byo = {}
    for e in raw["fills"]:
        g = byo.setdefault(e["oid"], dict(t=e["time"], sym=e["coin"], sg=1 if e["side"] == "B" else -1, q=0, v=0, fee=0))
        q = f(e["sz"]); g["q"] += q; g["v"] += q * f(e["px"]); g["fee"] += f(e["fee"]); g["t"] = min(g["t"], e["time"])
    out, noref = [], 0
    for oid, g in byo.items():
        o = orders.get(oid, {}); typ = str(o.get("orderType") or "")
        if o.get("isTrigger") or f(o.get("triggerPx")):
            kind, ref = ("stop" if typ.startswith("Stop") else "take"), f(o.get("triggerPx"))
        elif o:
            kind, ref = "market", f(o["limitPx"]) / (1 + 0.01 * g["sg"])
        else:
            kind, ref = "?", 0
        px = g["v"] / g["q"]
        if ref and abs(px / ref - 1) > 0.03 and kind == "market":  # opened by hand: no known order price
            ref = 0
        noref += not ref
        out.append(dict(t=g["t"], sym=g["sym"], sg=g["sg"], px=px, q=g["q"], fee=g["fee"], kind=kind, ref=ref or None, mark=0, link=str(o.get("cloid") or "")))
    fund = [(x["time"], x["delta"]["coin"], -f(x["delta"]["usdc"])) for x in raw["funding"]]
    return out, fund, {}, noref


def trips(fills, funding):
    out, cur = [], {}
    for x in sorted(fills, key=lambda x: x["t"]):
        s = x["sym"]
        c = cur.get(s)
        if c is None:
            c = cur[s] = dict(sym=s, side=x["sg"], t0=x["t"], net=0, legs=[])
        c["legs"].append(x); c["net"] += x["sg"] * x["q"]
        if abs(c["net"]) < 1e-9 * max(1, x["q"]):
            c["t1"] = x["t"]; out.append(cur.pop(s))
    for c in list(cur.values()):
        c["t1"] = None; out.append(c)
    for c in out:
        c["fund"] = sum(p for t, s, p in funding if s == c["sym"] and t >= c["t0"] and (c["t1"] is None or t <= c["t1"]))
    return out


dec = {d["id"]: d for d in demo["decisions"]}
prp = {p["decision_id"]: p for p in demo["proposals"]}
od = {o["client_order_id"]: o for o in demo["orders_db"]}
pos = [dict(p, t0=ms(p["opened_at"])) for p in demo["positions"]]
NAMES = {"kPEPE": "1000PEPEUSDT"}
rows, info = [], {}
for acc, (fl, fu, kinds, noref) in {"demo": bybit(demo), "prop": bybit(prop), "hl": hyper(hl)}.items():
    info[acc] = dict(exec_types=kinds, orders=len(fl), no_ref=noref, funding_total=round(sum(x[2] for x in fu), 3))
    for c in trips(fl, fu):
        sym = c["sym"] if acc != "hl" else NAMES.get(c["sym"], c["sym"] + "USDT")
        m = [p for p in pos if p["symbol"] == sym and (p["side"] == "buy") == (c["side"] > 0) and abs(p["t0"] - c["t0"]) < 180e3]
        m = min(m, key=lambda p: abs(p["t0"] - c["t0"])) if m else None
        did = m and m["decision_id"]
        d, p = dec.get(did), prp.get(did)
        o = od.get(d["client_order_id"]) if d else None
        ent = [x for x in c["legs"] if x["sg"] == c["side"]]; ex = [x for x in c["legs"] if x["sg"] != c["side"]]
        q = sum(x["q"] for x in ent); v = sum(x["q"] * x["px"] for x in ent); avg = v / q
        slip = lambda L: sum((x["px"] - x["ref"]) * x["sg"] * x["q"] for x in L if x["ref"])
        stop = f(o["stop_loss"]) if o else 0
        r = dict(acc=acc, sym=sym, side="L" if c["side"] > 0 else "S", strat=(d or {}).get("strategy_code") or ("manual" if not m else m["source"]),
                 open=datetime.utcfromtimestamp(c["t0"] / 1e3).strftime("%m-%d %H:%M"), hours=round((c["t1"] - c["t0"]) / 3.6e6, 1) if c["t1"] else None,
                 closed=int(c["t1"] is not None), notional=v, turnover=sum(x["q"] * x["px"] for x in c["legs"]),
                 gross=-sum(x["sg"] * x["q"] * x["px"] for x in c["legs"]) if c["t1"] else None,
                 fee=sum(x["fee"] for x in c["legs"]), fund=c["fund"], slip_in=slip(ent), slip_out=slip(ex),
                 in_kind="+".join(sorted({x["kind"] for x in ent})), out_kind="+".join(sorted({x["kind"] for x in ex})),
                 out_bps=slip(ex) / sum(x["q"] * x["px"] for x in ex) * 1e4 if ex else None,
                 in_bps=slip(ent) / v * 1e4, noref=sum(not x["ref"] for x in c["legs"]),
                 risk=abs(avg - stop) * q if stop else None,
                 sig_bps=(avg - f(p["entry"])) * c["side"] / f(p["entry"]) * 1e4 if p and f(p["entry"]) else None,
                 db_net=f(m["realized_pnl"]) - f(m["fees"]) if m and acc == "demo" else None, db_reason=m["close_reason"] if m else None)
        rows.append(r)
print(json.dumps(info)); print("hl fees", hl["fees"], "| cols", list(demo["executions"][0]) if demo["executions"] else None)


def table(key, sel):
    g = defaultdict(list)
    for r in rows:
        if sel(r):
            g[key(r)].append(r)
    print("group|n|net|price_pnl_ideal|fee|fund|slip_in|slip_out|cost|turnover|cost_bps|cost_R_avg|net_R_avg")
    for k, L in sorted(g.items()):
        S = lambda c: sum(r[c] or 0 for r in L)
        fee, fund, si, so = S("fee"), S("fund"), S("slip_in"), S("slip_out"); cost = fee + fund + si + so
        net = S("gross") - fee - fund
        R = [((r["fee"] + r["fund"] + r["slip_in"] + r["slip_out"]) / r["risk"], (r["gross"] - r["fee"] - r["fund"]) / r["risk"]) for r in L if r["risk"] and r["closed"]]
        av = lambda i: round(sum(x[i] for x in R) / len(R), 3) if R else None
        print("|".join(map(str, [k, len(L)] + [round(x, 2) for x in (net, net + cost, fee, fund, si, so, cost, S("turnover"), cost / S("turnover") * 1e4)] + [av(0), av(1)])))


swarm = lambda r: r["closed"] and r["strat"] != "manual"
print("\n# accounts, closed swarm trades"); table(lambda r: r["acc"], swarm)
print("\n# accounts, trades without a swarm match"); table(lambda r: r["acc"], lambda r: r["closed"] and r["strat"] == "manual")
print("\n# strategy"); table(lambda r: r["acc"] + " " + r["strat"], swarm)
print("\n# exit kind"); table(lambda r: r["acc"] + " " + r["out_kind"], swarm)
print("\n# all trips csv")
b = io.StringIO(); w = csv.writer(b); w.writerow(rows[0])
for r in rows:
    w.writerow(["" if x is None else f"{x:.5g}" if isinstance(x, float) else x for x in r.values()])
print(b.getvalue())
