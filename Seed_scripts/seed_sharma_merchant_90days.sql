BEGIN;

-- =========================================================
-- Seed script for merchant 200123456789012
-- Aligned to the current DUX IQ metric layer and API routes.
-- Safe to rerun for this merchant: it deletes only this merchant's rows first.
-- =========================================================

-- ---------------------------------------------------------
-- 1. Cleanup
-- ---------------------------------------------------------

DELETE FROM chat_messages
WHERE chat_id IN (
    SELECT chat_id
    FROM chat_sessions
    WHERE merchant_id = '200123456789012'
      AND terminal_id = '91024001'
);

DELETE FROM chat_sessions
WHERE merchant_id = '200123456789012'
  AND terminal_id = '91024001';

DELETE FROM settlement_charges
WHERE merchant_id = '200123456789012'
  AND terminal_id = '91024001';

DELETE FROM settlement_details
WHERE merchant_id = '200123456789012'
  AND terminal_id = '91024001';

DELETE FROM transaction_trends
WHERE merchant_id = '200123456789012'
  AND terminal_id = '91024001';

DELETE FROM pos_transaction_details
WHERE merchant_id = '200123456789012'
  AND terminal_id = '91024001';

DELETE FROM soundbox_disconnectivity_log
WHERE merchant_id = '200123456789012'
  AND terminal_id = '91024001';

DELETE FROM soundbox_health_log
WHERE merchant_id = '200123456789012'
  AND terminal_id = '91024001';

DELETE FROM tid_features_master
WHERE merchant_id = '200123456789012'
  AND terminal_id = '91024001';

DELETE FROM tid_dsn_mapping
WHERE merchant_id = '200123456789012'
  AND terminal_id = '91024001';

DELETE FROM tid_master
WHERE merchant_id = '200123456789012'
  AND terminal_id = '91024001';

DELETE FROM dsn_master
WHERE device_serial_number = 'SBX2404A000123';

DELETE FROM mid_master
WHERE merchant_id = '200123456789012';

-- ---------------------------------------------------------
-- 2. Response code reference rows
-- ---------------------------------------------------------

INSERT INTO response_code_error_details (
    response_code,
    response_description,
    response_detail,
    merchant_q_1,
    merchant_q_2,
    merchant_q_3
)
SELECT v.*
FROM (
    VALUES
        ('00', 'Approved', 'Transaction approved by issuer.', 'Was the amount charged?', 'Did the customer get a receipt?', 'Does the terminal show success?'),
        ('05', 'Do not honor', 'Issuer declined the transaction.', 'Ask the customer to contact their bank.', 'Try another payment mode?', 'Check if the amount was entered correctly?'),
        ('51', 'Insufficient funds', 'Customer account has insufficient balance.', 'Ask for another card or UPI.', 'Try a lower amount?', 'Split payment if needed?'),
        ('91', 'Issuer or switch inoperative', 'Temporary network or issuer downtime.', 'Retry after a minute.', 'Check terminal connectivity?', 'Use another payment method?')
) AS v(
    response_code,
    response_description,
    response_detail,
    merchant_q_1,
    merchant_q_2,
    merchant_q_3
)
WHERE NOT EXISTS (
    SELECT 1
    FROM response_code_error_details r
    WHERE r.response_code = v.response_code
);

-- ---------------------------------------------------------
-- 3. Merchant / terminal / mapping / features
-- ---------------------------------------------------------

