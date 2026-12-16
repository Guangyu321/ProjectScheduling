CREATE TABLE IF NOT EXISTS meta (
    scope_id CHAR(64),
    name VARCHAR(200),
    value LONGTEXT NOT NULL,
    PRIMARY KEY(scope_id, name)
);
CREATE TABLE IF NOT EXISTS runs (
    scope_id CHAR(64),
    id VARCHAR(64),
    request_key TEXT NOT NULL,
    payload_hash CHAR(64) NOT NULL,
    body LONGTEXT NOT NULL,
    state VARCHAR(32) NOT NULL,
    PRIMARY KEY(scope_id, id),
    UNIQUE(scope_id)
);
CREATE TABLE IF NOT EXISTS steps (
    scope_id CHAR(64),
    id VARCHAR(512),
    run_id VARCHAR(64) NOT NULL,
    body LONGTEXT NOT NULL,
    state VARCHAR(32) NOT NULL,
    PRIMARY KEY(scope_id, id),
    FOREIGN KEY(scope_id, run_id) REFERENCES runs(scope_id, id)
);
CREATE TABLE IF NOT EXISTS plates (
    scope_id CHAR(64),
    id VARCHAR(512),
    location VARCHAR(512) NOT NULL,
    certainty VARCHAR(32) NOT NULL,
    position_order INT NOT NULL,
    PRIMARY KEY(scope_id, id),
    INDEX(scope_id, location, position_order)
);
CREATE TABLE IF NOT EXISTS commands (
    scope_id CHAR(64),
    id VARCHAR(64),
    step_id VARCHAR(512) NOT NULL,
    state VARCHAR(32) NOT NULL,
    started DOUBLE NOT NULL,
    ended DOUBLE,
    resources LONGTEXT NOT NULL,
    result LONGTEXT,
    attempt INT NOT NULL,
    live TINYINT GENERATED ALWAYS AS (
        IF(
            state IN ('succeeded', 'not_started', 'cancelled'),
            NULL,
            1
        )
    ) STORED INVISIBLE,
    PRIMARY KEY(scope_id, id),
    UNIQUE(scope_id, step_id, attempt),
    UNIQUE(scope_id, step_id, live),
    FOREIGN KEY(scope_id, step_id) REFERENCES steps(scope_id, id)
);
CREATE TABLE IF NOT EXISTS locks (
    scope_id CHAR(64),
    resource VARCHAR(512),
    command_id VARCHAR(64) NOT NULL,
    PRIMARY KEY(scope_id, resource),
    FOREIGN KEY(scope_id, command_id) REFERENCES commands(scope_id, id)
);
CREATE TABLE IF NOT EXISTS alarms (
    scope_id CHAR(64),
    command_id VARCHAR(64),
    reason TEXT NOT NULL,
    state VARCHAR(32) NOT NULL,
    occurred_at VARCHAR(40) NOT NULL,
    PRIMARY KEY(scope_id, command_id),
    INDEX(scope_id, state, occurred_at),
    FOREIGN KEY(scope_id, command_id) REFERENCES commands(scope_id, id)
);
CREATE TABLE IF NOT EXISTS recovery_cases (
    scope_id CHAR(64),
    command_id VARCHAR(64),
    state VARCHAR(32) NOT NULL,
    decision VARCHAR(64),
    actor VARCHAR(100),
    reason TEXT NOT NULL,
    evidence LONGTEXT NOT NULL,
    PRIMARY KEY(scope_id, command_id),
    FOREIGN KEY(scope_id, command_id) REFERENCES commands(scope_id, id)
);
CREATE TABLE IF NOT EXISTS events (
    scope_id CHAR(64),
    seq BIGINT,
    utc VARCHAR(40) NOT NULL,
    sim_time DOUBLE NOT NULL,
    kind VARCHAR(80) NOT NULL,
    subject TEXT NOT NULL,
    body LONGTEXT NOT NULL,
    PRIMARY KEY(scope_id, seq),
    INDEX(scope_id, utc)
);
CREATE TABLE IF NOT EXISTS routes (
    scope_id CHAR(64),
    id VARCHAR(128),
    device_id VARCHAR(512) NOT NULL,
    payload_hash CHAR(64) NOT NULL,
    PRIMARY KEY(scope_id, id)
);
CREATE TABLE IF NOT EXISTS actions (
    scope_id CHAR(64),
    id VARCHAR(128),
    payload_hash CHAR(64) NOT NULL,
    step_id VARCHAR(512) NOT NULL,
    started DOUBLE NOT NULL,
    ended DOUBLE NOT NULL,
    fault VARCHAR(32) NOT NULL,
    result LONGTEXT NOT NULL,
    PRIMARY KEY(scope_id, id),
    INDEX(scope_id, step_id)
);
CREATE TABLE IF NOT EXISTS driver_commands (
    scope_id CHAR(64),
    id VARCHAR(128),
    payload_hash CHAR(64) NOT NULL,
    step_id VARCHAR(512) NOT NULL,
    started DOUBLE NOT NULL,
    body LONGTEXT NOT NULL,
    fault VARCHAR(32) NOT NULL,
    outcome VARCHAR(32) NOT NULL,
    PRIMARY KEY(scope_id, id),
    INDEX(scope_id, step_id)
);
CREATE TABLE IF NOT EXISTS batches (
    scope_id CHAR(64),
    session_id VARCHAR(64),
    runtime_id CHAR(64) NOT NULL,
    run_id VARCHAR(64) NOT NULL,
    created_at VARCHAR(40) NOT NULL,
    key_hash CHAR(64) NOT NULL,
    state VARCHAR(32) NOT NULL,
    body LONGTEXT NOT NULL,
    PRIMARY KEY(scope_id, session_id),
    UNIQUE(runtime_id),
    UNIQUE(scope_id, key_hash),
    INDEX(scope_id, created_at)
);
CREATE TABLE IF NOT EXISTS devices (
    scope_id CHAR(64),
    id VARCHAR(512),
    ordinal INT NOT NULL,
    body LONGTEXT NOT NULL,
    PRIMARY KEY(scope_id, id)
);
CREATE TABLE IF NOT EXISTS templates (
    scope_id CHAR(64),
    id VARCHAR(512),
    version BIGINT,
    body LONGTEXT NOT NULL,
    PRIMARY KEY(scope_id, id, version)
);
CREATE TABLE IF NOT EXISTS simulations (
    scope_id CHAR(64),
    id VARCHAR(512),
    version BIGINT,
    body LONGTEXT NOT NULL,
    PRIMARY KEY(scope_id, id, version)
);
CREATE TABLE IF NOT EXISTS composer_actions (
    seq BIGINT PRIMARY KEY AUTO_INCREMENT,
    scope_id CHAR(64) NOT NULL,
    utc VARCHAR(40) NOT NULL,
    actor VARCHAR(100) NOT NULL,
    operation VARCHAR(40) NOT NULL,
    body LONGTEXT NOT NULL,
    INDEX(scope_id, seq)
);