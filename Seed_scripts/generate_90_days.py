import random
from datetime import datetime, timedelta

def generate_sql():
    sql = """-- dummy_data_insert_90days.sql
-- 90 Days of Realistic test data for merchant SP0000000005346 ending today (2026-04-27)

-- IMPORTANT: This script will insert large amounts of data. 

-- 1. Insert Merchant
INSERT INTO mid_master (merchant_id, merchant_name, merchant_dba_name, merchant_category_code, email_id, mobile_number, merchant_status, business_type, created_date)
VALUES ('SP0000000005346', 'Aarav Supermart Pvt Ltd', 'Aarav Supermart', 5411, 'store.mgr@aaravsupermart.in', '+919876543210', 'ACTIVE', 'Retail Supermarket', '2023-08-15 10:00:00') ON CONFLICT DO NOTHING;

-- 2. Insert Device Serial Number (DSN)
INSERT INTO dsn_master (device_serial_number, device_type, device_model_type, device_status, created_date)
VALUES ('SN-PAX-998822', 'POS', 'PAX A910', true, '2024-11-20 14:30:00') ON CONFLICT DO NOTHING;

-- 3. Insert Terminal
INSERT INTO tid_master (terminal_id, merchant_id, terminal_type, terminal_status, city, created_date)
VALUES ('T8899001', 'SP0000000005346', 'Android Smart POS', 'ACTIVE', 'Mumbai', '2024-11-20 14:30:00') ON CONFLICT DO NOTHING;

-- 4. Insert Mapping
INSERT INTO tid_dsn_mapping (terminal_id, merchant_id, device_serial_number, created_date)
VALUES ('T8899001', 'SP0000000005346', 'SN-PAX-998822', '2024-11-20 14:30:00');

-- 5. Insert Terminal Features
INSERT INTO tid_features_master (merchant_id, terminal_id, sale_enabled, void_enabled, refund_enabled, contactless_enabled, upi_enabled, created_date)
VALUES ('SP0000000005346', 'T8899001', true, true, true, true, true, '2024-11-20 14:30:00') ON CONFLICT DO NOTHING;

-- 6. Insert Error Code References
INSERT INTO response_code_error_details (response_code, response_description, response_detail)
VALUES 
('00', 'Approved', 'Transaction Successful'),
('51', 'Declined', 'Insufficient Funds in Customer Account'),
('54', 'Declined', 'Expired Card'),
('65', 'Declined', 'Activity Limit Exceeded'),
('91', 'Declined', 'Issuer or Switch Inoperative')
ON CONFLICT DO NOTHING;

"""
    
    end_date = datetime(2026, 4, 27)
    start_date = end_date - timedelta(days=90)
    
    transactions = []
    trends = []
    settlements = []
    charges = []
    health_logs = []
    
    batch_counter = 100
    
    # Generate data day by day
    for i in range(91):
        current_date = start_date + timedelta(days=i)
        date_str = current_date.strftime('%Y-%m-%d')
        
        # Supermarkets have high transaction volume, let's say 20-50 per day to make it somewhat realistic but not massive
        num_txns = random.randint(20, 50)
        
        daily_total_amt = 0
        daily_success_amt = 0
        daily_fail_amt = 0
        success_count = 0
        fail_count = 0
        
        batch_number = f"{batch_counter:06d}"
        batch_counter += 1
        
        for _ in range(num_txns):
            # 92% success rate
            is_success = random.random() < 0.92
            amount = round(random.uniform(50.0, 3500.0), 2)
            
            hour = random.randint(8, 22) # store open 8am to 10pm
            minute = random.randint(0, 59)
            second = random.randint(0, 59)
            txn_dt = current_date.replace(hour=hour, minute=minute, second=second)
            txn_dt_str = txn_dt.strftime('%Y-%m-%d %H:%M:%S')
            
            if is_success:
                resp_code = '00'
                resp_desc = 'Approved'
                success_count += 1
                daily_success_amt += amount
            else:
                resp_code = random.choice(['51', '54', '65', '91'])
                resp_desc = 'Declined'
                fail_count += 1
                daily_fail_amt += amount
                
            daily_total_amt += amount
            
            transactions.append(f"('T8899001', 'SP0000000005346', {amount:.2f}, '{resp_code}', '{resp_desc}', '{txn_dt_str}', 'SALE', '{batch_number}')")
            
        trends.append(f"('SP0000000005346', 'T8899001', '{date_str}', {num_txns}, {daily_total_amt:.2f}, {success_count}, {daily_success_amt:.2f}, {fail_count}, {daily_fail_amt:.2f})")
        
        # Settlements (T+1), so on current_date + 1, we settle current_date's amount
        if success_count > 0:
            settle_date = current_date + timedelta(days=1)
            settle_date_str = settle_date.strftime('%Y-%m-%d')
            
            mdr = round(daily_success_amt * 0.015, 2)
            net = round(daily_success_amt - mdr, 2)
            
            settlements.append(f"('SP0000000005346', 'T8899001', '{settle_date_str}', '{date_str}', {success_count}, {daily_success_amt:.2f}, {net:.2f}, {net:.2f})")
            charges.append(f"('SP0000000005346', 'T8899001', 'MDR', '{settle_date_str}', {mdr:.2f}, '{settle_date_str}', 'MDR Deduction @ 1.5%')")
            
        # Health log once a day
        battery = random.randint(40, 100)
        net_status = random.choice(['Excellent (4G)', 'Good (4G)', 'Fair (3G)'])
        h_dt_str = current_date.replace(hour=8, minute=0, second=0).strftime('%Y-%m-%d %H:%M:%S')
        health_logs.append(f"('SP0000000005346', 'T8899001', 'SN-PAX-998822', '{net_status}', '{battery}%', 'ON', '{h_dt_str}', '{h_dt_str}')")

    # Helper function to chunk inserts to prevent SQL query size limits
    def chunked_inserts(table, columns, values, chunk_size=50):
        res = ""
        for i in range(0, len(values), chunk_size):
            chunk = values[i:i+chunk_size]
            res += f"INSERT INTO {table} {columns} VALUES \n"
            res += ",\n".join(chunk) + ";\n\n"
        return res

    sql += "-- 7. Insert Transactions (90 Days)\n"
    sql += chunked_inserts("pos_transaction_details", "(terminal_id, merchant_id, amount, response_code, response_description, transaction_date, transaction_type, batch_number)", transactions)
    
    sql += "-- 8. Insert Transaction Trends (90 Days)\n"
    sql += chunked_inserts("transaction_trends", "(merchant_id, terminal_id, txn_date, total_txn_count, total_txn_amount, success_txn_count, success_txn_amount, failed_txn_count, failed_txn_amount)", trends)

    sql += "-- 9. Insert Settlement Details (90 Days)\n"
    sql += chunked_inserts("settlement_details", "(merchant_id, terminal_id, payment_date, statement_date, total_txn_count, sale_amount, settlement_amount, merchant_net_amount)", settlements)

    sql += "-- 10. Insert Settlement Charges (90 Days)\n"
    sql += chunked_inserts("settlement_charges", "(merchant_id, terminal_id, fee_type, fee_date, fee_amount, payment_date, remarks)", charges)

    sql += "-- 11. Insert Health Log (90 Days)\n"
    sql += chunked_inserts("soundbox_health_log", "(merchant_id, terminal_id, serial_number, network_status, battery_health, device_on_off, device_status_datetime, created_date)", health_logs)

    # Adding the support ticket
    sql += """-- 12. Insert Disconnectivity Log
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
"""
    
    with open("dummy_data_insert_90days.sql", "w") as f:
        f.write(sql)

generate_sql()

