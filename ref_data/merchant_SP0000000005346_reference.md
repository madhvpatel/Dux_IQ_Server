# Merchant Ground-Truth Reference — SP0000000005346
*Use this file to instantly verify any number the agent reports.*

## Quick Reference Cheatsheet

| Metric | Correct Value | Source table |
|--------|--------------|--------------|
| Merchant name | Arora Apparels (Arora Clothing Store) | mid_master |
| MCC | 5651.0 | mid_master |
| Terminal ID | EP005946 | tid_master |
| Last heartbeat | 2026-04-13 01:25:40.690107 | tid_master |
| **GMV last 7d (Apr 20-27)** | **₹367,181.00** | transaction_trends |
| **GMV all time (all rows)** | **₹1,685,677.00** | transaction_trends |
| Transactions last 7d | 249 total / 187 success / 27 failed | transaction_trends |
| Success rate last 7d | 75.1% | transaction_trends |
| **Pending settlement last 7d** | **₹26,636.28** | transaction_trends |
| **Pending settlement total (all rows)** | **₹137,356.10** | transaction_trends |
| Net settlement (only batch) | ₹84,624.21 | settlement_details |
| Sale amount in batch | ₹106,716.88 | settlement_details |
| MDR charged | ₹4,513.00 | settlement_details |
| GST on MDR | ₹812.34 | settlement_details |
| Settlement payment_date | 2026-04-20 | settlement_details |
| Settlement statement_date | 2026-04-21 | settlement_details |
| **Last raw transaction date** | **2026-04-12** | pos_transaction_details |
| Total raw transactions | 40 (Feb 15 – Apr 12) | pos_transaction_details |
| **Last health log date** | **2026-04-05** | soundbox_health_log |
| Most recent battery | 50% (at 2026-04-05 23:22:05.474448) | soundbox_health_log |
| Most recent network | GOOD | soundbox_health_log |
| Most recent charging | 1 | soundbox_health_log |

---
## Merchant Profile (`mid_master`)
| Field | Value |
|-------|-------|
| merchant_id | SP0000000005346 |
| merchant_name | Arora Apparels |
| merchant_dba_name | Arora Clothing Store |
| merchant_category_code | 5651.0 |
| merchant_category_code_descr | Clothing |
| email_id | neha.arora@gmail.com |
| mobile_number | 9100000646 |
| merchant_status | ACTIVE |
| merchant_legal_name | Arora Apparels Pvt Ltd |
| merchant_contact_name | Neha Arora |
| one_time_limit | 1000000.0 |
| monthly_limit | 100000000.0 |
| daily_limit | 1000000.0 |
| establishment_date | 2024-11-19 |
| business_type | Retail |
| sales_person_name | Anil Kapoor |
| sales_person_email_id | anil@company.com |
| sales_person_contact_number | 9876543211 |
| gst_number | 31ABCDE1234F1Z7 |
| permanent_account_number | ABCDE1646F |
| contact_person_name | Neha Arora |
| website_url | www.aroraApparels.com |
| ifsc | SBIN0004321 |
| bank_name | State Bank of India |
| account_holder_name | Neha Arora |
| account_type | SAVINGS |
| bank_account_number | 001000000646 |
| authorised_signer_name | Neha Arora |
| authorised_signer_date_of_birth | 1990-01-01 |
| created_by | system |
| created_date | 2026-04-13 20:22:32.688513 |

## Terminal (`tid_master`)
| Field | Value |
|-------|-------|
| terminal_id | EP005946 |
| merchant_id | SP0000000005346 |
| terminal_type | Android POS |
| terminal_model | P3000 |
| terminal_status | ACTIVE |
| virtual_payment_address | ep005946@okaxis |
| state_code | WB |
| state_name | West Bengal |
| city | Kolkata |
| pincode | 700001.0 |
| address | Kolkata Main Road |
| soundbox_language | TA |
| created_by | script |
| created_date | 2026-04-13 19:52:09.850880 |
| modified_date | None |
| modified_by | None |
| last_heart_beat | 2026-04-13 01:25:40.690107 |

