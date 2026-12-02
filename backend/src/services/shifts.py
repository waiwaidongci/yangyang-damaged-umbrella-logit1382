from collections import Counter

from src.database import pool
from src.domain import algorithm
from src.domain import dispatch as planner
from src.domain.numeric import number
from src.enums import Verdict
from src.errors import Problem
from src.models import audit, reviews, runs, shifts


def demands_view(demands):
    return [{**d, "remaining": d["requested"] - d["filled"]} for d in demands]


def open_shift(run_id, data, actor_id, key):
    demands = [{"frame_family": d.frame_family, "requested": d.requested, "filled": 0} for d in data.demands]
    if len({d["frame_family"] for d in demands}) != len(demands):
        raise Problem(422, "duplicate_demand_family", "Each frame family may appear only once.")
    with pool.connection() as conn:
        run = runs.retrieve(conn, run_id)
        if run is None:
            raise Problem(404, "run_missing", "Run was not found.")
        review = reviews.retrieve(conn, run_id)
        if review is None or review["verdict"] != Verdict.APPROVE:
            raise Problem(409, "release_not_approved", "Shift planning requires reviewer approval.")
        records = run["report"]["artifact"]["records"]
        if "scorer" not in run["report"] or "calibrated_donor_probability" not in records[0]:
            raise Problem(409, "run_outdated", "Submit a new run so calibrated probabilities are available.")
        shift, created = shifts.create(conn, run_id, data.risk_cap, demands, actor_id, key)
        same = (shift["run_id"] == run_id and shift["risk_cap"] == data.risk_cap and shift["demands"] == demands)
        if not created and not same:
            raise Problem(409, "request_key_conflict", "Use a different idempotency key for this shift.")
        if created:
            audit.record(conn, actor_id, "shift.opened", shift["id"],
                         {"run_id": str(run_id), "risk_cap": data.risk_cap})
        shift_id = shift["id"]
    return detail(shift_id)


def detail(shift_id):
    with pool.connection() as conn:
        shift = shifts.retrieve(conn, shift_id)
        if shift is None:
            raise Problem(404, "shift_missing", "Shift was not found.")
        occupancy = number(shifts.occupancy(conn, shift_id))
        return {
            "id": shift["id"], "run_id": shift["run_id"], "status": shift["status"],
            "risk_cap": shift["risk_cap"], "occupancy": occupancy,
            "remaining_risk": number(shift["risk_cap"] - occupancy),
            "demands": demands_view(shift["demands"]),
            "orders": shifts.orders(conn, shift_id),
            "pending_return_ids": shifts.pause_ids(conn, shift_id),
            "created_at": shift["created_at"],
        }


def dispatch(shift_id, actor_id, key):
    with pool.connection() as conn:
        shift = shifts.retrieve(conn, shift_id, lock=True)
        if shift is None:
            raise Problem(404, "shift_missing", "Shift was not found.")
        replay = shifts.find_request(conn, shift_id, "dispatch", key)
        if replay is not None:
            return replay["result"]
        if shift["status"] != "open":
            raise Problem(409, "shift_halted", "Risk is over the shift cap; issuing new orders is stopped.")
        run = runs.retrieve(conn, shift["run_id"])
        threshold = run["parameters"]["donor_threshold"]
        records = run["report"]["artifact"]["records"]
        occupying = {o["umbrella_id"] for o in shifts.orders(conn, shift_id)
                     if o["state"] != "returned" or o["dismantled"]}
        occupancy = number(shifts.occupancy(conn, shift_id))
        remaining = {d["frame_family"]: d["requested"] - d["filled"] for d in shift["demands"]}
        plan = planner.issue(records, shift["readings"], remaining, occupancy,
                             shift["risk_cap"], threshold, occupying)
        for order in plan["orders"]:
            shifts.insert_order(conn, shift_id, order)
        allocated = Counter()
        for order in plan["orders"]:
            allocated[order["frame_family"]] += order["demands"]
        demands = [{**d, "filled": d["filled"] + allocated.get(d["frame_family"], 0)} for d in shift["demands"]]
        shifts.update_demands(conn, shift_id, demands)
        occupancy = number(occupancy + plan["risk_committed"])
        result = {
            "shift_id": str(shift_id), "status": "open",
            "risk_cap": shift["risk_cap"], "occupancy": occupancy,
            "remaining_risk": number(shift["risk_cap"] - occupancy),
            "orders": plan["orders"], "orders_issued": len(plan["orders"]),
            "demands_allocated": plan["demands_allocated"],
            "risk_committed": plan["risk_committed"],
            "deferred_umbrella_ids": plan["deferred_umbrella_ids"],
            "demands": demands_view(demands),
            "pending_return_ids": shifts.pause_ids(conn, shift_id),
        }
        shifts.save_request(conn, shift_id, "dispatch", key, {}, result)
        audit.record(conn, actor_id, "shift.dispatched", shift_id,
                     {"orders": len(plan["orders"]), "demands": plan["demands_allocated"]})
        return result


