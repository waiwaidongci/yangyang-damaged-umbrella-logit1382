CREATE TABLE shifts (
    id uuid PRIMARY KEY,
    run_id uuid NOT NULL REFERENCES runs(id),
    status text NOT NULL DEFAULT 'open' CHECK (status IN ('open','halted')),
    risk_cap double precision NOT NULL CHECK (risk_cap >= 0 AND risk_cap <= 100),
    demands jsonb NOT NULL CHECK (jsonb_typeof(demands) = 'array'),
    readings jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(readings) = 'object'),
    created_by uuid NOT NULL REFERENCES users(id),
    request_key text,
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (created_by, request_key)
);
CREATE TABLE shift_orders (
    id uuid PRIMARY KEY,
    shift_id uuid NOT NULL REFERENCES shifts(id),
    umbrella_id text NOT NULL,
    frame_family text NOT NULL,
    misrisk double precision NOT NULL CHECK (misrisk >= 0 AND misrisk <= 1),
    demands integer NOT NULL CHECK (demands >= 0),
    state text NOT NULL DEFAULT 'pending' CHECK (state IN ('pending','paused','dismantled','returned')),
    dismantled boolean NOT NULL DEFAULT false,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);
-- An umbrella keeps at most one unreturned order per shift.
CREATE UNIQUE INDEX shift_orders_open_umbrella ON shift_orders (shift_id, umbrella_id) WHERE state <> 'returned';
CREATE INDEX shift_orders_shift ON shift_orders (shift_id, state);
CREATE TABLE shift_requests (
    id uuid PRIMARY KEY,
    shift_id uuid NOT NULL REFERENCES shifts(id),
    kind text NOT NULL CHECK (kind IN ('dispatch','return')),
    request_key text NOT NULL,
    payload jsonb NOT NULL,
    result jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (shift_id, kind, request_key)
);
