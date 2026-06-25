# ICICI Merchant Offer Recommendation Playbook

## What this playbook is for
This file maps common merchant symptoms to the ICICI product that is usually the best fit.

Use it when the merchant asks:
- what should ICICI recommend for my business
- which ICICI product fits my current problem
- would POS, QR, Sound Box, Online Collections, Instant Settlement, or Merchant OD help more

## Symptom: cashflow is tight

### First product to consider
- **Merchant OD**

### Why
- If the real problem is day-to-day liquidity, a lending or overdraft product is usually a better fit than changing the acceptance stack.
- Merchant OD is the direct ICICI product for short-term merchant liquidity.

### Also consider
- **Instant Settlement**

### Important caution
- If the merchant already has a **held payout**, instant settlement is not the first fix.
- A hold or compliance issue should be resolved first; instant settlement helps payout speed, not held-money release.

## Symptom: payouts feel too slow

### First product to consider
- **Instant Settlement**

### Why
- This is the ICICI product positioned around faster fund availability after collections.

### What to verify first
- whether the merchant's issue is ordinary payout timing or an actual hold
- whether the relevant payment channel is eligible

### Do not recommend as the primary fix when
- payouts are already marked **HELD**
- the merchant's issue is unresolved KYC, reserves, or risk review

## Symptom: card acceptance matters, or cards are a large share of business

### First product to consider
- **POS**

### Why
- POS supports cards as well as UPI and contactless flows.
- It is the best fit when the merchant needs:
  - card acceptance
  - EMI
  - DCC
  - pre-authorization
  - billing or ERP integration

### Typical merchant types
- electronics
- higher-ticket retail
- hotels and travel
- stores that want integrated checkout

## Symptom: many counters or multiple stores need fast confirmation

### First product to consider
- **Sound Box**

### Also consider
- **UPI QR**

### Why
- ICICI positions Sound Box around instant voice confirmation, store-wise QR deployment, and unified dashboard visibility.
- This is a strong fit where staff cannot keep checking phones or where disputes happen at the counter.

## Symptom: wants the simplest possible digital collection setup

### First product to consider
- **UPI QR**

### Why
- It is the lowest-friction way to start digital collection without committing to a full card-terminal rollout.

### Upgrade path
- Move from QR to **Sound Box** if confirmation confidence becomes the pain point.
- Move from QR to **POS** if card acceptance or EMI becomes commercially necessary.

## Symptom: needs a website or app checkout

### First product to consider
- **Online Collections**

### Why
- ICICI's online stack covers payment gateway, forms, links, and bulk request flows.

### Split by merchant maturity
- If the merchant has a website or app:
  - use **Payment Gateway**
- If the merchant has no website or wants lighter setup:
  - use **Payment Links** or **Payment Forms**

## Symptom: wants online collections but has no tech team

### First product to consider
- **Online Collections**

### Start with
- payment links
- payment forms
- bulk upload

### Why
- ICICI explicitly positions these as paths that do not require a website or coding-heavy integration.

## Symptom: reconciliation is messy

### First product to consider
- **eCollection / iValidate**

### Why
- These products fit use cases where payer identification, virtual IDs, MIS, and ERP or API flows matter more than the acceptance device itself.

### Typical use cases
- many payers
- invoice matching
- dealer or B2B collections
- finance-team MIS pain

## Symptom: merchant still handles cash or cheques

### First product to consider
- **Cash and Cheque Pickup**

### Why
- This reduces branch visits and physical cash-handling risk.

### Caveat
- It is city-dependent and chargeable.

## Symptom: merchant asks what account they need first

### First product to consider
- **ICICI Current Account**

### Why
- ICICI's merchant stack is positioned as embedded into the current account relationship.
- For most standard merchant setups, settlement-linked products sit on top of that account.

## Recommendation order summary

### Cashflow problem
1. Merchant OD
2. Instant Settlement if payout speed is the issue and no hold is blocking funds

### Card-heavy or high-ticket store
1. POS

### Multi-counter, QR-led store
1. Sound Box
2. UPI QR

### Online selling
1. Online Collections

### Reconciliation complexity
1. eCollection / iValidate

### Physical cash handling
1. Cash and Cheque Pickup

## Official references verified on 2026-04-18
- Merchant Solutions: https://www.icici.bank.in/business-banking/cms/merchant-solutions
- POS Solution: https://www.icici.bank.in/business-banking/cms/merchant-solutions/point-of-sale-solution
- UPI Collections: https://www.icici.bank.in/business-banking/cms/merchant-solutions/upi-collections
- Online Collections: https://www.icici.bank.in/business-banking/cms/merchant-solutions/online-collections
- Current Account: https://www.icici.bank.in/business-banking/accounts/current-account
- Merchant OD: https://www.icici.bank.in/business-banking/business-loans/merchant-od
- Cash and Cheque Pickup: https://www.icici.bank.in/business-banking/bankmadeeasy/cash-and-cheque-pickup
- eCollection and iValidate: https://www.icici.bank.in/business-banking/cms/collection-solutions/e-collection
