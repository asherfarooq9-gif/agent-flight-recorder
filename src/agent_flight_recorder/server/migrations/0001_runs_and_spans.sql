-- One row per agent run. Rebuilt from its spans each time a batch arrives, so list and compare
-- pages never have to add up spans.
CREATE TABLE runs (
    trace_id        text PRIMARY KEY CHECK (length(trace_id) = 32),
    first_span_at   timestamptz NOT NULL,
    last_span_at    timestamptz NOT NULL,
    service_name    text,
    agent_name      text,
    agent_version   text,
    scenario_id     text,
    trial           integer,
    status          text NOT NULL DEFAULT 'incomplete'
                    CHECK (status IN ('incomplete', 'ok', 'error')),
    score           double precision,
    duration_ms     double precision NOT NULL DEFAULT 0,
    span_count      integer NOT NULL DEFAULT 0,
    model_calls     integer NOT NULL DEFAULT 0,
    tool_calls      integer NOT NULL DEFAULT 0,
    error_count     integer NOT NULL DEFAULT 0,
    input_tokens    bigint NOT NULL DEFAULT 0,
    output_tokens   bigint NOT NULL DEFAULT 0,
    cost_usd        numeric(18, 9),          -- NULL means "some call had no known price"
    unpriced_calls  integer NOT NULL DEFAULT 0,
    finding_count   integer NOT NULL DEFAULT 0,
    findings        jsonb NOT NULL DEFAULT '[]'
);

-- Newest runs first, and the cursor for the next page. Evidence: reports/explain.md
CREATE INDEX runs_recent ON runs (first_span_at DESC, trace_id DESC);
CREATE INDEX runs_flagged ON runs (first_span_at DESC, trace_id DESC) WHERE finding_count > 0;
-- Results of one agent version, latest attempt of each trial first.
CREATE INDEX runs_version_results
    ON runs (agent_name, agent_version, scenario_id, trial, first_span_at DESC);

-- One partition per day, so deleting old data is a quick DROP TABLE and not a slow DELETE.
CREATE TABLE spans (
    trace_id        text NOT NULL,
    span_id         text NOT NULL,
    parent_span_id  text,
    name            text NOT NULL,
    operation       text,
    start_time      timestamptz NOT NULL,
    end_time        timestamptz NOT NULL,
    is_error        boolean NOT NULL,
    status_message  text,
    error_type      text,
    service_name    text,
    agent_name      text,
    agent_version   text,
    scenario_id     text,
    trial           integer,
    score           double precision,
    model           text,
    input_tokens    bigint,
    output_tokens   bigint,
    cached_tokens   bigint,
    cost_usd        numeric(18, 9),
    price_version   text,
    tool_name       text,
    tool_signature  text,
    attributes      jsonb NOT NULL,
    events          jsonb NOT NULL,
    -- Makes a resent batch harmless. Its leading trace_id also serves "all spans of one run".
    -- PostgreSQL requires the partition column to be part of the key.
    PRIMARY KEY (trace_id, span_id, start_time)
) PARTITION BY RANGE (start_time);