## Terminal Features (`tid_features_master`)
| Field | Value |
|-------|-------|
| merchant_id | SP0000000005346 |
| terminal_id | EP005946 |
| batch_summary_enabled | False |
| detail_report_enabled | False |
| settlement_enabled | False |
| force_settlement_enabled | True |
| bharat_qr_report_enabled | True |
| preauth_report_enabled | False |
| last_batch_summary_enabled | True |
| sale_enabled | True |
| void_enabled | True |
| refund_enabled | True |
| pre_auth_enabled | False |
| auth_completion_enabled | False |
| contactless_enabled | True |
| magstripe_enabled | False |
| fallback_enabled | True |
| moto_enabled | False |
| upi_enabled | False |
| sms_pay_enabled | False |
| cash_at_pos_enabled | True |
| pay_by_points_enabled | True |
| visa_enabled | True |
| mastercard_enabled | False |
| rupay_enabled | True |
| amex_enabled | False |
| diners_enabled | True |
| unionpay_enabled | True |
| jcb_enabled | False |
| maestro_enabled | False |
| emi_enabled | False |
| dc_emi_enabled | False |
| cc_emi_enabled | False |
| brand_dc_emi_enabled | True |
| brand_cc_emi_enabled | True |
| bharat_qr_enabled | False |
| any_receipt_enabled | False |
| last_receipt_enabled | False |
| default_charge_slip_enabled | True |
| tip_enabled | False |
| dcc_enabled | False |
| international_card_enabled | True |
| dual_mode_enabled | True |
| static_qr_notification_enabled | True |
| block_cc_enabled | True |
| block_dc_enabled | True |
| block_prepaid_enabled | False |
| integration_mode_enabled | True |
| app_to_app_enabled | False |
| usb_enabled | False |
| cloud_enabled | False |
| foreground_enabled | False |
| clear_reversal_enabled | False |
| load_money_enabled | True |
| order_id_enabled | True |
| planet_enabled | True |
| hitachi_enabled | True |
| pluxee_enabled | False |
| auto_settlement_enabled | True |
| created_by | None |
| created_date | 2026-04-20 13:27:03.421866 |
| modified_by | None |
| modified_date | None |

## Transaction Trends (`transaction_trends`) — Daily Aggregates
*10 rows spanning 2026-04-12 → 2026-04-21. Primary source for GMV, success rate, pending.*

| txn_date | total_txn_count | success_txn_count | failed_txn_count | total_txn_amount | success_txn_amount | failed_txn_amount | gross_amount | total_mdr | total_gst | net_settlement_amount | pending_settlement_amount | refund_txn_count | void_txn_count | reversal_count | other_charges |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 2026-04-21 | 44 | 33 | 6 | 124256.0 | 93192.0 | 16944.0 | 93192.0 | 1863.84 | 335.49 | 73144.99 | 8387.28 | 5 | 2 | 2 | 3727.68 |
| 2026-04-20 | 205 | 154 | 21 | 242925.0 | 182490.0 | 24885.0 | 182490.0 | 3649.8 | 656.96 | 153298.24 | 18249.0 | 21 | 10 | 6 | 0.0 |
| 2026-04-19 | 177 | 136 | 21 | 240189.0 | 184552.0 | 28497.0 | 184552.0 | 3691.04 | 664.39 | 157507.53 | 22146.24 | 14 | 9 | 7 | 3691.04 |
| 2026-04-18 | 121 | 86 | 13 | 133221.0 | 94686.0 | 14313.0 | 94686.0 | 1893.72 | 340.87 | 83797.55 | 5681.16 | 7 | 6 | 4 | 946.86 |
| 2026-04-17 | 182 | 131 | 22 | 102284.0 | 73622.0 | 12364.0 | 73622.0 | 1472.44 | 265.04 | 65354.08 | 5153.54 | 9 | 9 | 7 | 1472.44 |
| 2026-04-16 | 86 | 65 | 9 | 143276.0 | 108290.0 | 14994.0 | 108290.0 | 2165.8 | 389.84 | 89657.46 | 11911.9 | 9 | 4 | 3 | 1082.9 |
| 2026-04-15 | 75 | 56 | 8 | 139125.0 | 103880.0 | 14840.0 | 103880.0 | 2077.6 | 373.97 | 90298.43 | 10388.0 | 6 | 4 | 3 | 0.0 |
| 2026-04-14 | 38 | 30 | 5 | 76684.0 | 60540.0 | 10090.0 | 60540.0 | 1210.8 | 217.94 | 53259.06 | 7870.2 | 2 | 2 | 1 | 1816.2 |
| 2026-04-13 | 144 | 107 | 20 | 133056.0 | 98868.0 | 18480.0 | 98868.0 | 1977.36 | 355.92 | 86112.0 | 8898.12 | 7 | 7 | 4 | 3954.72 |
| 2026-04-12 | 179 | 141 | 25 | 350661.0 | 276219.0 | 48975.0 | 276219.0 | 5524.38 | 994.39 | 223389.47 | 38670.66 | 18 | 9 | 5 | 11048.76 |

