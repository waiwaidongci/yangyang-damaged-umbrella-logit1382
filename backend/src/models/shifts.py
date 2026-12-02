from uuid import uuid4

from psycopg.types.json import Jsonb


SHIFT = "id, run_id, status, risk_cap, demands, readings, created_by, request_key, created_at"
# Orders that still weigh on the shift risk budget: dismantled umbrellas always
# count; pending or paused ones count until the bench confirms their return.
OCCUPYING = "state <> 'returned' OR dismantled"


def create(conn, run_id, risk_cap, demands, actor, key):
    created = conn.execute(
        f"""INSERT INTO shifts(id,run_id,risk_cap,demands,created_by,request_key)
        VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT(created_by,request_key) DO NOTHING RETURNING {SHIFT}""",
        (uuid4(), run_id, risk_cap, Jsonb(demands), actor, key),
    ).fetchone()
    if created:
        return created, True
    return conn.execute(f"SELECT {SHIFT} FROM shifts WHERE created_by=%s AND request_key=%s", (actor, key)).fetchone(), False


def retrieve(conn, shift_id, lock=False):
    statement = f"SELECT {SHIFT} FROM shifts WHERE id=%s"
    if lock:
        statement += " FOR UPDATE"
    return conn.execute(statement, (shift_id,)).fetchone()


def update_demands(conn, shift_id, demands):
    conn.execute("UPDATE shifts SET demands=%s WHERE id=%s", (Jsonb(demands), shift_id))


def update_readings(conn, shift_id, readings):
    conn.execute("UPDATE shifts SET readings=%s WHERE id=%s", (Jsonb(readings), shift_id))


def halt(conn, shift_id):
    conn.execute("UPDATE shifts SET status='halted' WHERE id=%s", (shift_id,))
    conn.execute(
        "UPDATE shift_orders SET state='paused', updated_at=now() WHERE shift_id=%s AND state='pending'",
        (shift_id,),
    )


def insert_order(conn, shift_id, order):
    conn.execute(
        """INSERT INTO shift_orders(id,shift_id,umbrella_id,frame_family,misrisk,demands)
        VALUES (%s,%s,%s,%s,%s,%s)""",
        (uuid4(), shift_id, order["umbrella_id"], order["frame_family"], order["misrisk"], order["demands"]),
    )


def orders(conn, shift_id):
    return conn.execute(
        """SELECT umbrella_id, frame_family, misrisk, demands, state, dismantled, created_at, updated_at
        FROM shift_orders WHERE shift_id=%s ORDER BY created_at, umbrella_id""", (shift_id,),
    ).fetchall()


def open_order(conn, shift_id, umbrella_id):
    return conn.execute(
        "SELECT * FROM shift_orders WHERE shift_id=%s AND umbrella_id=%s AND state<>'returned'",
        (shift_id, umbrella_id),
    ).fetchone()


def occupancy(conn, shift_id):
    return conn.execute(
        f"SELECT COALESCE(SUM(misrisk),0) AS risk FROM shift_orders WHERE shift_id=%s AND ({OCCUPYING})",
        (shift_id,),
    ).fetchone()["risk"]


def pause_ids(conn, shift_id):
    return [row["umbrella_id"] for row in conn.execute(
        "SELECT umbrella_id FROM shift_orders WHERE shift_id=%s AND state='paused' ORDER BY umbrella_id",
        (shift_id,),
    )]


def mark_returned(conn, order_id):
    conn.execute("UPDATE shift_orders SET state='returned', updated_at=now() WHERE id=%s", (order_id,))


def mark_dismantled(conn, shift_id, umbrella_ids):
    return [row["umbrella_id"] for row in conn.execute(
        """UPDATE shift_orders SET state='dismantled', dismantled=true, updated_at=now()
        WHERE shift_id=%s AND umbrella_id = ANY(%s) AND state IN ('pending','paused') RETURNING umbrella_id""",
        (shift_id, umbrella_ids),
    )]


def update_misrisk(conn, shift_id, umbrella_id, misrisk):
    conn.execute(
        f"""UPDATE shift_orders SET misrisk=%s, updated_at=now()
        WHERE shift_id=%s AND umbrella_id=%s AND ({OCCUPYING})""",
        (misrisk, shift_id, umbrella_id),
    )


def find_request(conn, shift_id, kind, key):
    return conn.execute(
        "SELECT payload, result FROM shift_requests WHERE shift_id=%s AND kind=%s AND request_key=%s",
        (shift_id, kind, key),
    ).fetchone()


def save_request(conn, shift_id, kind, key, payload, result):
    conn.execute(
        "INSERT INTO shift_requests(id,shift_id,kind,request_key,payload,result) VALUES (%s,%s,%s,%s,%s,%s)",
        (uuid4(), shift_id, kind, key, Jsonb(payload), Jsonb(result)),
    )
