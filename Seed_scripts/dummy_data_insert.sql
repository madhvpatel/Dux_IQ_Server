-- dummy_data_insert.sql
-- Realistic test data for merchant SP0000000005346 backdated from today (2026-04-27)

-- 1. Insert Merchant
INSERT INTO mid_master (merchant_id, merchant_name, merchant_dba_name, merchant_category_code, email_id, mobile_number, merchant_status, business_type, created_date)
VALUES ('SP0000000005346', 'Aarav Supermart Pvt Ltd', 'Aarav Supermart', 5411, 'store.mgr@aaravsupermart.in', '+919876543210', 'ACTIVE', 'Retail Supermarket', '2023-08-15 10:00:00');

-- 2. Insert Device Serial Number (DSN)
INSERT INTO dsn_master (device_serial_number, device_type, device_model_type, device_status, created_date)
VALUES ('SN-PAX-998822', 'POS', 'PAX A910', true, '2024-11-20 14:30:00');

-- 3. Insert Terminal
INSERT INTO tid_master (terminal_id, merchant_id, terminal_type, terminal_status, city, created_date)
VALUES ('T8899001', 'SP0000000005346', 'Android Smart POS', 'ACTIVE', 'Mumbai', '2024-11-20 14:30:00');

-- 4. Insert Mapping
INSERT INTO tid_dsn_mapping (terminal_id, merchant_id, device_serial_number, created_date)
VALUES ('T8899001', 'SP0000000005346', 'SN-PAX-998822', '2024-11-20 14:30:00');

-- 5. Insert Terminal Features
INSERT INTO tid_features_master (merchant_id, terminal_id, sale_enabled, void_enabled, refund_enabled, contactless_enabled, upi_enabled, created_date)
VALUES ('SP0000000005346', 'T8899001', true, true, true, true, true, '2024-11-20 14:30:00');

-- 6. Insert Error Code References (Static Data)
INSERT INTO response_code_error_details (response_code, response_description, response_detail)
VALUES 
('00', 'Approved', 'Transaction Successful'),
('51', 'Declined', 'Insufficient Funds in Customer Account'),
('54', 'Declined', 'Expired Card'),
('65', 'Declined', 'Activity Limit Exceeded'),
('91', 'Declined', 'Issuer or Switch Inoperative');

-- 7. Insert Transactions (Backdated starting today: 2026-04-27)
INSERT INTO pos_transaction_details (terminal_id, merchant_id, amount, response_code, response_description, transaction_date, transaction_type, batch_number)
VALUES 
-- Today (2026-04-27)
('T8899001', 'SP0000000005346', 450.50, '00', 'Approved', '2026-04-27 09:15:22', 'SALE', '000452'),
('T8899001', 'SP0000000005346', 1250.00, '00', 'Approved', '2026-04-27 10:45:10', 'SALE', '000452'),
('T8899001', 'SP0000000005346', 890.00, '51', 'Declined', '2026-04-27 11:30:05', 'SALE', '000452'),
-- Yesterday (2026-04-26)
('T8899001', 'SP0000000005346', 3240.00, '00', 'Approved', '2026-04-26 14:20:45', 'SALE', '000451'),
('T8899001', 'SP0000000005346', 150.00, '00', 'Approved', '2026-04-26 16:10:12', 'SALE', '000451'),
('T8899001', 'SP0000000005346', 4200.00, '91', 'Declined', '2026-04-26 18:45:30', 'SALE', '000451'),
-- 2 Days Ago (2026-04-25)
('T8899001', 'SP0000000005346', 5600.00, '00', 'Approved', '2026-04-25 11:10:00', 'SALE', '000450'),
('T8899001', 'SP0000000005346', 850.00, '54', 'Declined', '2026-04-25 13:15:22', 'SALE', '000450'),
('T8899001', 'SP0000000005346', 210.00, '00', 'Approved', '2026-04-25 19:05:40', 'SALE', '000450'),
-- 3 Days Ago (2026-04-24)
('T8899001', 'SP0000000005346', 8900.00, '00', 'Approved', '2026-04-24 12:45:00', 'SALE', '000449');

