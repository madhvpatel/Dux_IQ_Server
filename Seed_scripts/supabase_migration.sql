-- =============================================================
-- DUX IQ — Supabase Migration
-- Run this file first in Supabase SQL Editor (Schema tab or SQL Editor)
-- Then run the seed files in order:
--   1. dummy_data_insert_90days.sql   (merchant SP0000000005346 — Aarav Supermart)
--   2. seed_sharma_merchant_90days.sql (merchant 200123456789012 — Sharma)
-- =============================================================

-- 1. chat_sessions
CREATE TABLE IF NOT EXISTS chat_sessions (
    chat_id SERIAL PRIMARY KEY,
    source TEXT,
    event_source TEXT,
    terminal_id VARCHAR(50),
    merchant_id VARCHAR(100),
    ticket_id VARCHAR(100),
    rating SMALLINT,
    created_at TIMESTAMP WITHOUT TIME ZONE DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_chat_sessions_tid_mid ON chat_sessions(terminal_id, merchant_id);

-- 2. chat_messages
CREATE TABLE IF NOT EXISTS chat_messages (
    message_id SERIAL PRIMARY KEY,
    chat_id INTEGER NOT NULL REFERENCES chat_sessions(chat_id) ON DELETE CASCADE,
    sender VARCHAR(10) NOT NULL,
    request TEXT,
    response TEXT,
    recommend_questions TEXT,
    created_at TIMESTAMP WITHOUT TIME ZONE DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_chat_messages_chat_id ON chat_messages(chat_id);

-- 3. dsn_master
CREATE TABLE IF NOT EXISTS dsn_master (
    id SERIAL NOT NULL,
    device_serial_number VARCHAR NOT NULL PRIMARY KEY,
    device_type VARCHAR,
    device_model_type TEXT,
    device_status BOOLEAN,
    created_by TEXT,
    created_date TIMESTAMP WITHOUT TIME ZONE DEFAULT CURRENT_TIMESTAMP,
    modified_by TEXT,
    modified_date TIMESTAMP WITHOUT TIME ZONE DEFAULT CURRENT_TIMESTAMP
);

-- 4. mid_master
CREATE TABLE IF NOT EXISTS mid_master (
    id BIGSERIAL PRIMARY KEY,
    merchant_id VARCHAR(20) NOT NULL UNIQUE,
    merchant_name VARCHAR,
    merchant_dba_name VARCHAR,
    merchant_category_code NUMERIC,
    merchant_category_code_descr VARCHAR,
    email_id VARCHAR,
    mobile_number VARCHAR,
    merchant_status VARCHAR,
    merchant_legal_name VARCHAR,
    merchant_contact_name VARCHAR,
    one_time_limit NUMERIC,
    monthly_limit NUMERIC,
    daily_limit NUMERIC,
    establishment_date DATE,
    business_type VARCHAR,
    sales_person_name VARCHAR,
    sales_person_email_id VARCHAR,
    sales_person_contact_number VARCHAR,
    gst_number VARCHAR,
    permanent_account_number VARCHAR,
    contact_person_name VARCHAR,
    website_url VARCHAR,
    ifsc VARCHAR,
    bank_name VARCHAR,
    account_holder_name VARCHAR,
    account_type VARCHAR,
    bank_account_number VARCHAR,
    authorised_signer_name VARCHAR,
    authorised_signer_date_of_birth VARCHAR,
    created_by VARCHAR,
    created_date TIMESTAMP WITHOUT TIME ZONE DEFAULT CURRENT_TIMESTAMP
);

-- 5. pos_transaction_details
CREATE TABLE IF NOT EXISTS pos_transaction_details (
    terminal_id VARCHAR,
    merchant_id VARCHAR,
    card_number VARCHAR,
    sale_amount NUMERIC(12,2),
    tip_amount NUMERIC,
    amount NUMERIC(12,2),
    retrieval_reference_number VARCHAR,
    response_code VARCHAR,
    response_description VARCHAR,
    transaction_date TIMESTAMP WITHOUT TIME ZONE,
    message_type_indicator VARCHAR,
    transaction_type VARCHAR,
    batch_number VARCHAR,
    pos_entry_mode VARCHAR,
    emi_rrn VARCHAR,
    emi_transaction_status VARCHAR,
    emi_transaction_reference_num VARCHAR,
    emi_tenure VARCHAR,
    invoice_number VARCHAR,
    system_trace_audit_number VARCHAR,
    transaction_id VARCHAR,
    ip_address VARCHAR,
    card_holder_name VARCHAR,
    app_version VARCHAR,
    card_type VARCHAR,
    app_name VARCHAR,
    device_serial_number VARCHAR,
    inserted_date_time TIMESTAMP WITHOUT TIME ZONE,
    currency VARCHAR,
    request_date_time TIMESTAMP WITHOUT TIME ZONE,
    response_date_time TIMESTAMP WITHOUT TIME ZONE,
    merchant_category_code NUMERIC,
    card_sequence_number VARCHAR,
    card_type_identifier VARCHAR,
    emi_card_type VARCHAR,
    bill_number VARCHAR,
    host_name VARCHAR,
    dcc_amount VARCHAR,
    dcc_indicator VARCHAR,
    payment_channel VARCHAR,
    pos_application_id VARCHAR,
    settlement_status VARCHAR
);

-- 6. response_code_error_details
CREATE TABLE IF NOT EXISTS response_code_error_details (
    id SERIAL PRIMARY KEY,
    response_code VARCHAR(10),
    response_description TEXT,
    response_detail TEXT,
    merchant_q_1 TEXT,
    merchant_q_2 TEXT,
    merchant_q_3 TEXT
);

-- 7. settlement_charges
CREATE TABLE IF NOT EXISTS settlement_charges (
    id BIGSERIAL PRIMARY KEY,
    merchant_id VARCHAR(15),
    terminal_id VARCHAR(8),
    fee_type VARCHAR(4),
    fee_date DATE,
    fee_amount NUMERIC(20,2),
    payment_date DATE,
    igst NUMERIC(9,2),
    sgst NUMERIC(9,2),
    cgst NUMERIC(9,2),
    remarks TEXT,
    processing_date DATE,
    reject_reason TEXT
);

-- 8. settlement_details
CREATE TABLE IF NOT EXISTS settlement_details (
    id BIGSERIAL PRIMARY KEY,
    merchant_id VARCHAR(15) NOT NULL,
    terminal_id VARCHAR(8),
    payment_date DATE,
    statement_date DATE,
    settlement_time TIMESTAMP WITHOUT TIME ZONE,
    total_txn_count INTEGER,
    sale_txn_count INTEGER,
    refund_txn_count INTEGER,
    void_txn_count INTEGER,
    failed_txn_count INTEGER,
    sale_amount NUMERIC(15,2),
    refund_amount NUMERIC(15,2),
    void_amount NUMERIC(15,2),
    failed_amount NUMERIC(15,2),
    mdr_fixed NUMERIC(15,2),
    mdr_percent NUMERIC(15,2),
    merchant_discount_fee NUMERIC(15,2),
    mdr_igst NUMERIC(15,2),
    mdr_sgst NUMERIC(15,2),
    mdr_cgst NUMERIC(15,2),
    mdr_cess NUMERIC(15,2),
    mdr_share_fixed NUMERIC(15,2),
    mdr_share_percent NUMERIC(15,2),
    mdr_share_amount NUMERIC(15,2),
    bank_fee NUMERIC(15,2),
    bank_fee_igst NUMERIC(15,2),
    bank_fee_sgst NUMERIC(15,2),
    bank_fee_cgst NUMERIC(15,2),
    bank_fee_cess NUMERIC(15,2),
    bank_net_amount NUMERIC(15,2),
    provider_fee_fixed NUMERIC(15,2),
    provider_fee_percent NUMERIC(15,2),
    provider_discount_fee NUMERIC(15,2),
    provider_fee_igst NUMERIC(15,2),
    provider_fee_sgst NUMERIC(15,2),
    provider_fee_cgst NUMERIC(15,2),
    provider_fee_cess NUMERIC(15,2),
    provider_net_amount NUMERIC(15,2),
    surcharge_fixed NUMERIC(15,2),
    surcharge_percent NUMERIC(15,2),
    surcharge_amount NUMERIC(15,2),
    settlement_currency VARCHAR(3),
    settlement_amount NUMERIC(15,2),
    merchant_net_amount NUMERIC(15,2),
    remarks TEXT
);

-- 9. soundbox_disconnectivity_log
CREATE TABLE IF NOT EXISTS soundbox_disconnectivity_log (
    id BIGSERIAL PRIMARY KEY,
    serial_number TEXT,
    merchant_id TEXT,
    terminal_id TEXT,
    mqttconstatus TEXT,
    reason TEXT,
    requestdata JSONB,
    created_date TIMESTAMP WITHOUT TIME ZONE,
    p_date DATE DEFAULT CURRENT_DATE
);

CREATE INDEX IF NOT EXISTS idx_reason ON soundbox_disconnectivity_log(reason);
CREATE INDEX IF NOT EXISTS idx_soundbox_disconnectivity_log ON soundbox_disconnectivity_log(mqttconstatus, created_date, serial_number);
CREATE INDEX IF NOT EXISTS idx_soundbox_disconnectivity_log_serial_no_tid ON soundbox_disconnectivity_log(serial_number, terminal_id);

-- 10. soundbox_health_log
CREATE TABLE IF NOT EXISTS soundbox_health_log (
    id BIGSERIAL PRIMARY KEY,
    merchant_id TEXT,
    terminal_id TEXT,
    serial_number TEXT,
    network_status TEXT,
    battery_health TEXT,
    app_version TEXT,
    charging_status TEXT,
    charging_datetime TEXT,
    device_on_off TEXT,
    device_status_datetime TEXT,
    external_memory TEXT,
    internal_memory TEXT,
    created_date TIMESTAMP WITHOUT TIME ZONE DEFAULT CURRENT_TIMESTAMP,
    p_date DATE DEFAULT CURRENT_DATE
);

CREATE INDEX IF NOT EXISTS idx_battery_health ON soundbox_health_log(battery_health);
CREATE INDEX IF NOT EXISTS idx_device_on_off_device_status_datetime ON soundbox_health_log(device_on_off, device_status_datetime);
CREATE INDEX IF NOT EXISTS idx_soundbox_health_log_sn_date ON soundbox_health_log(serial_number, created_date);
CREATE INDEX IF NOT EXISTS idx_soundbox_health_log_serial_no_tid ON soundbox_health_log(serial_number, terminal_id);

-- 11. tid_dsn_mapping
CREATE TABLE IF NOT EXISTS tid_dsn_mapping (
    id BIGSERIAL PRIMARY KEY,
    terminal_id VARCHAR(8) NOT NULL,
    merchant_id VARCHAR(20) NOT NULL,
    device_serial_number VARCHAR NOT NULL,
    application_id INTEGER,
    application_name VARCHAR,
    created_by VARCHAR,
    created_date TIMESTAMP WITHOUT TIME ZONE DEFAULT CURRENT_TIMESTAMP,
    modified_by VARCHAR,
    modified_date TIMESTAMP WITHOUT TIME ZONE DEFAULT CURRENT_TIMESTAMP
);

-- 12. tid_features_master
CREATE TABLE IF NOT EXISTS tid_features_master (
    id BIGSERIAL PRIMARY KEY,
    merchant_id TEXT,
    terminal_id TEXT UNIQUE,
    batch_summary_enabled BOOLEAN DEFAULT FALSE,
    detail_report_enabled BOOLEAN DEFAULT FALSE,
    settlement_enabled BOOLEAN DEFAULT FALSE,
    force_settlement_enabled BOOLEAN DEFAULT FALSE,
    bharat_qr_report_enabled BOOLEAN DEFAULT FALSE,
    preauth_report_enabled BOOLEAN DEFAULT FALSE,
    last_batch_summary_enabled BOOLEAN DEFAULT FALSE,
    sale_enabled BOOLEAN DEFAULT FALSE,
    void_enabled BOOLEAN DEFAULT FALSE,
    refund_enabled BOOLEAN DEFAULT FALSE,
    pre_auth_enabled BOOLEAN DEFAULT FALSE,
    auth_completion_enabled BOOLEAN DEFAULT FALSE,
    contactless_enabled BOOLEAN DEFAULT FALSE,
    magstripe_enabled BOOLEAN DEFAULT FALSE,
    fallback_enabled BOOLEAN DEFAULT FALSE,
    moto_enabled BOOLEAN DEFAULT FALSE,
    upi_enabled BOOLEAN DEFAULT FALSE,
    sms_pay_enabled BOOLEAN DEFAULT FALSE,
    cash_at_pos_enabled BOOLEAN DEFAULT FALSE,
    pay_by_points_enabled BOOLEAN DEFAULT FALSE,
    visa_enabled BOOLEAN DEFAULT FALSE,
    mastercard_enabled BOOLEAN DEFAULT FALSE,
    rupay_enabled BOOLEAN DEFAULT FALSE,
    amex_enabled BOOLEAN DEFAULT FALSE,
    diners_enabled BOOLEAN DEFAULT FALSE,
    unionpay_enabled BOOLEAN DEFAULT FALSE,
    jcb_enabled BOOLEAN DEFAULT FALSE,
    maestro_enabled BOOLEAN DEFAULT FALSE,
    emi_enabled BOOLEAN DEFAULT FALSE,
    dc_emi_enabled BOOLEAN DEFAULT FALSE,
    cc_emi_enabled BOOLEAN DEFAULT FALSE,
    brand_dc_emi_enabled BOOLEAN DEFAULT FALSE,
    brand_cc_emi_enabled BOOLEAN DEFAULT FALSE,
    bharat_qr_enabled BOOLEAN DEFAULT FALSE,
    any_receipt_enabled BOOLEAN DEFAULT FALSE,
    last_receipt_enabled BOOLEAN DEFAULT FALSE,
    default_charge_slip_enabled BOOLEAN DEFAULT FALSE,
    tip_enabled BOOLEAN DEFAULT FALSE,
    dcc_enabled BOOLEAN DEFAULT FALSE,
    international_card_enabled BOOLEAN DEFAULT FALSE,
    dual_mode_enabled BOOLEAN DEFAULT FALSE,
    static_qr_notification_enabled BOOLEAN DEFAULT FALSE,
    block_cc_enabled BOOLEAN DEFAULT FALSE,
    block_dc_enabled BOOLEAN DEFAULT FALSE,
    block_prepaid_enabled BOOLEAN DEFAULT FALSE,
    integration_mode_enabled BOOLEAN DEFAULT FALSE,
    app_to_app_enabled BOOLEAN DEFAULT FALSE,
    usb_enabled BOOLEAN DEFAULT FALSE,
    cloud_enabled BOOLEAN DEFAULT FALSE,
    foreground_enabled BOOLEAN DEFAULT FALSE,
    clear_reversal_enabled BOOLEAN DEFAULT FALSE,
    load_money_enabled BOOLEAN DEFAULT FALSE,
    order_id_enabled BOOLEAN DEFAULT FALSE,
    planet_enabled BOOLEAN DEFAULT FALSE,
    hitachi_enabled BOOLEAN DEFAULT FALSE,
    pluxee_enabled BOOLEAN DEFAULT FALSE,
    auto_settlement_enabled BOOLEAN DEFAULT FALSE,
    created_by TEXT,
    created_date TIMESTAMP WITHOUT TIME ZONE DEFAULT CURRENT_TIMESTAMP,
    modified_by TEXT,
    modified_date TIMESTAMP WITHOUT TIME ZONE
);

CREATE INDEX IF NOT EXISTS idx_tid_features_master_tid ON tid_features_master(terminal_id);

-- 13. tid_master
CREATE TABLE IF NOT EXISTS tid_master (
    terminal_id VARCHAR(8) PRIMARY KEY,
    merchant_id VARCHAR(20) NOT NULL,
    terminal_type VARCHAR,
    terminal_model VARCHAR,
    terminal_status VARCHAR,
    virtual_payment_address VARCHAR,
    state_code CHARACTER(2),
    state_name VARCHAR,
    city VARCHAR,
    pincode NUMERIC,
    address VARCHAR,
    soundbox_language CHARACTER(2),
    created_by VARCHAR,
    created_date TIMESTAMP WITHOUT TIME ZONE DEFAULT CURRENT_TIMESTAMP,
    modified_date TIMESTAMP WITHOUT TIME ZONE DEFAULT CURRENT_TIMESTAMP,
    modified_by VARCHAR,
    last_heart_beat TIMESTAMP WITHOUT TIME ZONE,
    id BIGINT GENERATED BY DEFAULT AS IDENTITY
);

-- 14. transaction_trends
CREATE TABLE IF NOT EXISTS transaction_trends (
    id BIGSERIAL PRIMARY KEY,
    merchant_id VARCHAR(15) NOT NULL,
    terminal_id VARCHAR(8),
    txn_date DATE NOT NULL,
    total_txn_count INTEGER DEFAULT 0,
    total_txn_amount NUMERIC(14,2) DEFAULT 0,
    success_txn_count INTEGER DEFAULT 0,
    success_txn_amount NUMERIC(14,2) DEFAULT 0,
    failed_txn_count INTEGER DEFAULT 0,
    failed_txn_amount NUMERIC(14,2) DEFAULT 0,
    reversal_count INTEGER DEFAULT 0,
    reversal_amount NUMERIC(14,2) DEFAULT 0,
    card_txn_count INTEGER DEFAULT 0,
    card_txn_amount NUMERIC(14,2) DEFAULT 0,
    sqr_txn_count INTEGER DEFAULT 0,
    sqr_txn_amount NUMERIC(14,2) DEFAULT 0,
    dqr_txn_count INTEGER DEFAULT 0,
    dqr_txn_amount NUMERIC(14,2) DEFAULT 0,
    void_txn_count INTEGER DEFAULT 0,
    void_txn_amount NUMERIC(14,2) DEFAULT 0,
    preauth_txn_count INTEGER DEFAULT 0,
    preauth_txn_amount NUMERIC(14,2) DEFAULT 0,
    refund_txn_count INTEGER DEFAULT 0,
    refund_txn_amount NUMERIC(14,2) DEFAULT 0,
    gross_amount NUMERIC(14,2) DEFAULT 0,
    total_mdr NUMERIC(14,2) DEFAULT 0,
    total_gst NUMERIC(14,2) DEFAULT 0,
    net_settlement_amount NUMERIC(14,2) DEFAULT 0,
    pending_settlement_amount NUMERIC(14,2) DEFAULT 0,
    created_at TIMESTAMP WITHOUT TIME ZONE DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP WITHOUT TIME ZONE DEFAULT CURRENT_TIMESTAMP,
    other_charges NUMERIC(14,2) DEFAULT 0,
    UNIQUE(merchant_id, terminal_id, txn_date)
);