## Individual Transactions (`pos_transaction_details`)
*40 rows. Range: Feb 15 2026 → Apr 12 2026. Note: pos_transaction_details has NO data after Apr 12.*

| transaction_date | amount | response_code | response_description | status_derived | payment_channel | card_type | transaction_type | terminal_id | retrieval_reference_number | settlement_status | transaction_id |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 2026-04-12 09:21:53.776961 | 1525.48 | 00 | Approved | SUCCESS | POS | DEBIT | SALE | EP005946 | 131488691303 | SETTLED | TXN16EP005946 |
| 2026-04-12 03:51:58.883226 | 725.81 | 00 | Approved | SUCCESS | POS | CREDIT | SALE | EP005946 | 369586908428 | SETTLED | TXN23EP005946 |
| 2026-04-11 17:46:43.700086 | 227.42 | 00 | Approved | SUCCESS | POS | CREDIT | SALE | EP005946 | 086298416648 | SETTLED | TXN37EP005946 |
| 2026-04-11 03:17:22.102626 | 100.0 | 61 | Exceeds withdrawal limit | FAILED | POS | CREDIT | SALE | EP005946 | 589215147917 | FAILED | TXN39EP005946 |
| 2026-04-08 08:34:05.900055 | 657.17 | 00 | Approved | SUCCESS | POS | CREDIT | SALE | EP005946 | 838253899712 | SETTLED | TXN6EP005946 |
| 2026-04-07 14:43:51.829980 | 100.0 | 65 | Exceeds withdrawal frequency | FAILED | POS | CREDIT | SALE | EP005946 | 099276892720 | FAILED | TXN28EP005946 |
| 2026-04-05 16:25:41.755193 | 429.33 | 00 | Approved | SUCCESS | POS | DEBIT | SALE | EP005946 | 675131460696 | SETTLED | TXN22EP005946 |
| 2026-03-29 20:03:54.229555 | 1774.66 | 00 | Approved | SUCCESS | POS | CREDIT | SALE | EP005946 | 608973730679 | SETTLED | TXN19EP005946 |
| 2026-03-28 17:27:21.174076 | 1514.98 | 00 | Approved | SUCCESS | POS | CREDIT | SALE | EP005946 | 022822019949 | SETTLED | TXN21EP005946 |
| 2026-03-27 21:05:14.720014 | 1431.03 | 00 | Approved | SUCCESS | POS | CREDIT | SALE | EP005946 | 754462517750 | SETTLED | TXN26EP005946 |
| 2026-03-27 00:41:22.321649 | 1147.05 | 00 | Approved | SUCCESS | POS | CREDIT | SALE | EP005946 | 633862708274 | SETTLED | TXN27EP005946 |
| 2026-03-25 16:43:01.377816 | 100.0 | 61 | Exceeds withdrawal limit | FAILED | POS | DEBIT | SALE | EP005946 | 282908929069 | FAILED | TXN15EP005946 |
| 2026-03-24 21:46:51.418527 | 1716.62 | 00 | Approved | SUCCESS | POS | CREDIT | SALE | EP005946 | 236346703685 | SETTLED | TXN11EP005946 |
| 2026-03-23 17:26:03.217107 | 1292.89 | 00 | Approved | SUCCESS | POS | DEBIT | SALE | EP005946 | 066600114198 | SETTLED | TXN40EP005946 |
| 2026-03-23 01:37:55.841197 | 2026.37 | 00 | Approved | SUCCESS | POS | CREDIT | SALE | EP005946 | 064466143183 | SETTLED | TXN9EP005946 |
| 2026-03-22 09:20:48.359570 | 100.0 | 51 | Insufficient funds | FAILED | POS | DEBIT | SALE | EP005946 | 734490320605 | FAILED | TXN2EP005946 |
| 2026-03-21 16:59:04.686943 | 100.0 | 61 | Exceeds withdrawal limit | FAILED | POS | CREDIT | SALE | EP005946 | 337807250616 | FAILED | TXN20EP005946 |
| 2026-03-20 00:36:44.814327 | 1097.89 | 00 | Approved | SUCCESS | POS | DEBIT | SALE | EP005946 | 963347492745 | SETTLED | TXN24EP005946 |
| 2026-03-19 16:17:29.265053 | 1113.23 | 00 | Approved | SUCCESS | POS | CREDIT | SALE | EP005946 | 294511478176 | SETTLED | TXN34EP005946 |
| 2026-03-19 03:44:27.718764 | 1047.49 | 00 | Approved | SUCCESS | POS | CREDIT | SALE | EP005946 | 689942375513 | SETTLED | TXN31EP005946 |
| 2026-03-19 01:44:04.560885 | 100.0 | 65 | Exceeds withdrawal frequency | FAILED | POS | CREDIT | SALE | EP005946 | 120262120881 | FAILED | TXN5EP005946 |
| 2026-03-18 12:35:39.026121 | 252.44 | 00 | Approved | SUCCESS | POS | CREDIT | SALE | EP005946 | 416391334588 | SETTLED | TXN25EP005946 |
| 2026-03-18 00:48:07.963194 | 1786.47 | 00 | Approved | SUCCESS | POS | DEBIT | SALE | EP005946 | 052041458467 | SETTLED | TXN38EP005946 |
| 2026-03-16 10:52:01.250718 | 567.78 | 00 | Approved | SUCCESS | POS | DEBIT | SALE | EP005946 | 743616821574 | SETTLED | TXN36EP005946 |
| 2026-03-14 16:22:51.805327 | 1593.71 | 00 | Approved | SUCCESS | POS | CREDIT | SALE | EP005946 | 834246189392 | SETTLED | TXN10EP005946 |
| 2026-03-13 14:39:39.863830 | 100.0 | 61 | Exceeds withdrawal limit | FAILED | POS | CREDIT | SALE | EP005946 | 461581322266 | FAILED | TXN12EP005946 |
| 2026-03-13 04:16:28.455914 | 1888.07 | 00 | Approved | SUCCESS | POS | DEBIT | SALE | EP005946 | 659644632128 | SETTLED | TXN29EP005946 |
| 2026-03-13 02:16:41.314328 | 1819.11 | 00 | Approved | SUCCESS | POS | DEBIT | SALE | EP005946 | 002819749602 | SETTLED | TXN1EP005946 |
| 2026-03-10 14:51:24.070648 | 736.26 | 00 | Approved | SUCCESS | POS | CREDIT | SALE | EP005946 | 219251435127 | SETTLED | TXN32EP005946 |
| 2026-03-09 16:28:09.391669 | 100.0 | 51 | Insufficient funds | FAILED | POS | CREDIT | SALE | EP005946 | 336079204464 | FAILED | TXN18EP005946 |
| 2026-03-08 20:14:58.896058 | 1440.48 | 00 | Approved | SUCCESS | POS | DEBIT | SALE | EP005946 | 034273690124 | SETTLED | TXN4EP005946 |
| 2026-03-05 22:34:36.556238 | 1803.75 | 00 | Approved | SUCCESS | POS | DEBIT | SALE | EP005946 | 640059735475 | SETTLED | TXN7EP005946 |
| 2026-02-26 16:33:40.159321 | 1279.4 | 00 | Approved | SUCCESS | POS | CREDIT | SALE | EP005946 | 578334193931 | SETTLED | TXN30EP005946 |
| 2026-02-25 09:58:33.202683 | 1451.56 | 00 | Approved | SUCCESS | POS | DEBIT | SALE | EP005946 | 175389650791 | SETTLED | TXN33EP005946 |
| 2026-02-25 02:31:08.621149 | 1770.47 | 00 | Approved | SUCCESS | POS | CREDIT | SALE | EP005946 | 643738291430 | SETTLED | TXN13EP005946 |
| 2026-02-22 08:49:36.177584 | 1543.04 | 00 | Approved | SUCCESS | POS | DEBIT | SALE | EP005946 | 395333547332 | SETTLED | TXN8EP005946 |
| 2026-02-21 22:16:58.090694 | 366.75 | 00 | Approved | SUCCESS | POS | CREDIT | SALE | EP005946 | 687193692529 | SETTLED | TXN17EP005946 |
| 2026-02-21 17:44:09.971447 | 928.29 | 00 | Approved | SUCCESS | POS | DEBIT | SALE | EP005946 | 442571385377 | SETTLED | TXN35EP005946 |
| 2026-02-17 19:53:27.543965 | 100.0 | 65 | Exceeds withdrawal frequency | FAILED | POS | DEBIT | SALE | EP005946 | 692127822253 | FAILED | TXN14EP005946 |
| 2026-02-15 04:44:37.758850 | 940.71 | 00 | Approved | SUCCESS | POS | CREDIT | SALE | EP005946 | 960125468693 | SETTLED | TXN3EP005946 |

