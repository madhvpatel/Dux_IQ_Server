# DUX IQ — System Inventory

## Overview
The DUX IQ backend uses a modular architecture combining a Semantic Metrics Layer, an Agent Tooling Layer, and a unified Streamlit Agent.

- **1. Metrics:** Immutable SQL expressions returning aggregated values.

- **2. Tools:** Function wrappers enabling parameter resolution, session bounding, and LLM usage.

- **3. Agents:** Langchain React loops interacting with the local database.

## 1. Metrics Catalog

### `gmv`

- **Name:** Gross Transaction Volume
- **Type:** aggregate
- **Description:** Total payment volume processed across all channels in the period.
- **Tables:** transaction_trends
- **Common Questions:**
  - How much did I collect today?
  - What is my total volume this week?

### `gross_amount`

- **Name:** Gross Sales Amount
- **Type:** aggregate
- **Description:** Gross sales before any deductions (MDR, GST, charges).
- **Tables:** transaction_trends
- **Common Questions:**
  - What are my total gross sales?

### `success_rate`

- **Name:** Transaction Success Rate
- **Type:** aggregate
- **Description:** Percentage of transactions that completed successfully.
- **Tables:** transaction_trends
- **Common Questions:**
  - Why are some payments failing?
  - What is my success rate?

### `refund_rate`

- **Name:** Refund Rate
- **Type:** aggregate
- **Description:** Refunds as a percentage of successful transactions.
- **Tables:** transaction_trends
- **Common Questions:**
  - How many refunds did I give this month?

### `avg_ticket_size`

- **Name:** Avg Ticket Size
- **Type:** aggregate
- **Description:** Average value per successful transaction.
- **Tables:** transaction_trends
- **Common Questions:**
  - What is my average sale amount?

### `void_rate`

- **Name:** Void Rate
- **Type:** aggregate
- **Description:** Percentage of transactions that were voided.
- **Tables:** transaction_trends
- **Common Questions:**
  - How many transactions were cancelled?

### `reversal_count`

- **Name:** Reversal Count
- **Type:** aggregate
- **Description:** Total reversals processed in the period.
- **Tables:** transaction_trends
- **Common Questions:**
  - Were there any reversals on my terminal?

### `preauth_volume`

- **Name:** Pre-Auth Volume
- **Type:** aggregate
- **Description:** Number and value of pre-authorization transactions in the period.
- **Tables:** transaction_trends
- **Common Questions:**
  - How many pre-auth transactions happened?

### `net_settlement`

- **Name:** Net Settlement Amount
- **Type:** aggregate
- **Description:** Amount credited to merchant after all deductions.
- **Tables:** settlement_details
- **Common Questions:**
  - How much will I actually receive?
  - What is my net payout?

### `total_mdr`

- **Name:** Total MDR Charged
- **Type:** aggregate
- **Description:** Total Merchant Discount Rate fees deducted.
- **Tables:** settlement_details
- **Common Questions:**
  - How much am I paying in fees?

### `gst_on_mdr`

- **Name:** GST on MDR
- **Type:** aggregate
- **Description:** GST component of MDR charges (IGST + SGST + CGST).
- **Tables:** settlement_details
- **Common Questions:**
  - What is the tax on my fees?

### `pending_settlement`

- **Name:** Pending Settlement
- **Type:** aggregate
- **Description:** Transactions processed but not yet credited to the merchant.
- **Tables:** transaction_trends
- **Common Questions:**
  - What amount is still pending?
  - What amount is still pending credit?

### `settlement_lag`

- **Name:** Avg Settlement Lag (hours)
- **Type:** aggregate
- **Description:** Average hours between transaction date and settlement credit.
- **Tables:** settlement_details
- **Common Questions:**
  - How long does my money take to arrive?

### `other_charges`

- **Name:** Other Charges
- **Type:** aggregate
- **Description:** Non-MDR charges deducted (rental, service, etc.).
- **Tables:** transaction_trends
- **Common Questions:**
  - What other charges am I being deducted?

### `settlement_charges_breakdown`

- **Name:** Settlement Charge Breakdown
- **Type:** group_by
- **Description:** Fee-type-wise breakdown of settlement charges with GST split.
- **Tables:** settlement_charges
- **Common Questions:**
  - Break down all fees charged to me