INSERT INTO mid_master (
    merchant_id,
    merchant_name,
    merchant_dba_name,
    merchant_category_code,
    merchant_category_code_descr,
    email_id,
    mobile_number,
    merchant_status,
    merchant_legal_name,
    merchant_contact_name,
    one_time_limit,
    monthly_limit,
    daily_limit,
    establishment_date,
    business_type,
    sales_person_name,
    sales_person_email_id,
    sales_person_contact_number,
    gst_number,
    permanent_account_number,
    contact_person_name,
    website_url,
    ifsc,
    bank_name,
    account_holder_name,
    account_type,
    bank_account_number,
    authorised_signer_name,
    authorised_signer_date_of_birth,
    created_by
)
VALUES (
    '200123456789012',
    'Sharma Electronics & Appliances',
    'Sharma Electronics',
    5732,
    'Electronics Stores',
    'accounts@sharmaelectronics.in',
    '9876543210',
    'ACTIVE',
    'Sharma Electronics & Appliances Private Limited',
    'Madhav Sharma',
    75000,
    2500000,
    250000,
    DATE '2018-07-12',
    'Retail Electronics',
    'Ritika Verma',
    'ritika.verma@duxpayments.in',
    '9810012345',
    '27ABCDE1234F1Z7',
    'ABCDE1234F',
    'Madhav Sharma',
    'https://www.sharmaelectronics.in',
    'HDFC0001234',
    'HDFC Bank',
    'Sharma Electronics & Appliances Pvt Ltd',
    'CURRENT',
    '50100123456789',
    'Neha Sharma',
    '1987-09-18',
    'seed_sharma_merchant_90days.sql'
);

INSERT INTO tid_master (
    terminal_id,
    merchant_id,
    terminal_type,
    terminal_model,
    terminal_status,
    virtual_payment_address,
    state_code,
    state_name,
    city,
    pincode,
    address,
    soundbox_language,
    created_by,
    created_date,
    modified_date,
    modified_by,
    last_heart_beat
)
VALUES (
    '91024001',
    '200123456789012',
    'ANDROID_POS',
    'PAX A910',
    'ACTIVE',
    'sharmaelectronics@upi',
    '27',
    'Maharashtra',
    'Mumbai',
    400059,
    'Shop 12, Terminal Arcade, Andheri East, Mumbai',
    'EN',
    'seed_sharma_merchant_90days.sql',
    CURRENT_TIMESTAMP - INTERVAL '90 days',
    CURRENT_TIMESTAMP,
    'seed_sharma_merchant_90days.sql',
    CURRENT_TIMESTAMP - INTERVAL '8 minutes'
);

INSERT INTO dsn_master (
    device_serial_number,
    device_type,
    device_model_type,
    device_status,
    created_by,
    modified_by
)
VALUES (
    'SBX2404A000123',
    'SOUNDBOX',
    'Dux Soundbox Gen-2',
    TRUE,
    'seed_sharma_merchant_90days.sql',
    'seed_sharma_merchant_90days.sql'
);

INSERT INTO tid_dsn_mapping (
    terminal_id,
    merchant_id,
    device_serial_number,
    application_id,
    application_name,
    created_by,
    modified_by
)
VALUES (
    '91024001',
    '200123456789012',
    'SBX2404A000123',
    101,
    'DuxPay POS',
    'seed_sharma_merchant_90days.sql',
    'seed_sharma_merchant_90days.sql'
);

INSERT INTO tid_features_master (
    merchant_id,
    terminal_id,
    batch_summary_enabled,
    detail_report_enabled,
    settlement_enabled,
    force_settlement_enabled,
    last_batch_summary_enabled,
    sale_enabled,
    void_enabled,
    refund_enabled,
    pre_auth_enabled,
    auth_completion_enabled,
    contactless_enabled,
    magstripe_enabled,
    fallback_enabled,
    upi_enabled,
    visa_enabled,
    mastercard_enabled,
    rupay_enabled,
    amex_enabled,
    emi_enabled,
    dc_emi_enabled,
    cc_emi_enabled,
    bharat_qr_enabled,
    any_receipt_enabled,
    last_receipt_enabled,
    default_charge_slip_enabled,
    tip_enabled,
    auto_settlement_enabled,
    created_by,
    created_date,
    modified_by,
    modified_date
)
VALUES (
    '200123456789012',
    '91024001',
    TRUE,
    TRUE,
    TRUE,
    TRUE,
    TRUE,
    TRUE,
    TRUE,
    TRUE,
    TRUE,
    TRUE,
    TRUE,
    TRUE,
    TRUE,
    TRUE,
    TRUE,
    TRUE,
    TRUE,
    TRUE,
    TRUE,
    TRUE,
    TRUE,
    TRUE,
    TRUE,
    TRUE,
    TRUE,
    TRUE,
    TRUE,
    'seed_sharma_merchant_90days.sql',
    CURRENT_TIMESTAMP,
    'seed_sharma_merchant_90days.sql',
    CURRENT_TIMESTAMP
);

