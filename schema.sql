-- Car Parking Slot Management System : MySQL 8.x schema (InnoDB, utf8mb4)
-- Follows the Database Design Document: 3NF tables, PK/FK/UNIQUE/CHECK constraints, indexes, views.
-- Run through init_db.py (it also adapts this file for SQLite when DB_BACKEND=sqlite).
-- v2 (Streamlit): parking_areas has latitude/longitude for the map; identity_verifications is the optional ID check.

CREATE TABLE users (
    user_id       INTEGER PRIMARY KEY AUTO_INCREMENT,
    full_name     VARCHAR(100) NOT NULL,
    email         VARCHAR(120) NOT NULL UNIQUE,
    phone         VARCHAR(15)  NULL,
    password_hash VARCHAR(255) NOT NULL,
    role          VARCHAR(20)  NOT NULL DEFAULT 'CUSTOMER'
                  CHECK (role IN ('ADMIN','PARKING_STAFF','CUSTOMER')),
    is_active     TINYINT      NOT NULL DEFAULT 1,
    created_at    DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE vehicles (
    vehicle_id      INTEGER PRIMARY KEY AUTO_INCREMENT,
    user_id         INT NOT NULL,
    registration_no VARCHAR(20) NOT NULL UNIQUE,
    vehicle_type    VARCHAR(10) NOT NULL CHECK (vehicle_type IN ('CAR','BIKE','VAN','OTHER')),
    model           VARCHAR(80) NULL,
    colour          VARCHAR(30) NULL,
    is_active       TINYINT NOT NULL DEFAULT 1,
    created_at      DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT fk_vehicle_user FOREIGN KEY (user_id) REFERENCES users (user_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE parking_areas (
    area_id     INTEGER PRIMARY KEY AUTO_INCREMENT,
    area_name   VARCHAR(100) NOT NULL UNIQUE,
    location    VARCHAR(150) NULL,
    description TEXT NULL,
    latitude    DECIMAL(9,6) NULL CHECK (latitude  IS NULL OR latitude  BETWEEN -90  AND 90),
    longitude   DECIMAL(9,6) NULL CHECK (longitude IS NULL OR longitude BETWEEN -180 AND 180),
    is_active   TINYINT NOT NULL DEFAULT 1
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE parking_slots (
    slot_id     INTEGER PRIMARY KEY AUTO_INCREMENT,
    area_id     INT NOT NULL,
    slot_number VARCHAR(20) NOT NULL,
    slot_type   VARCHAR(12) NOT NULL DEFAULT 'REGULAR'
                CHECK (slot_type IN ('REGULAR','RESERVED','ACCESSIBLE','EV')),
    vehicle_type VARCHAR(10) NOT NULL DEFAULT 'CAR'
                CHECK (vehicle_type IN ('CAR','BIKE','VAN','OTHER')),
    slot_status VARCHAR(12) NOT NULL DEFAULT 'AVAILABLE'
                CHECK (slot_status IN ('AVAILABLE','OCCUPIED','RESERVED','MAINTENANCE')),
    is_active   TINYINT NOT NULL DEFAULT 1,
    CONSTRAINT fk_slot_area FOREIGN KEY (area_id) REFERENCES parking_areas (area_id),
    CONSTRAINT uq_slot_area_number UNIQUE (area_id, slot_number)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE tariffs (
    tariff_id      INTEGER PRIMARY KEY AUTO_INCREMENT,
    vehicle_type   VARCHAR(10) NOT NULL UNIQUE CHECK (vehicle_type IN ('CAR','BIKE','VAN','OTHER')),
    rate_per_hour  DECIMAL(10,2) NOT NULL CHECK (rate_per_hour > 0),
    daily_max      DECIMAL(10,2) NOT NULL CHECK (daily_max > 0),
    grace_minutes  INT NOT NULL DEFAULT 10 CHECK (grace_minutes >= 0),
    updated_at     DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE reservations (
    reservation_id INTEGER PRIMARY KEY AUTO_INCREMENT,
    user_id        INT NOT NULL,
    vehicle_id     INT NOT NULL,
    slot_id        INT NOT NULL,
    start_time     DATETIME NOT NULL,
    end_time       DATETIME NOT NULL,
    status         VARCHAR(12) NOT NULL DEFAULT 'BOOKED'
                   CHECK (status IN ('BOOKED','CHECKED_IN','COMPLETED','CANCELLED','NO_SHOW')),
    created_at     DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT fk_res_user    FOREIGN KEY (user_id)    REFERENCES users (user_id),
    CONSTRAINT fk_res_vehicle FOREIGN KEY (vehicle_id) REFERENCES vehicles (vehicle_id),
    CONSTRAINT fk_res_slot    FOREIGN KEY (slot_id)    REFERENCES parking_slots (slot_id),
    CONSTRAINT chk_res_period CHECK (end_time > start_time)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- active_slot_key / active_vehicle_key are generated columns that are non-NULL only while a session
-- is ACTIVE.  Their UNIQUE constraints make it impossible, at database level, for one slot (or one
-- vehicle) to have two active sessions at once.
CREATE TABLE parking_sessions (
    session_id     INTEGER PRIMARY KEY AUTO_INCREMENT,
    ticket_no      VARCHAR(20) NULL UNIQUE,
    vehicle_id     INT NOT NULL,
    slot_id        INT NOT NULL,
    user_id        INT NOT NULL,
    reservation_id INT NULL,
    tariff_id      INT NULL,
    created_by     INT NULL,
    entry_time     DATETIME NOT NULL,
    exit_time      DATETIME NULL,
    total_amount   DECIMAL(10,2) NULL,
    session_status VARCHAR(12) NOT NULL DEFAULT 'ACTIVE'
                   CHECK (session_status IN ('ACTIVE','COMPLETED','CANCELLED')),
    active_slot_key INT GENERATED ALWAYS AS
        (CASE WHEN session_status = 'ACTIVE' THEN slot_id ELSE NULL END) STORED,
    active_vehicle_key INT GENERATED ALWAYS AS
        (CASE WHEN session_status = 'ACTIVE' THEN vehicle_id ELSE NULL END) STORED,
    CONSTRAINT fk_sess_vehicle FOREIGN KEY (vehicle_id)     REFERENCES vehicles (vehicle_id),
    CONSTRAINT fk_sess_slot    FOREIGN KEY (slot_id)        REFERENCES parking_slots (slot_id),
    CONSTRAINT fk_sess_user    FOREIGN KEY (user_id)        REFERENCES users (user_id),
    CONSTRAINT fk_sess_res     FOREIGN KEY (reservation_id) REFERENCES reservations (reservation_id),
    CONSTRAINT fk_sess_tariff  FOREIGN KEY (tariff_id)      REFERENCES tariffs (tariff_id),
    CONSTRAINT fk_sess_staff   FOREIGN KEY (created_by)     REFERENCES users (user_id),
    CONSTRAINT chk_sess_time   CHECK (exit_time IS NULL OR exit_time >= entry_time),
    CONSTRAINT uq_active_slot    UNIQUE (active_slot_key),
    CONSTRAINT uq_active_vehicle UNIQUE (active_vehicle_key)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE payments (
    payment_id            INTEGER PRIMARY KEY AUTO_INCREMENT,
    session_id            INT NOT NULL,
    amount                DECIMAL(10,2) NOT NULL CHECK (amount >= 0),
    payment_method        VARCHAR(10) NOT NULL CHECK (payment_method IN ('CASH','CARD','UPI','OTHER')),
    payment_status        VARCHAR(10) NOT NULL DEFAULT 'PENDING'
                          CHECK (payment_status IN ('PENDING','SUCCESS','FAILED','REFUNDED')),
    transaction_reference VARCHAR(100) NULL,
    transaction_date      DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT fk_pay_session FOREIGN KEY (session_id) REFERENCES parking_sessions (session_id),
    CONSTRAINT uq_pay_session UNIQUE (session_id)          -- one payment per ticket (FR-9)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE receipts (
    receipt_id     INTEGER PRIMARY KEY AUTO_INCREMENT,
    payment_id     INT NOT NULL,
    receipt_number VARCHAR(30) NOT NULL UNIQUE,
    issue_date     DATETIME NOT NULL,
    total_amount   DECIMAL(10,2) NOT NULL,
    CONSTRAINT fk_rcpt_payment FOREIGN KEY (payment_id) REFERENCES payments (payment_id),
    CONSTRAINT uq_rcpt_payment UNIQUE (payment_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE audit_logs (
    log_id     INTEGER PRIMARY KEY AUTO_INCREMENT,
    user_id    INT NULL,
    action     VARCHAR(50) NOT NULL,
    entity     VARCHAR(40) NOT NULL,
    entity_id  INT NULL,
    details    TEXT NULL,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT fk_audit_user FOREIGN KEY (user_id) REFERENCES users (user_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- OPTIONAL identity verification (Aadhaar or another ID).  The FULL ID number is never stored: only the
-- document type and its last 4 characters.  status: PENDING_REVIEW -> VERIFIED / REJECTED; a user with no
-- row simply has not provided an ID (nothing in the system requires one unless REQUIRE_ID_FOR_RESERVATION=1).
CREATE TABLE identity_verifications (
    verification_id INTEGER PRIMARY KEY AUTO_INCREMENT,
    user_id         INT NOT NULL UNIQUE,
    id_type         VARCHAR(20) NOT NULL CHECK (id_type IN ('AADHAAR','DRIVING_LICENCE','VOTER_ID','PAN','PASSPORT')),
    id_last4        VARCHAR(4)  NOT NULL,
    name_on_id      VARCHAR(100) NULL,
    status          VARCHAR(15) NOT NULL DEFAULT 'PENDING_REVIEW'
                    CHECK (status IN ('PENDING_REVIEW','VERIFIED','REJECTED')),
    method          VARCHAR(20) NOT NULL DEFAULT 'CHECKSUM'
                    CHECK (method IN ('CHECKSUM','STAFF_IN_PERSON','PROVIDER')),
    reviewed_by     INT NULL,
    reviewed_at     DATETIME NULL,
    review_note     VARCHAR(200) NULL,
    submitted_at    DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT fk_idv_user     FOREIGN KEY (user_id)     REFERENCES users (user_id),
    CONSTRAINT fk_idv_reviewer FOREIGN KEY (reviewed_by) REFERENCES users (user_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- Indexes (primary keys and UNIQUE constraints are indexed automatically)
CREATE INDEX idx_vehicle_owner      ON vehicles (user_id);
CREATE INDEX idx_slot_area_status   ON parking_slots (area_id, slot_status);
CREATE INDEX idx_session_vehicle    ON parking_sessions (vehicle_id, entry_time);
CREATE INDEX idx_session_status     ON parking_sessions (session_status, entry_time);
CREATE INDEX idx_session_user       ON parking_sessions (user_id);
CREATE INDEX idx_payment_session    ON payments (session_id, payment_status);
CREATE INDEX idx_res_slot_time      ON reservations (slot_id, start_time, end_time);
CREATE INDEX idx_res_user           ON reservations (user_id, status);
CREATE INDEX idx_audit_created      ON audit_logs (created_at);

-- Views
CREATE VIEW v_available_slots AS
    SELECT s.slot_id, a.area_name, s.slot_number, s.slot_type, s.vehicle_type
    FROM parking_slots s JOIN parking_areas a ON a.area_id = s.area_id
    WHERE s.is_active = 1 AND a.is_active = 1 AND s.slot_status = 'AVAILABLE';

CREATE VIEW v_active_sessions AS
    SELECT ps.session_id, ps.ticket_no, v.registration_no, v.vehicle_type,
           a.area_name, s.slot_number, ps.entry_time
    FROM parking_sessions ps
    JOIN vehicles v       ON v.vehicle_id = ps.vehicle_id
    JOIN parking_slots s  ON s.slot_id = ps.slot_id
    JOIN parking_areas a  ON a.area_id = s.area_id
    WHERE ps.session_status = 'ACTIVE';

CREATE VIEW v_daily_revenue AS
    SELECT DATE(transaction_date) AS pay_date, COUNT(*) AS payments, SUM(amount) AS revenue
    FROM payments WHERE payment_status = 'SUCCESS'
    GROUP BY DATE(transaction_date);

CREATE VIEW v_parking_history AS
    SELECT ps.session_id, ps.ticket_no, v.registration_no, a.area_name, s.slot_number,
           ps.entry_time, ps.exit_time, ps.total_amount
    FROM parking_sessions ps
    JOIN vehicles v       ON v.vehicle_id = ps.vehicle_id
    JOIN parking_slots s  ON s.slot_id = ps.slot_id
    JOIN parking_areas a  ON a.area_id = s.area_id
    WHERE ps.session_status = 'COMPLETED';

-- Free / total slots per area and vehicle type: feeds the map markers (maps.py).
CREATE VIEW v_area_availability AS
    SELECT a.area_id, a.area_name, a.location, a.latitude, a.longitude, s.vehicle_type,
           COUNT(*) AS total_slots,
           SUM(CASE WHEN s.slot_status = 'AVAILABLE' THEN 1 ELSE 0 END) AS free_slots
    FROM parking_areas a JOIN parking_slots s ON s.area_id = a.area_id
    WHERE a.is_active = 1 AND s.is_active = 1
    GROUP BY a.area_id, a.area_name, a.location, a.latitude, a.longitude, s.vehicle_type;
