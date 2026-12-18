"""Freight accessorial audit, run inside a Floo sandbox.

Phase 1 seeds 320 simulated carrier invoices as files, recomputes each one
against the contract rate table, and writes an approval queue of disputes.
Phase 2, after an approval file is copied in, writes one dispute packet per
flagged invoice and scores itself against the planted truth.
Simulated data only. Zero model calls.
"""
import hashlib, json, math, os, random, sys, time

CONTRACT = {
    "accessorial_rates": {"liftgate": 75.0, "residential": 95.0,
                          "inside_delivery": 110.0, "appointment": 45.0,
                          "hazmat": 150.0},
    "free_detention_minutes": 120,
    "detention_rate_per_hour": 65.0,
}
# Planted error counts by type, assigned to disjoint invoice indexes.
PLANTED = {"linehaul_over_contract": 18, "accessorial_over_rate": 14,
           "unauthorized_accessorial": 10, "detention_inside_free_time": 12,
           "duplicate_accessorial": 8}

def detention_charge(minutes):
    over = max(0, minutes - CONTRACT["free_detention_minutes"])
    return round(math.ceil(over / 15) * 15 / 60 * CONTRACT["detention_rate_per_hour"], 2)

def seed():
    rng = random.Random(20261218)
    os.makedirs("/work/invoices", exist_ok=True)
    kinds = []
    for kind, n in PLANTED.items():
        kinds += [kind] * n
    rng.shuffle(kinds)
    planted = {}
    for i in range(320):
        kind = kinds[i] if i < len(kinds) else None
        linehaul = round(rng.uniform(420, 2400), 2)
        types = rng.sample(sorted(CONTRACT["accessorial_rates"]), rng.randint(0, 3))
        accessorials = [{"type": t, "amount": CONTRACT["accessorial_rates"][t]} for t in types]
        det_min = rng.choice([45, 80, 110, 150, 190, 260])
        inv = {"invoice": f"INV-{10000+i}", "lane": f"{rng.choice(['ORD','DFW','ATL','DEN','PHX','BNA'])}-{rng.choice(['STL','MCI','IND','CLT','SLC','OKC'])}",
               "contract_linehaul": linehaul, "billed_linehaul": linehaul,
               "accessorials": accessorials, "detention_minutes": det_min,
               "detention_billed": detention_charge(det_min)}
        if kind == "linehaul_over_contract":
            inv["billed_linehaul"] = round(linehaul * rng.uniform(1.04, 1.11), 2)
        elif kind == "accessorial_over_rate":
            if not accessorials:
                accessorials.append({"type": "liftgate", "amount": 75.0})
            a = accessorials[0]
            a["amount"] = round(CONTRACT["accessorial_rates"][a["type"]] * rng.uniform(1.25, 1.6), 2)
        elif kind == "unauthorized_accessorial":
            accessorials.append({"type": "storage_weekend", "amount": round(rng.uniform(120, 300), 2)})
        elif kind == "detention_inside_free_time":
            inv["detention_minutes"] = rng.choice([60, 90, 115])
            inv["detention_billed"] = round(rng.uniform(65, 130), 2)
        elif kind == "duplicate_accessorial":
            if not accessorials:
                accessorials.append({"type": "appointment", "amount": 45.0})
            accessorials.append(dict(accessorials[0]))
        if kind:
            planted[inv["invoice"]] = kind
        json.dump(inv, open(f"/work/invoices/{inv['invoice']}.json", "w"), indent=1)
    json.dump(planted, open("/work/planted.json", "w"), indent=1)
    json.dump(CONTRACT, open("/work/contract.json", "w"), indent=1)

def audit_one(inv):
    reasons, expected = [], inv["contract_linehaul"]
    if inv["billed_linehaul"] > inv["contract_linehaul"] + 0.01:
        reasons.append("linehaul_over_contract")
    seen = set()
    for a in inv["accessorials"]:
        rate = CONTRACT["accessorial_rates"].get(a["type"])
        if rate is None:
            reasons.append("unauthorized_accessorial"); continue
        if a["type"] in seen:
            reasons.append("duplicate_accessorial"); continue
        seen.add(a["type"]); expected += rate
        if a["amount"] > rate + 0.01:
            reasons.append("accessorial_over_rate")
    det = detention_charge(inv["detention_minutes"])
    expected += det
    if inv["detention_billed"] > det + 0.01:
        reasons.append("detention_inside_free_time" if det == 0 else "detention_over_rate")
    billed = round(inv["billed_linehaul"] + sum(a["amount"] for a in inv["accessorials"])
                   + inv["detention_billed"], 2)
    expected = round(expected, 2)
    return billed, expected, round(billed - expected, 2), reasons

def phase1():
    t0 = time.perf_counter(); seed()
    flagged = {}
    for fname in sorted(os.listdir("/work/invoices")):
        inv = json.load(open(f"/work/invoices/{fname}"))
        billed, expected, over, reasons = audit_one(inv)
        if over > 0.01:
            flagged[inv["invoice"]] = {"lane": inv["lane"], "billed": billed,
                "contract": expected, "overcharge": over, "reasons": sorted(set(reasons))}
    by_reason = {}
    for v in flagged.values():
        for r in v["reasons"]:
            by_reason[r] = by_reason.get(r, 0) + 1
    queue = {"audited": 320, "flagged": flagged, "flagged_count": len(flagged),
             "overcharge_total": round(sum(v["overcharge"] for v in flagged.values()), 2),
             "billed_total": round(sum(v["billed"] for v in flagged.values()), 2),
             "by_reason": by_reason,
             "audit_seconds": round(time.perf_counter() - t0, 4)}
    json.dump(queue, open("/work/approval_queue.json", "w"), indent=1)
    print(json.dumps({k: queue[k] for k in
          ("audited", "flagged_count", "overcharge_total", "by_reason", "audit_seconds")}))

def phase2():
    queue = json.load(open("/work/approval_queue.json"))
    approval = json.load(open("/work/approvals.json"))
    assert approval["decision"] == "file_disputes", approval
    os.makedirs("/work/disputes", exist_ok=True)
    manifest = {}
    for inv_id, v in sorted(queue["flagged"].items()):
        packet = (f"Dispute {inv_id} lane {v['lane']}: billed ${v['billed']:.2f}, "
                  f"contract ${v['contract']:.2f}, overcharge ${v['overcharge']:.2f}. "
                  f"Reasons: {', '.join(v['reasons'])}.\n")
        path = f"/work/disputes/{inv_id}.txt"
        open(path, "w").write(packet)
        manifest[inv_id] = hashlib.sha256(packet.encode()).hexdigest()[:16]
    planted = json.load(open("/work/planted.json"))
    flagged = set(queue["flagged"]); truth = set(planted)
    score = {"dispute_packets": len(manifest), "true_positives": len(flagged & truth),
             "false_positives": len(flagged - truth), "false_negatives": len(truth - flagged),
             "reason_match": sum(1 for i in flagged & truth
                                 if planted[i] in queue["flagged"][i]["reasons"]),
             "overcharge_total": queue["overcharge_total"], "manifest": manifest}
    json.dump(score, open("/work/score.json", "w"), indent=1)
    print(json.dumps({k: score[k] for k in score if k != "manifest"}))

if __name__ == "__main__":
    {"phase1": phase1, "phase2": phase2}[sys.argv[1]]()