-- ---------------------------------------------------------
-- 4. POS transactions (90 days)
-- ---------------------------------------------------------

WITH day_plan AS (
    SELECT
        d::date AS txn_date,
        CASE
            WHEN d::date >= CURRENT_DATE - 6 THEN 40 + (random() * 8)::int
            WHEN d::date >= CURRENT_DATE - 29 THEN 28 + (random() * 10)::int
            ELSE 20 + (random() * 10)::int
        END AS txn_count
    FROM generate_series(CURRENT_DATE - 89, CURRENT_DATE, INTERVAL '1 day') AS d
),
txns AS (
    SELECT
        txn_date,
        generate_series(1, txn_count) AS seq_in_day
    FROM day_plan
),
base AS (
    SELECT
        txn_date,
        seq_in_day,
        (
            txn_date::timestamp
            + make_interval(
                hours => 9 + floor(random() * 12)::int,
                mins  => floor(random() * 60)::int,
                secs  => floor(random() * 60)::int
            )
        ) AS txn_ts,
        random() AS outcome_roll,
        random() AS type_roll,
        random() AS channel_roll,
        random() AS entry_roll,
        random() AS card_roll,
        round((180 + random() * 9800)::numeric, 2) AS sale_amount,
        CASE
            WHEN random() < 0.11 THEN round((15 + random() * 180)::numeric, 2)
            ELSE 0::numeric
        END AS tip_amount
    FROM txns
),
typed AS (
    SELECT
        *,
        CASE
            WHEN type_roll < 0.87 THEN 'SALE'
            WHEN type_roll < 0.92 THEN 'REFUND'
            WHEN type_roll < 0.96 THEN 'VOID'
            ELSE 'PREAUTH'
        END AS transaction_type,
        CASE
            WHEN outcome_roll < 0.91 THEN '00'
            WHEN outcome_roll < 0.95 THEN '05'
            WHEN outcome_roll < 0.98 THEN '51'
            ELSE '91'
        END AS response_code,
        CASE
            WHEN channel_roll < 0.68 THEN 'CARD'
            WHEN channel_roll < 0.88 THEN 'SQR'
            ELSE 'DQR'
        END AS payment_channel
    FROM base
)
INSERT INTO pos_transaction_details (
    terminal_id,
    merchant_id,
    card_number,
    sale_amount,
    tip_amount,
    amount,
    retrieval_reference_number,
    response_code,
    response_description,
    transaction_date,
    message_type_indicator,
    transaction_type,
    batch_number,
    pos_entry_mode,
    invoice_number,
    system_trace_audit_number,
    transaction_id,
    ip_address,
    card_holder_name,
    app_version,
    card_type,
    app_name,
    device_serial_number,
    inserted_date_time,
    currency,
    request_date_time,
    response_date_time,
    merchant_category_code,
    card_sequence_number,
    card_type_identifier,
    bill_number,
    host_name,
    dcc_indicator,
    payment_channel,
    pos_application_id,
    settlement_status
)
SELECT
    '91024001',
    '200123456789012',
    CASE
        WHEN payment_channel = 'CARD' THEN
            CASE
                WHEN card_roll < 0.32 THEN '411111XXXXXX' || lpad((1000 + floor(random() * 8999))::int::text, 4, '0')
                WHEN card_roll < 0.57 THEN '543210XXXXXX' || lpad((1000 + floor(random() * 8999))::int::text, 4, '0')
                WHEN card_roll < 0.82 THEN '652233XXXXXX' || lpad((1000 + floor(random() * 8999))::int::text, 4, '0')
                ELSE '371245XXXXX' || lpad((1000 + floor(random() * 8999))::int::text, 4, '0')
            END
    END,
    sale_amount,
    tip_amount,
    round((sale_amount + tip_amount)::numeric, 2),
    to_char(txn_ts, 'YYDDDHH24MISS') || (seq_in_day % 10)::text,
    response_code,
    CASE response_code
        WHEN '00' THEN 'Approved'
        WHEN '05' THEN 'Do not honor'
        WHEN '51' THEN 'Insufficient funds'
        ELSE 'Issuer or switch inoperative'
    END,
    txn_ts,
    '0200',
    transaction_type,
    lpad(extract(doy FROM txn_date)::int::text, 3, '0'),
    CASE
        WHEN payment_channel <> 'CARD' THEN '000'
        WHEN entry_roll < 0.45 THEN '051'
        WHEN entry_roll < 0.75 THEN '071'
        ELSE '021'
    END,
    'INV' || to_char(txn_ts, 'YYMMDD') || lpad(seq_in_day::text, 4, '0'),
    lpad(((extract(doy FROM txn_date)::int * 100) + seq_in_day)::text, 6, '0'),
    'TXN' || to_char(txn_ts, 'YYYYMMDD') || lpad(seq_in_day::text, 5, '0'),
    '10.25.' || (10 + floor(random() * 40))::int || '.' || (2 + floor(random() * 200))::int,
    CASE WHEN payment_channel = 'CARD' THEN (ARRAY['R SHARMA','N SHARMA','A MEHTA','P GUPTA','S IYER'])[1 + floor(random() * 5)::int] END,
    CASE
        WHEN txn_date > CURRENT_DATE - 20 THEN '3.8.2'
        WHEN txn_date > CURRENT_DATE - 50 THEN '3.7.9'
        ELSE '3.7.4'
    END,
    CASE
        WHEN payment_channel <> 'CARD' THEN NULL
        WHEN card_roll < 0.64 THEN 'CREDIT'
        ELSE 'DEBIT'
    END,
    CASE
        WHEN payment_channel = 'CARD' THEN 'DuxPay POS'
        WHEN payment_channel = 'SQR' THEN 'DuxPay Static QR'
        ELSE 'DuxPay Dynamic QR'
    END,
    'SBX2404A000123',
    txn_ts + INTERVAL '5 seconds',
    'INR',
    txn_ts - INTERVAL '4 seconds',
    txn_ts + INTERVAL '3 seconds',
    5732,
    CASE WHEN payment_channel = 'CARD' THEN '01' END,
    CASE
        WHEN payment_channel <> 'CARD' THEN NULL
        WHEN card_roll < 0.32 THEN 'VISA'
        WHEN card_roll < 0.57 THEN 'MASTERCARD'
        WHEN card_roll < 0.82 THEN 'RUPAY'
        ELSE 'AMEX'
    END,
    'BILL' || to_char(txn_ts, 'MMDD') || lpad(seq_in_day::text, 4, '0'),
    CASE WHEN response_code = '00' THEN 'HDFC_SWITCH' ELSE 'ISSUER_HOST' END,
    'N',
    payment_channel,
    'DUXPAY-A910',
    CASE
        WHEN response_code <> '00' THEN 'FAILED'
        WHEN txn_date < CURRENT_DATE THEN 'SETTLED'
        ELSE 'PENDING'
    END