### `upi_share`

- **Name:** UPI Transaction Share
- **Type:** aggregate
- **Description:** Percentage of volume through UPI (static + dynamic QR).
- **Tables:** transaction_trends
- **Common Questions:**
  - How much of my business is UPI?

### `card_share`

- **Name:** Card Transaction Share
- **Type:** aggregate
- **Description:** Percentage of volume through card payments.
- **Tables:** transaction_trends
- **Common Questions:**
  - Do more customers pay by card or UPI?

### `card_type_breakdown`

- **Name:** Card Type Breakdown
- **Type:** group_by
- **Description:** Split by card type (CREDIT/DEBIT/PREPAID).
- **Tables:** pos_transaction_details
- **Common Questions:**
  - Which card types do my customers use?

### `card_network_breakdown`

- **Name:** Card Network Breakdown
- **Type:** group_by
- **Description:** Split by card network (Visa / Mastercard / RuPay / Amex).
- **Tables:** pos_transaction_details
- **Common Questions:**
  - Which card networks do my customers use?

### `emi_volume`

- **Name:** EMI Volume
- **Type:** aggregate
- **Description:** Count and value of EMI transactions in the period.
- **Tables:** pos_transaction_details
- **Common Questions:**
  - How much of my sales are on EMI?

### `tip_volume`

- **Name:** Tip Volume Collected
- **Type:** aggregate
- **Description:** Total tip amount collected across POS transactions.
- **Tables:** pos_transaction_details
- **Common Questions:**
  - How much tip did I collect?

### `device_uptime`

- **Name:** Device Uptime
- **Type:** aggregate
- **Description:** Percentage of heartbeat pings where device was ON.
- **Tables:** soundbox_health_log
- **Common Questions:**
  - Was my soundbox on all day?

### `disconnection_count`

- **Name:** Disconnection Events
- **Type:** aggregate
- **Description:** Number of MQTT disconnect events for the merchant's devices.
- **Tables:** soundbox_disconnectivity_log
- **Common Questions:**
  - Why did my soundbox go offline?
  - How many times did my device disconnect?

### `battery_health`

- **Name:** Battery Health (Latest)
- **Type:** latest_row
- **Description:** Most recent battery health reading from the device (text value e.g. 'Good', 'Poor').
- **Tables:** soundbox_health_log
- **Common Questions:**
  - Is my soundbox battery okay?

### `network_quality`

- **Name:** Network Status (Most Common)
- **Type:** aggregate
- **Description:** Most frequent network status value in the period.
- **Tables:** soundbox_health_log
- **Common Questions:**
  - Is my device connectivity stable?

### `last_heartbeat`

- **Name:** Last Heartbeat
- **Type:** latest_row
- **Description:** Timestamp of last successful device ping from tid_master.
- **Tables:** tid_master
- **Common Questions:**
  - When was my terminal last seen online?

### `charging_status`

- **Name:** Charging Status (Latest)
- **Type:** latest_row
- **Description:** Current charging state of the device (e.g. CHARGING / NOT_CHARGING).
- **Tables:** soundbox_health_log
- **Common Questions:**
  - Is my soundbox charging?

### `memory_status`

- **Name:** Memory Status (Latest)
- **Type:** latest_row
- **Description:** Internal and external memory usage of the soundbox.
- **Tables:** soundbox_health_log
- **Common Questions:**
  - Is my soundbox running out of memory?

### `app_version`

- **Name:** App Version (Latest)
- **Type:** latest_row
- **Description:** Application version running on the soundbox.
- **Tables:** soundbox_health_log
- **Common Questions:**
  - What app version is my soundbox running?

### `top_failure_codes`

- **Name:** Top Failure Response Codes
- **Type:** group_by
- **Description:** Top 5 error codes driving transaction failures, enriched with human-readable descriptions.
- **Tables:** pos_transaction_details, response_code_error_details
- **Common Questions:**
  - Why are transactions failing?

### `failure_by_card_type`

- **Name:** Failure Rate by Card Type
- **Type:** group_by
- **Description:** Which card type (CREDIT/DEBIT/PREPAID) has the highest failure rate.
- **Tables:** pos_transaction_details
- **Common Questions:**
  - Do certain cards fail more than others?

### `failure_trend`

