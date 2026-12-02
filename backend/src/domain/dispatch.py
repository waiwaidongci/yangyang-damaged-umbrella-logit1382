"""Risk-budgeted donor dispatch for one workbench shift."""

from src.domain.algorithm import classify
from src.domain.numeric import number


def issue(records, readings, demands_remaining, occupancy, risk_cap, threshold, active_ids):
    """Greedily fill outstanding compatible demands within the remaining risk budget.

    ``records`` are release rows, ``readings`` late measurement overrides keyed by
    umbrella id, ``demands_remaining`` the unfilled demand per frame family,
    ``occupancy`` the mis-disassembly risk already held by the shift, and
    ``active_ids`` umbrellas that already occupy the bench. Every demand is
    allocated at most once: the family pool is decremented as orders are issued.
    """
    budget = risk_cap - occupancy
    candidates = []
    for record in records:
        if record["id"] in active_ids:
            continue
        reading = readings.get(record["id"])
        probability = reading["calibrated_donor_probability"] if reading else record["calibrated_donor_probability"]
        if classify(probability, record["salvage_parts"], threshold) != "parts-donor":
            continue
        fill = min(record["matched_requests"], record["salvage_parts"],
                   demands_remaining.get(record["frame_family"], 0))
        if fill <= 0:
            continue
        candidates.append({
            "umbrella_id": record["id"], "frame_family": record["frame_family"],
            "misrisk": number(1 - probability), "demands": fill,
        })
    # Most compatible demands per unit of mis-disassembly risk first.
    candidates.sort(key=lambda c: (-c["demands"] / max(c["misrisk"], 1e-9),
                                   -c["demands"], c["misrisk"], c["umbrella_id"]))
    remaining = dict(demands_remaining)
    orders, issued = [], set()
    for candidate in candidates:
        fill = min(candidate["demands"], remaining.get(candidate["frame_family"], 0))
        if fill <= 0 or candidate["misrisk"] > budget + 1e-9:
            continue
        budget -= candidate["misrisk"]
        remaining[candidate["frame_family"]] -= fill
        orders.append({**candidate, "demands": fill})
        issued.add(candidate["umbrella_id"])
    return {
        "orders": orders,
        "demands_allocated": sum(o["demands"] for o in orders),
        "risk_committed": number(sum(o["misrisk"] for o in orders)),
        "deferred_umbrella_ids": [c["umbrella_id"] for c in candidates if c["umbrella_id"] not in issued],
        "demands_remaining": remaining,
    }