FROM typed;

-- ---------------------------------------------------------
-- 5. Daily transaction trends
-- ---------------------------------------------------------

INSERT INTO transaction_trends (
    merchant_id,
    terminal_id,
    txn_date,
    total_txn_count,
    total_txn_amount,
    success_txn_count,
    success_txn_amount,
    failed_txn_count,
    failed_txn_amount,
    reversal_count,
    reversal_amount,
    card_txn_count,
    card_txn_amount,
    sqr_txn_count,
    sqr_txn_amount,
    dqr_txn_count,
    dqr_txn_amount,
    void_txn_count,
    void_txn_amount,
    preauth_txn_count,
    preauth_txn_amount,
    refund_txn_count,
    refund_txn_amount,
    gross_amount,
    total_mdr,
    total_gst,
    net_settlement_amount,
    pending_settlement_amount,
    created_at,
    updated_at,
    other_charges
)
SELECT
    '200123456789012',
    '91024001',
    transaction_date::date AS txn_date,
    COUNT(*) AS total_txn_count,
    COALESCE(SUM(amount), 0) AS total_txn_amount,
    COUNT(*) FILTER (WHERE response_code = '00') AS success_txn_count,
    COALESCE(SUM(amount) FILTER (WHERE response_code = '00'), 0) AS success_txn_amount,
    COUNT(*) FILTER (WHERE response_code <> '00') AS failed_txn_count,
    COALESCE(SUM(amount) FILTER (WHERE response_code <> '00'), 0) AS failed_txn_amount,
    COUNT(*) FILTER (WHERE transaction_type = 'VOID') AS reversal_count,
    COALESCE(SUM(amount) FILTER (WHERE transaction_type = 'VOID'), 0) AS reversal_amount,
    COUNT(*) FILTER (WHERE payment_channel = 'CARD') AS card_txn_count,
    COALESCE(SUM(amount) FILTER (WHERE payment_channel = 'CARD'), 0) AS card_txn_amount,
    COUNT(*) FILTER (WHERE payment_channel = 'SQR') AS sqr_txn_count,
    COALESCE(SUM(amount) FILTER (WHERE payment_channel = 'SQR'), 0) AS sqr_txn_amount,
    COUNT(*) FILTER (WHERE payment_channel = 'DQR') AS dqr_txn_count,
    COALESCE(SUM(amount) FILTER (WHERE payment_channel = 'DQR'), 0) AS dqr_txn_amount,
    COUNT(*) FILTER (WHERE transaction_type = 'VOID') AS void_txn_count,
    COALESCE(SUM(amount) FILTER (WHERE transaction_type = 'VOID'), 0) AS void_txn_amount,
    COUNT(*) FILTER (WHERE transaction_type = 'PREAUTH') AS preauth_txn_count,
    COALESCE(SUM(amount) FILTER (WHERE transaction_type = 'PREAUTH'), 0) AS preauth_txn_amount,
    COUNT(*) FILTER (WHERE transaction_type = 'REFUND') AS refund_txn_count,
    COALESCE(SUM(amount) FILTER (WHERE transaction_type = 'REFUND'), 0) AS refund_txn_amount,
    COALESCE(SUM(amount) FILTER (WHERE response_code = '00' AND transaction_type IN ('SALE', 'PREAUTH')), 0) AS gross_amount,
    ROUND(COALESCE(SUM(amount) FILTER (WHERE response_code = '00' AND transaction_type = 'SALE'), 0) * 0.0185, 2) AS total_mdr,
    ROUND(COALESCE(SUM(amount) FILTER (WHERE response_code = '00' AND transaction_type = 'SALE'), 0) * 0.0185 * 0.18, 2) AS total_gst,
    ROUND(
        COALESCE(SUM(amount) FILTER (WHERE response_code = '00' AND transaction_type = 'SALE'), 0)
        - (COALESCE(SUM(amount) FILTER (WHERE response_code = '00' AND transaction_type = 'SALE'), 0) * 0.0185)
        - (COALESCE(SUM(amount) FILTER (WHERE response_code = '00' AND transaction_type = 'SALE'), 0) * 0.0185 * 0.18),
        2
    ) AS net_settlement_amount,
    CASE
        WHEN transaction_date::date = CURRENT_DATE THEN
            ROUND(COALESCE(SUM(amount) FILTER (WHERE response_code = '00' AND transaction_type = 'SALE'), 0), 2)
        WHEN transaction_date::date = CURRENT_DATE - 1 THEN
            ROUND(COALESCE(SUM(amount) FILTER (WHERE response_code = '00' AND transaction_type = 'SALE'), 0) * 0.30, 2)
        ELSE 0
    END AS pending_settlement_amount,
    CURRENT_TIMESTAMP,
    CURRENT_TIMESTAMP,
    ROUND(COALESCE(SUM(amount) FILTER (WHERE response_code = '00' AND transaction_type = 'SALE'), 0) * 0.0004, 2) AS other_charges