- **Name:** Failure Count Trend
- **Type:** group_by
- **Description:** Day-by-day failure count over the selected period.
- **Tables:** transaction_trends
- **Common Questions:**
  - Are failures getting worse over time?

### `merchant_name`

- **Name:** Merchant Name
- **Type:** latest_row
- **Description:** Registered legal name and DBA (doing-business-as) name.
- **Tables:** mid_master
- **Common Questions:**
  - What name is registered for my account?

### `merchant_category`

- **Name:** Merchant Category
- **Type:** latest_row
- **Description:** MCC code and its human-readable description.
- **Tables:** mid_master
- **Common Questions:**
  - What business category am I classified under?

### `merchant_limits`

- **Name:** Transaction Limits
- **Type:** latest_row
- **Description:** Per-transaction, daily, and monthly processing limits.
- **Tables:** mid_master
- **Common Questions:**
  - What are my transaction limits?

### `merchant_bank_info`

- **Name:** Settlement Bank
- **Type:** latest_row
- **Description:** Bank where settlements are credited. account_number intentionally excluded for security.
- **Tables:** mid_master
- **Common Questions:**
  - Which bank account does my settlement go to?

### `merchant_status`

- **Name:** Merchant Status
- **Type:** latest_row
- **Description:** Active/inactive status, business type, and onboarding date.
- **Tables:** mid_master
- **Common Questions:**
  - Is my account active?
  - When was I onboarded?

### `total_mdr_trend`

- **Name:** MDR Trend (Daily)
- **Type:** group_by
- **Description:** Day-by-day MDR deduction over the selected period.
- **Tables:** transaction_trends
- **Common Questions:**
  - Am I paying more fees now than before?
  - Show me my MDR trend

### `total_gst_trend`

- **Name:** GST Trend (Daily)
- **Type:** group_by
- **Description:** Day-by-day GST deduction over the selected period.
- **Tables:** transaction_trends
- **Common Questions:**
  - What is the trend of GST on my fees?

### `net_settlement_trend`

- **Name:** Net Settlement Trend (Daily)
- **Type:** group_by
- **Description:** Day-by-day net settlement payout trend.
- **Tables:** transaction_trends
- **Common Questions:**
  - What is the trend of my net payouts?

### `effective_mdr_rate`

- **Name:** Effective MDR Rate
- **Type:** aggregate
- **Description:** Blended MDR percentage across all transaction types.
- **Tables:** transaction_trends
- **Common Questions:**
  - What is my effective fee rate?

## 2. Tools Catalog

### `get_metric`

**Description:** Fetch a single pre-defined metric for the merchant.

### `compare_metric`

**Description:** Period-over-period comparison for any metric.

### `get_payment_mix`

**Description:** Break down transaction volume by payment channel or card type.

### `get_settlement_summary`

**Description:** Full settlement breakdown for the merchant.

### `get_failure_analysis`

**Description:** Return top failure codes enriched with human-readable descriptions and tips.

### `get_device_health`

**Description:** Aggregates soundbox health from health_log and disconnectivity_log.

### `get_terminal_list`

**Description:** List all terminals for the merchant from tid_master.

### `detect_anomaly`

**Description:** Detect whether a metric's current value is anomalous vs its 90-day baseline.

### `get_merchant_profile`

**Description:** Fetch merchant identity, category, processing limits, and settlement bank.

### `get_settlement_charges`

**Description:** Dedicated fee breakdown from the settlement_charges table.

### `list_transactions`

**Description:** List individual transactions from pos_transaction_details.

### `get_transaction_detail`

**Description:** Fetch a single transaction row by transaction_id.

### `list_settlements`

**Description:** List individual settlement records from settlement_details.

### `get_settlement_detail`

**Description:** Fetch a single settlement row with full fee breakdown.

## 3. Agents

### `Merchant Intelligence Agent (agent_app.py)`

The primary agent powering the DUX IQ UI. It utilizes the LangChain ReAct loop to interact with the LLM (Qwen3-32b) using the tools provided above.

- **Model:** `qwen/qwen3-32b` via Groq
- **Capabilities:** Executes standard multi-turn reasoning and data lookup using tool calls. Uses session memory, a persistent date anchor, and the ChromaDB bank knowledge base to formulate insights.