### Response Codes Used (joined with descriptions)
| code | description | detail | merchant_tip |
|------|-------------|--------|--------------|
| 00 | None | None | None |
| 51 | None | None | None |
| 61 | None | None | None |
| 65 | Exceeds withdrawal frequency | The customer's bank has a limit on how many times a card can be used in a day. That limit has been hit. Nothing is wrong with the card itself. | Can the customer pay using a different card of the same bank? |

## Settlement Details (`settlement_details`)
*1 row only — single batch. No settlement_status column exists in this table.*

| Field | Value |
|-------|-------|
| merchant_id | SP0000000005346 |
| terminal_id | EP005946 |
| payment_date | 2026-04-20 |
| statement_date | 2026-04-21 |
| settlement_time | 2026-04-21 10:00:00 |
| total_txn_count | 105 |
| sale_txn_count | 89 |
| refund_txn_count | 5 |
| void_txn_count | 3 |
| failed_txn_count | 7 |
| sale_amount | 106716.88 |
| refund_amount | 5995.33 |
| void_amount | 3597.2 |
| failed_amount | 8393.46 |
| mdr_fixed | 0.0 |
| mdr_percent | 2.0 |
| merchant_discount_fee | 4513.0 |
| mdr_igst | 0.0 |
| mdr_sgst | 406.17 |
| mdr_cgst | 406.17 |
| mdr_cess | 0.0 |
| mdr_share_fixed | 0.0 |
| mdr_share_percent | 30.0 |
| mdr_share_amount | 1353.9 |
| bank_fee | 533.58 |
| bank_fee_igst | 96.05 |
| bank_fee_sgst | 0.0 |
| bank_fee_cgst | 0.0 |
| bank_fee_cess | 0.0 |
| bank_net_amount | 106183.3 |
| provider_fee_fixed | 0.0 |
| provider_fee_percent | 1.0 |
| provider_discount_fee | 1067.17 |
| provider_fee_igst | 192.09 |
| provider_fee_sgst | 0.0 |
| provider_fee_cgst | 0.0 |
| provider_fee_cess | 0.0 |
| provider_net_amount | 105649.71 |
| surcharge_fixed | 0.0 |
| surcharge_percent | 0.0 |
| surcharge_amount | 10772.0 |
| settlement_currency | INR |
| settlement_amount | 100721.55 |
| merchant_net_amount | 84624.21 |
| remarks | Clean insert: no double counting, net aligned with charges |