FROM pos_transaction_details
WHERE merchant_id = '200123456789012'
  AND terminal_id = '91024001'
GROUP BY transaction_date::date
ORDER BY txn_date;

-- ---------------------------------------------------------
-- 6. Settlement details (all historical days except today)
-- ---------------------------------------------------------

INSERT INTO settlement_details (
    merchant_id,
    terminal_id,
    payment_date,
    statement_date,
    settlement_time,
    total_txn_count,
    sale_txn_count,
    refund_txn_count,
    void_txn_count,
    failed_txn_count,
    sale_amount,
    refund_amount,
    void_amount,
    failed_amount,
    mdr_fixed,
    mdr_percent,
    merchant_discount_fee,
    mdr_igst,
    mdr_sgst,
    mdr_cgst,
    mdr_cess,
    mdr_share_fixed,
    mdr_share_percent,
    mdr_share_amount,
    bank_fee,
    bank_fee_igst,
    bank_fee_sgst,
    bank_fee_cgst,
    bank_fee_cess,
    bank_net_amount,
    provider_fee_fixed,
    provider_fee_percent,
    provider_discount_fee,
    provider_fee_igst,
    provider_fee_sgst,
    provider_fee_cgst,
    provider_fee_cess,
    provider_net_amount,
    surcharge_fixed,
    surcharge_percent,
    surcharge_amount,
    settlement_currency,
    settlement_amount,
    merchant_net_amount,
    remarks
)
SELECT
    '200123456789012',
    '91024001',
    txn_date + 1,
    txn_date,
    (txn_date + 1)::timestamp + INTERVAL '11 hours 35 minutes',
    total_txn_count,
    sale_txn_count,
    refund_txn_count,
    void_txn_count,
    failed_txn_count,
    sale_amount,
    refund_amount,
    void_amount,
    failed_amount,
    0,
    1.85,
    ROUND(sale_amount * 0.0185, 2),
    0,
    ROUND(sale_amount * 0.0185 * 0.09, 2),
    ROUND(sale_amount * 0.0185 * 0.09, 2),
    0,
    0,
    0.65,
    ROUND(sale_amount * 0.0185 * 0.65, 2),
    ROUND(sale_amount * 0.0185 * 0.35, 2),
    0,
    ROUND(sale_amount * 0.0185 * 0.35 * 0.09, 2),
    ROUND(sale_amount * 0.0185 * 0.35 * 0.09, 2),
    0,
    ROUND(sale_amount - (sale_amount * 0.0185 * 0.35) - (sale_amount * 0.0185 * 0.35 * 0.18), 2),
    0,
    1.20,
    ROUND(sale_amount * 0.0120, 2),
    0,
    ROUND(sale_amount * 0.0120 * 0.09, 2),
    ROUND(sale_amount * 0.0120 * 0.09, 2),
    0,
    ROUND(sale_amount - (sale_amount * 0.0120) - (sale_amount * 0.0120 * 0.18), 2),
    0,
    0,
    0,
    'INR',
    ROUND(
        sale_amount - refund_amount - (sale_amount * 0.0185) - (sale_amount * 0.0185 * 0.18),
        2
    ),
    ROUND(
        sale_amount - refund_amount - (sale_amount * 0.0185) - (sale_amount * 0.0185 * 0.18),
        2
    ),
    'Auto-settlement for seeded merchant'
