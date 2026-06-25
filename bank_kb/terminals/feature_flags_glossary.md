# Terminal Feature Flags Glossary

This document provides plain-English definitions for the boolean feature flags found in the `tid_features_master` table. 
These flags determine which payment modes, reporting types, and services are enabled on a specific terminal (TID).

| Feature Flag | Meaning / Description |
|---|---|
| `batch_summary_enabled` | Allows the merchant to print a summary of all transactions in the current open batch. |
| `detail_report_enabled` | Allows printing a detailed report of individual transactions in the open batch. |
| `settlement_enabled` | Allows the merchant to initiate a manual batch settlement from the terminal. |
| `force_settlement_enabled` | Allows forcing a batch settlement even if the terminal detects pending or offline transactions. |
| `bharat_qr_report_enabled` | Enables printing a report specifically for Bharat QR (BQR) transactions. |
| `preauth_report_enabled` | Enables printing a report for pre-authorization transactions. |
| `last_batch_summary_enabled` | Allows printing the summary report of the immediately preceding (already closed) batch. |
| `sale_enabled` | Standard retail card sale transaction is enabled. |
| `void_enabled` | Allows the merchant to cancel (void) a transaction before the batch is settled. |
| `refund_enabled` | Allows the merchant to process a refund for a previously settled transaction. |
| `pre_auth_enabled` | Allows blocking funds on a customer's card (pre-authorization) before capturing them later. Useful for hotels/rentals. |
| `auth_completion_enabled` | Enables capturing the funds that were blocked during a prior `pre_auth_enabled` transaction. |
| `contactless_enabled` | NFC (Tap to Pay) card acceptance is enabled. |
| `magstripe_enabled` | Magnetic stripe card swiping is enabled. |
| `fallback_enabled` | Allows fallback to magnetic stripe if the chip reader fails to read the card. |
| `moto_enabled` | Mail Order / Telephone Order transactions (entering card number manually without the card present). |
| `upi_enabled` | Dynamic UPI QR code generation and acceptance on the terminal. |
| `sms_pay_enabled` | Allows the merchant to trigger a payment link sent via SMS to the customer. |
| `cash_at_pos_enabled` | Enables customers to withdraw cash using their debit card at the POS terminal. |
| `pay_by_points_enabled` | Allows customers to redeem loyalty reward points to pay for a transaction. |
| `visa_enabled` | Acceptance of Visa network cards is enabled. |
| `mastercard_enabled` | Acceptance of Mastercard network cards is enabled. |
| `rupay_enabled` | Acceptance of RuPay network cards is enabled. |
| `amex_enabled` | Acceptance of American Express (Amex) network cards is enabled. |
| `diners_enabled` | Acceptance of Diners Club network cards is enabled. |
| `unionpay_enabled` | Acceptance of UnionPay network cards is enabled. |
| `jcb_enabled` | Acceptance of JCB network cards is enabled. |
| `maestro_enabled` | Acceptance of Maestro network cards is enabled. |
| `emi_enabled` | Generic Equated Monthly Installment (EMI) payment capability on the terminal. |
| `dc_emi_enabled` | Standard Debit Card EMI. Allows customers to convert transactions into EMIs using their debit card limit. |
| `cc_emi_enabled` | Standard Credit Card EMI. Allows customers to convert transactions into EMIs using their credit card. |
| `brand_dc_emi_enabled` | Brand-subvened Debit Card EMI. Specific promotional EMI offers sponsored by brands (e.g., Apple, Samsung) for debit cards. **Do not confuse with Dynamic Currency Conversion (DCC).** |
| `brand_cc_emi_enabled` | Brand-subvened Credit Card EMI. Promotional EMI offers sponsored by brands for credit cards. |
| `bharat_qr_enabled` | Bharat QR code display and payment acceptance is enabled. |
| `any_receipt_enabled` | Allows re-printing the receipt for any transaction in the current batch. |
| `last_receipt_enabled` | Allows re-printing the receipt for the most recent transaction. |
| `default_charge_slip_enabled` | Configures the terminal to print a physical charge slip (receipt) by default. |
| `tip_enabled` | Allows adding a tip amount to a transaction (common in restaurants/F&B). |
| `dcc_enabled` | Dynamic Currency Conversion. Allows foreign cardholders to pay in their home currency instead of INR. |
| `international_card_enabled` | Acceptance of international (non-Indian issued) cards is enabled. |
| `dual_mode_enabled` | Allows the terminal to operate in both standalone and integrated mode. |
| `static_qr_notification_enabled`| Enables sound/print notifications when payments are received on a static QR code linked to the terminal. |
| `block_cc_enabled` | Specifically blocks credit card transactions, only allowing debit/prepaid. |
| `block_dc_enabled` | Specifically blocks debit card transactions. |
| `block_prepaid_enabled` | Specifically blocks prepaid card values. |
| `integration_mode_enabled` | Terminal is connected to a billing system / ECR continuously via wire/network. |
| `app_to_app_enabled` | Terminal app acts as a slave payment to a master POS app running on the same device. |
| `usb_enabled` | Communication via USB (for integrated setups). |
| `cloud_enabled` | Cloud-based payment initiation and status retrieval (Cloud ECR). |
| `foreground_enabled` | Terminal UI remains pinned to the foreground. |
| `clear_reversal_enabled` | Allows clearing stuck/pending reversals. |
| `load_money_enabled` | Enables loading funds into a prepaid card/wallet at the terminal. |
| `order_id_enabled` | Captures customized Order ID / Invoice Number during the payment flow. |
| `planet_enabled` | Integration with Planet Tax Free / DCC solutions. |
| `hitachi_enabled` | Specific parameter for Hitachi switch routing. |
| `pluxee_enabled` | Acceptance of Pluxee (formerly Sodexo) meal/benefit cards. |
| `auto_settlement_enabled` | Terminal automatically closes the batch and settles at a pre-configured time daily without manual intervention. |