## Settlement Charges (`settlement_charges`)
| merchant_id | terminal_id | fee_type | fee_date | fee_amount | payment_date | igst | sgst | cgst | remarks | processing_date | reject_reason |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| SP0000000005346 | EP005946 | GST | 2026-04-20 | 5040.0 | 2026-04-23 | 907.2 | 0.0 | 0.0 | GST applied | 2026-04-21 | None |
| SP0000000005346 | EP005946 | PEN | 2026-04-20 | 404.0 | 2026-04-22 | 72.72 | 0.0 | 0.0 | Penalty for late settlement | 2026-04-21 | None |
| SP0000000005346 | EP005946 | CBK | 2026-04-20 | 3121.0 | 2026-04-23 | 0.0 | 280.89 | 280.89 | Chargeback fee | 2026-04-21 | None |
| SP0000000005346 | EP005946 | FEE | 2026-04-20 | 2207.0 | 2026-04-21 | 0.0 | 198.63 | 198.63 | Platform service fee | 2026-04-21 | None |
| SP0000000005346 | EP005946 | MDR | 2026-04-20 | 4513.0 | 2026-04-21 | 0.0 | 406.17 | 406.17 | MDR charges | 2026-04-21 | None |

## Soundbox Health Log (`soundbox_health_log`)
*100 rows. Last entry: 2026-04-05 23:22:05.474448. Device has not reported since Apr 5.*