FROM (
    SELECT
        transaction_date::date AS txn_date,
        COUNT(*) AS total_txn_count,
        COUNT(*) FILTER (WHERE transaction_type = 'SALE') AS sale_txn_count,
        COUNT(*) FILTER (WHERE transaction_type = 'REFUND') AS refund_txn_count,
        COUNT(*) FILTER (WHERE transaction_type = 'VOID') AS void_txn_count,
        COUNT(*) FILTER (WHERE response_code <> '00') AS failed_txn_count,
        COALESCE(SUM(amount) FILTER (WHERE response_code = '00' AND transaction_type = 'SALE'), 0) AS sale_amount,
        COALESCE(SUM(amount) FILTER (WHERE response_code = '00' AND transaction_type = 'REFUND'), 0) AS refund_amount,
        COALESCE(SUM(amount) FILTER (WHERE response_code = '00' AND transaction_type = 'VOID'), 0) AS void_amount,
        COALESCE(SUM(amount) FILTER (WHERE response_code <> '00'), 0) AS failed_amount
    FROM pos_transaction_details
    WHERE merchant_id = '200123456789012'
      AND terminal_id = '91024001'
      AND transaction_date::date < CURRENT_DATE
    GROUP BY transaction_date::date
) daily
ORDER BY txn_date;