-- 8. Insert Transaction Trends (Aggregated Daily Data)
INSERT INTO transaction_trends (merchant_id, terminal_id, txn_date, total_txn_count, total_txn_amount, success_txn_count, success_txn_amount, failed_txn_count, failed_txn_amount)
VALUES 
('SP0000000005346', 'T8899001', '2026-04-27', 3, 2590.50, 2, 1700.50, 1, 890.00),
('SP0000000005346', 'T8899001', '2026-04-26', 3, 7590.00, 2, 3390.00, 1, 4200.00),
('SP0000000005346', 'T8899001', '2026-04-25', 3, 6660.00, 2, 5810.00, 1, 850.00),
('SP0000000005346', 'T8899001', '2026-04-24', 1, 8900.00, 1, 8900.00, 0, 0.00);

-- 9. Insert Settlement Details
-- Settlements usually happen T+1, so settling 24th, 25th, 26th
INSERT INTO settlement_details (merchant_id, terminal_id, payment_date, statement_date, total_txn_count, sale_amount, settlement_amount, merchant_net_amount)
VALUES 
('SP0000000005346', 'T8899001', '2026-04-27', '2026-04-26', 2, 3390.00, 3339.15, 3339.15),
('SP0000000005346', 'T8899001', '2026-04-26', '2026-04-25', 2, 5810.00, 5722.85, 5722.85),
('SP0000000005346', 'T8899001', '2026-04-25', '2026-04-24', 1, 8900.00, 8766.50, 8766.50);

-- 10. Insert Settlement Charges
-- Roughly 1.5% MDR deduction for realistic figures
INSERT INTO settlement_charges (merchant_id, terminal_id, fee_type, fee_date, fee_amount, payment_date, remarks)
VALUES 
('SP0000000005346', 'T8899001', 'MDR', '2026-04-27', 50.85, '2026-04-27', 'MDR Deduction @ 1.5%'),
('SP0000000005346', 'T8899001', 'MDR', '2026-04-26', 87.15, '2026-04-26', 'MDR Deduction @ 1.5%'),
('SP0000000005346', 'T8899001', 'MDR', '2026-04-25', 133.50, '2026-04-25', 'MDR Deduction @ 1.5%');

-- 11. Insert Health Log
INSERT INTO soundbox_health_log (merchant_id, terminal_id, serial_number, network_status, battery_health, device_on_off, device_status_datetime, created_date)
VALUES 
('SP0000000005346', 'T8899001', 'SN-PAX-998822', 'Excellent (4G)', '88%', 'ON', '2026-04-27 08:00:00', '2026-04-27 08:00:00'),
('SP0000000005346', 'T8899001', 'SN-PAX-998822', 'Fair (3G)', '22%', 'ON', '2026-04-26 19:00:00', '2026-04-26 19:00:00');

-- 12. Insert Disconnectivity Log
INSERT INTO soundbox_disconnectivity_log (merchant_id, terminal_id, serial_number, mqttconstatus, reason, created_date)
VALUES 
('SP0000000005346', 'T8899001', 'SN-PAX-998822', 'Disconnected', 'Network Dropped by Operator', '2026-04-26 18:40:00');

-- 13. Insert Chat Session
INSERT INTO chat_sessions (source, event_source, terminal_id, merchant_id, ticket_id, rating, created_at)
VALUES 
('Mobile App', 'Help Section', 'T8899001', 'SP0000000005346', 'INC-9091823', 5, '2026-04-27 10:00:00');

-- 14. Insert Chat Messages
INSERT INTO chat_messages (chat_id, sender, request, response, created_at)
SELECT chat_id, 'Merchant', 'Hey Dux, yesterday a customer tried to pay ₹4200 but it failed. Their account shows the money was deducted. What happened?', NULL, '2026-04-27 10:05:22'
FROM chat_sessions WHERE ticket_id = 'INC-9091823' LIMIT 1;

INSERT INTO chat_messages (chat_id, sender, request, response, created_at)
SELECT chat_id, 'Agent', NULL, 'Hi there! The ₹4200 transaction failed because the issuer bank was temporarily unresponsive (Code 91). Any deducted amount will be automatically reversed to the customer’s account within 3 to 5 business days.', '2026-04-27 10:05:45'
FROM chat_sessions WHERE ticket_id = 'INC-9091823' LIMIT 1;