| battery_health | network_status | charging_status | device_on_off | device_status_datetime | app_version | p_date | created_date |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 50 | GOOD | 1 | None | None | 1.0.0.2 | 2026-04-05 | 2026-04-05 23:22:05.474448 |
| 60 | Bad | 1 | None | None | 1.0.0.2 | 2026-04-05 | 2026-04-05 21:28:10.690261 |
| 55 | GOOD | 0 | 0 | 2026-04-04 11:06:37.870216 | 1.0.0.4 | 2026-04-04 | 2026-04-04 11:06:37.870216 |
| 45 | Normal | 0 | 1 | 2026-04-02 18:17:47.741995 | 1.0.0.1 | 2026-04-02 | 2026-04-02 18:17:47.741995 |
| 90 | Normal | 0 | 0 | 2026-04-02 07:57:39.640532 | 1.0.0.4 | 2026-04-02 | 2026-04-02 07:57:39.640532 |
| 90 | GOOD | 0 | 0 | 2026-03-31 11:38:25.800777 | 1.0.0.1 | 2026-03-31 | 2026-03-31 11:38:25.800777 |
| 60 | Bad | 0 | 0 | 2026-03-30 14:11:45.508059 | 1.0.0.1 | 2026-03-30 | 2026-03-30 14:11:45.508059 |
| 60 | Bad | 1 | None | None | 1.0.0.4 | 2026-03-30 | 2026-03-30 13:23:57.092675 |
| 50 | Poor | 0 | 0 | 2026-03-30 06:10:07.935078 | 1.0.0.2 | 2026-03-30 | 2026-03-30 06:10:07.935078 |
| 55 | GOOD | 0 | 1 | 2026-03-29 12:18:13.272096 | 1.0.0.4 | 2026-03-29 | 2026-03-29 12:18:13.272096 |
| 55 | GOOD | 1 | None | None | 1.0.0.2 | 2026-03-28 | 2026-03-28 18:43:58.943928 |
| 70 | Bad | 1 | None | None | 1.0.0.2 | 2026-03-28 | 2026-03-28 12:14:53.945135 |
| 25 | Bad | 1 | None | None | 1.0.0.2 | 2026-03-28 | 2026-03-28 03:39:23.048363 |
| 35 | GOOD | 1 | None | None | 1.0.0.3 | 2026-03-27 | 2026-03-27 15:21:33.091769 |
| 65 | Normal | 1 | None | None | 1.0.0.1 | 2026-03-26 | 2026-03-26 02:46:10.771803 |
| 45 | Poor | 0 | 0 | 2026-03-24 04:15:53.393564 | 1.0.0.4 | 2026-03-24 | 2026-03-24 04:15:53.393564 |
| 80 | Poor | 1 | None | None | 1.0.0.2 | 2026-03-23 | 2026-03-23 19:16:45.626382 |
| 15 | Poor | 1 | None | None | 1.0.0.3 | 2026-03-21 | 2026-03-21 11:20:21.729500 |
| 65 | Normal | 0 | 0 | 2026-03-20 14:15:49.871591 | 1.0.0.1 | 2026-03-20 | 2026-03-20 14:15:49.871591 |
| 15 | Bad | 1 | None | None | 1.0.0.3 | 2026-03-20 | 2026-03-20 03:22:20.352463 |
| 10 | Poor | 1 | None | None | 1.0.0.3 | 2026-03-20 | 2026-03-20 02:22:51.024528 |
| 65 | Normal | 1 | None | None | 1.0.0.2 | 2026-03-19 | 2026-03-19 23:00:50.035501 |
| 80 | GOOD | 1 | None | None | 1.0.0.4 | 2026-03-17 | 2026-03-17 16:21:27.649033 |
| 20 | Normal | 0 | 0 | 2026-03-17 06:33:25.404831 | 1.0.0.1 | 2026-03-17 | 2026-03-17 06:33:25.404831 |
| 60 | Normal | 1 | None | None | 1.0.0.1 | 2026-03-15 | 2026-03-15 16:46:26.871479 |
*... 75 older entries — see JSON file for full data*