-- ---------------------------------------------------------
-- 7. Settlement charges
-- ---------------------------------------------------------

INSERT INTO settlement_charges (
    merchant_id,
    terminal_id,
    fee_type,
    fee_date,
    fee_amount,
    payment_date,
    igst,
    sgst,
    cgst,
    remarks,
    processing_date,
    reject_reason
)
SELECT
    '200123456789012',
    '91024001',
    fee_type,
    fee_date,
    fee_amount,
    fee_date + 1,
    0,
    ROUND(fee_amount * 0.09, 2),
    ROUND(fee_amount * 0.09, 2),
    remarks,
    fee_date + 1,
    NULL
FROM (
    VALUES
        (CURRENT_DATE - 75, 'REN', 299.00::numeric(20,2), 'Terminal rental charge'),
        (CURRENT_DATE - 60, 'SMS', 149.00::numeric(20,2), 'Monthly SMS alert charges'),
        (CURRENT_DATE - 45, 'MDR', 189.00::numeric(20,2), 'Fee adjustment'),
        (CURRENT_DATE - 30, 'SMS', 149.00::numeric(20,2), 'Monthly SMS alert charges'),
        (CURRENT_DATE - 15, 'REN', 299.00::numeric(20,2), 'Terminal rental charge')
) AS fees(fee_date, fee_type, fee_amount, remarks);

-- ---------------------------------------------------------
-- 8. Dense device health rows
-- ---------------------------------------------------------

