-- cleanup_dummy_data.sql
-- Run this script to delete all the dummy data inserted for merchant SP0000000005346

-- 1. Remove Chat Data
DELETE FROM chat_messages WHERE chat_id IN (SELECT chat_id FROM chat_sessions WHERE merchant_id = 'SP0000000005346');
DELETE FROM chat_sessions WHERE merchant_id = 'SP0000000005346';

-- 2. Remove Soundbox Logs
DELETE FROM soundbox_disconnectivity_log WHERE merchant_id = 'SP0000000005346';
DELETE FROM soundbox_health_log WHERE merchant_id = 'SP0000000005346';

-- 3. Remove Settlement Data
DELETE FROM settlement_charges WHERE merchant_id = 'SP0000000005346';
DELETE FROM settlement_details WHERE merchant_id = 'SP0000000005346';

-- 4. Remove Transaction Data
DELETE FROM transaction_trends WHERE merchant_id = 'SP0000000005346';
DELETE FROM pos_transaction_details WHERE merchant_id = 'SP0000000005346';

-- 5. Remove Terminal Configs
DELETE FROM tid_features_master WHERE merchant_id = 'SP0000000005346';
DELETE FROM tid_dsn_mapping WHERE merchant_id = 'SP0000000005346';
DELETE FROM tid_master WHERE merchant_id = 'SP0000000005346';

-- 6. Remove Core Merchant and Device Master
DELETE FROM dsn_master WHERE device_serial_number = 'SN-PAX-998822';
DELETE FROM mid_master WHERE merchant_id = 'SP0000000005346';

-- Note: response_code_error_details is generic static data. 
-- It is usually safe to leave in the DB, but if you want to completely clean it up, uncomment the line below:
-- DELETE FROM response_code_error_details WHERE response_code IN ('00', '51', '54', '65', '91');