def confirm_returns(shift_id, data, actor_id, key):
    payload = {"umbrella_ids": sorted(set(data.umbrella_ids))}
    with pool.connection() as conn:
        shift = shifts.retrieve(conn, shift_id, lock=True)
        if shift is None:
            raise Problem(404, "shift_missing", "Shift was not found.")
        replay = shifts.find_request(conn, shift_id, "return", key)
        if replay is not None:
            if replay["payload"] != payload:
                raise Problem(409, "request_key_conflict", "Use a different idempotency key for this return.")
            return replay["result"]
        returned, skipped = [], []
        freed = Counter()
        for umbrella_id in payload["umbrella_ids"]:
            order = shifts.open_order(conn, shift_id, umbrella_id)
            if order is None:
                skipped.append(umbrella_id)
                continue
            shifts.mark_returned(conn, order["id"])
            returned.append(umbrella_id)
            # Only an undismantled return frees the slot and its allocated demands.
            if not order["dismantled"]:
                freed[order["frame_family"]] += order["demands"]
        demands = [{**d, "filled": d["filled"] - freed.get(d["frame_family"], 0)} for d in shift["demands"]]
        shifts.update_demands(conn, shift_id, demands)
        occupancy = number(shifts.occupancy(conn, shift_id))
        result = {
            "shift_id": str(shift_id), "status": shift["status"],
            "risk_cap": shift["risk_cap"], "occupancy": occupancy,
            "remaining_risk": number(shift["risk_cap"] - occupancy),
            "returned_umbrella_ids": returned, "skipped_umbrella_ids": skipped,
            "demands_freed": sum(freed.values()),
            "demands": demands_view(demands),
            "pending_return_ids": shifts.pause_ids(conn, shift_id),
        }
        shifts.save_request(conn, shift_id, "return", key, payload, result)
        audit.record(conn, actor_id, "shift.returned", shift_id,
                     {"returned": len(returned), "demands_freed": sum(freed.values())})
        return result


def apply_measurements(shift_id, data, actor_id):
    ids = [r.umbrella_id for r in data.readings]
    if len(set(ids)) != len(ids):
        raise Problem(422, "duplicate_reading", "Each umbrella may appear only once per call.")
    with pool.connection() as conn:
        shift = shifts.retrieve(conn, shift_id, lock=True)
        if shift is None:
            raise Problem(404, "shift_missing", "Shift was not found.")
        run = runs.retrieve(conn, shift["run_id"])
        report = run["report"]
        known = {r["id"] for r in report["artifact"]["records"]}
        unknown = sorted(set(ids) - known)
        if unknown:
            raise Problem(422, "unknown_umbrella", f"Unknown umbrella ids: {', '.join(unknown[:5])}.")
        readings = dict(shift["readings"])
        for reading in data.readings:
            probability = number(algorithm.rescore(report["scorer"], [reading.model_dump()])[0])
            readings[reading.umbrella_id] = {
                **reading.model_dump(),
                "calibrated_donor_probability": probability,
                "misrisk": number(1 - probability),
            }
            # Risk is always recomputed from the new readings.
            shifts.update_misrisk(conn, shift_id, reading.umbrella_id, number(1 - probability))
        shifts.update_readings(conn, shift_id, readings)
        occupancy = number(shifts.occupancy(conn, shift_id))
        halted = shift["status"] == "open" and occupancy > shift["risk_cap"] + 1e-9
        if halted:
            shifts.halt(conn, shift_id)
        result = {
            "shift_id": str(shift_id),
            "status": "halted" if halted else shift["status"],
            "halted": halted,
            "risk_cap": shift["risk_cap"], "occupancy": occupancy,
            "remaining_risk": number(shift["risk_cap"] - occupancy),
            "updated_umbrella_ids": ids,
            "pending_return_ids": shifts.pause_ids(conn, shift_id),
        }
        audit.record(conn, actor_id, "shift.measured", shift_id,
                     {"readings": len(ids), "halted": halted})
        return result


def confirm_dismantles(shift_id, data, actor_id):
    ids = sorted(set(data.umbrella_ids))
    with pool.connection() as conn:
        shift = shifts.retrieve(conn, shift_id, lock=True)
        if shift is None:
            raise Problem(404, "shift_missing", "Shift was not found.")
        updated = shifts.mark_dismantled(conn, shift_id, ids)
        occupancy = number(shifts.occupancy(conn, shift_id))
        result = {
            "shift_id": str(shift_id), "status": shift["status"],
            "risk_cap": shift["risk_cap"], "occupancy": occupancy,
            "remaining_risk": number(shift["risk_cap"] - occupancy),
            "dismantled_umbrella_ids": sorted(updated),
            "pending_return_ids": shifts.pause_ids(conn, shift_id),
        }
        audit.record(conn, actor_id, "shift.dismantled", shift_id, {"count": len(updated)})
        return result