INSERT INTO soundbox_health_log (
    merchant_id,
    terminal_id,
    serial_number,
    network_status,
    battery_health,
    app_version,
    charging_status,
    charging_datetime,
    device_on_off,
    device_status_datetime,
    external_memory,
    internal_memory,
    created_date,
    p_date
)
SELECT
    '200123456789012',
    '91024001',
    'SBX2404A000123',
    CASE
        WHEN random() < 0.70 THEN '4G_STRONG'
        WHEN random() < 0.92 THEN '4G_STABLE'
        ELSE '3G_FAIR'
    END,
    CASE
        WHEN random() < 0.60 THEN 'Good'
        WHEN random() < 0.88 THEN 'Fair'
        ELSE 'Low'
    END,
    CASE
        WHEN d::date >= CURRENT_DATE - 20 THEN '2.4.1'
        ELSE '2.3.8'
    END,
    CASE WHEN slot_hr IN (9, 21) AND random() < 0.52 THEN 'CHARGING' ELSE 'NOT_CHARGING' END,
    to_char((d::date::timestamp + make_interval(hours => slot_hr)), 'YYYY-MM-DD HH24:MI:SS'),
    CASE WHEN random() < 0.97 THEN 'ON' ELSE 'OFF' END,
    to_char((d::date::timestamp + make_interval(hours => slot_hr)), 'YYYY-MM-DD HH24:MI:SS'),
    (10 + floor(random() * 16))::int || ' GB free',
    (2 + floor(random() * 5))::int || ' GB free',
    d::date::timestamp + make_interval(hours => slot_hr, mins => floor(random() * 59)::int),
    d::date
FROM generate_series(CURRENT_DATE - 89, CURRENT_DATE, INTERVAL '1 day') AS d
CROSS JOIN (VALUES (9), (15), (21)) AS slots(slot_hr);

-- ---------------------------------------------------------
-- 9. Disconnectivity rows (recent, sparse)
-- ---------------------------------------------------------

INSERT INTO soundbox_disconnectivity_log (
    serial_number,
    merchant_id,
    terminal_id,
    mqttconstatus,
    reason,
    requestdata,
    created_date,
    p_date
)
SELECT
    'SBX2404A000123',
    '200123456789012',
    '91024001',
    'DISCONNECTED',
    reason,
    jsonb_build_object(
        'signal_strength', signal_strength,
        'firmware', '2.4.1',
        'auto_recovered', auto_recovered
    ),
    created_ts,
    created_ts::date
FROM (
    SELECT
        (CURRENT_DATE - 6 + offs)::timestamp
            + make_interval(hours => 10 + offs % 6, mins => 8 + offs) AS created_ts,
        (ARRAY[
            'Network timeout',
            'Broker handshake failed',
            'Power save reboot',
            'SIM registration delay'
        ])[1 + (offs % 4)] AS reason,
        35 + offs * 7 AS signal_strength,
        CASE WHEN offs % 2 = 0 THEN TRUE ELSE FALSE END AS auto_recovered
    FROM generate_series(0, 3) AS offs
) d;

-- ---------------------------------------------------------
-- 10. Chat sample
-- ---------------------------------------------------------

INSERT INTO chat_sessions (
    source,
    event_source,
    terminal_id,
    merchant_id,
    ticket_id,
    rating,
    created_at
)
VALUES
(
    'merchant_portal',
    'support_widget',
    '91024001',
    '200123456789012',
    'TKT-' || to_char(CURRENT_DATE - 2, 'YYMMDD') || '-001',
    5,
    (CURRENT_DATE - 2)::timestamp + INTERVAL '10 hours'
);

INSERT INTO chat_messages (
    chat_id,
    sender,
    request,
    response,
    recommend_questions,
    created_at
)
SELECT
    chat_id,
    'merchant',
    'My pending settlement looks high today.',
    NULL,
    NULL,
    created_at
FROM chat_sessions
WHERE merchant_id = '200123456789012'
  AND ticket_id = 'TKT-' || to_char(CURRENT_DATE - 2, 'YYMMDD') || '-001';

INSERT INTO chat_messages (
    chat_id,
    sender,
    request,
    response,
    recommend_questions,
    created_at
)
SELECT
    chat_id,
    'system',
    NULL,
    'You have recent successful sales still pending batch settlement. This usually clears on the next payout cycle.',
    'Check latest settlements,Check failed transactions,Review terminal performance',
    created_at + INTERVAL '2 minutes'
FROM chat_sessions
WHERE merchant_id = '200123456789012'
  AND ticket_id = 'TKT-' || to_char(CURRENT_DATE - 2, 'YYMMDD') || '-001';

COMMIT;