## Soundbox Disconnectivity Log (`soundbox_disconnectivity_log`)
| p_date | created_date | mqttconstatus | reason | terminal_id | serial_number |
| --- | --- | --- | --- | --- | --- |
| 2026-04-04 | 2026-04-04 04:15:42.556983 | 0000 | None | EP005946 | 00001502P1000102047 |
| 2026-04-03 | 2026-04-03 02:05:18.710439 | 5 | None | EP005946 | 00001502P1000102047 |
| 2026-03-25 | 2026-03-25 01:14:50.245121 | 9998 | None | EP005946 | 00001502P1000102047 |
| 2026-03-25 | 2026-03-25 21:03:04.040171 | 5 | None | EP005946 | 00001502P1000102047 |
| 2026-03-13 | 2026-03-13 06:22:49.151373 | 4 | None | EP005946 | 00001502P1000102047 |
| 2026-03-11 | 2026-03-11 22:03:05.915363 | 5 | None | EP005946 | 00001502P1000102047 |
| 2026-03-07 | 2026-03-07 04:34:39.815448 | 4 | None | EP005946 | 00001502P1000102047 |
| 2026-02-24 | 2026-02-24 16:00:02.370370 | 9999 | Outdated version | EP005946 | 00001502P1000102047 |
| 2026-02-15 | 2026-02-15 15:20:57.750570 | 9999 | Outdated version | EP005946 | 00001502P1000102047 |
| 2026-01-31 | 2026-01-31 13:10:15.544983 | 9998 | None | EP005946 | 00001502P1000102047 |
| 2026-01-31 | 2026-01-31 00:31:14.933472 | 0000 | None | EP005946 | 00001502P1000102047 |
| 2026-01-30 | 2026-01-30 23:12:37.240979 | 5 | None | EP005946 | 00001502P1000102047 |
| 2026-01-25 | 2026-01-25 16:06:31.760686 | 5 | None | EP005946 | 00001502P1000102047 |
| 2026-01-22 | 2026-01-22 00:37:55.490567 | 0 | tcp_closed | EP005946 | 00001502P1000102047 |
| 2026-01-17 | 2026-01-17 15:55:49.446337 | 9998 | None | EP005946 | 00001502P1000102047 |
| 2026-01-17 | 2026-01-17 23:13:42.969211 | 5 | None | EP005946 | 00001502P1000102047 |
| 2026-01-13 | 2026-01-13 08:23:20.275599 | 4 | None | EP005946 | 00001502P1000102047 |
| 2026-01-13 | 2026-01-13 20:19:07.300573 | 5 | None | EP005946 | 00001502P1000102047 |
| 2026-01-13 | 2026-01-13 05:54:09.884894 | 9999 | Outdated version | EP005946 | 00001502P1000102047 |
| 2026-01-06 | 2026-01-06 06:57:36.877940 | 9998 | None | EP005946 | 00001502P1000102047 |
