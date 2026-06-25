# Merchant Category Profiles — Product Fit Guide

## What this covers
This file maps merchant business categories to the ICICI products, signals, and needs that are most commonly relevant. Use it when you have the merchant's nature_of_business or business context to produce more contextual recommendations.

---

## Travel, Transport, and Hospitality

### Includes
Hotels, resorts, airlines, travel agencies, airport services (parking, lounges, retail), cab aggregators, bus terminals, cruise operators.

### Key characteristics
- Higher average ticket size (₹1,000–₹20,000+)
- International cardholders are a material share of customers
- Pre-authorization for room holds or cab bookings is common
- Cards (VISA, Mastercard) dominate over UPI for international guests
- Chargebacks are more common due to cancellations and disputes

### Product fit
- **POS** is the primary recommendation — supports card acceptance, EMI, DCC, pre-authorization
- **DCC (Dynamic Currency Conversion)** is especially relevant — international guests pay in home currency, merchant earns FX margin (~1.5–2.5%)
- **Instant Settlement** helps manage seasonal cashflow swings (peak periods create large pending balances)
- **Merchant OD** is relevant for capital-intensive renovation or fleet expansion

### Key signals that confirm fit
- VISA + Mastercard share > 35% of card transactions
- Avg ticket > ₹2,000
- Nature of business contains: hotel, resort, travel, airline, airport, parking, hospitality, lodge, inn

---

## Healthcare

### Includes
Hospitals, nursing homes, clinics, diagnostic labs, pharmacies, medical equipment suppliers, optical stores.

### Key characteristics
- Mix of high-ticket (procedures, equipment) and routine (pharmacy) transactions
- Insurance-linked payments are common at hospitals
- Credit cards are common for large planned procedures
- EMI demand is high for elective procedures (₹20,000–₹5,00,000 range)
- Reconciliation complexity is high (TPA, insurance, OPD, IPD buckets)

### Product fit
- **POS** for card and EMI-led acceptance at hospitals and large clinics
- **UPI QR** for pharmacies and small clinics — low-friction, domestic-focused
- **eCollection / iValidate** for hospitals with TPA or bulk insurance reconciliation
- **Merchant OD** for equipment financing or working-capital shortfalls between insurance reimbursements

### Key signals that confirm fit
- High credit card share (> 30%) + high avg ticket → EMI/POS
- High transaction volume with many payers → eCollection
- Nature of business contains: hospital, clinic, pharmacy, diagnostic, healthcare, medical, nursing

---

## Electronics and Appliances

### Includes
Consumer electronics retailers, mobile phone stores, laptop and computer dealers, appliance showrooms.

### Key characteristics
- High average ticket (₹5,000–₹1,00,000+)
- EMI is a primary conversion lever — customers actively ask for it
- Card acceptance is non-negotiable
- Chargeback rate can be elevated (product returns, defective goods)
- Brand-linked EMI offers (no-cost EMI from manufacturers) drive footfall

### Product fit
- **POS** is the primary recommendation — EMI on POS is the single biggest revenue enabler
- **eCollection** for large B2B or institutional buyers
- **Chargeback Assist** if chargeback rate is elevated

### Key signals that confirm fit
- Avg ticket > ₹5,000
- Credit card share > 30%
- Nature of business contains: electronics, mobile, laptop, appliance, computer

---

## Food and Beverage (F&B)

### Includes
Restaurants, cafes, QSRs, food courts, cloud kitchens, catering, bars.

### Key characteristics
- Low avg ticket (₹100–₹800 for most)
- UPI dominates (60–80% in urban F&B)
- High transaction volume, thin margins
- Multi-counter operations common (table service + takeaway + delivery)
- Sound Box is operationally very useful (noisy counters, kitchen distraction)

### Product fit
- **UPI QR** or **Sound Box** is the primary recommendation — low friction, real-time confirmation
- **POS** only if avg ticket is high or card acceptance is commercially important
- **Online Collections** for delivery orders or advance booking flows
- **Merchant OD** for franchise working capital or seasonal inventory

### Key signals that confirm fit
- UPI share > 60%, low avg ticket
- Terminal count > 2 (multi-counter setup)
- Nature of business contains: restaurant, cafe, food, catering, qsr, kitchen, bar, bakery

---

## Fuel and Petrol Stations

### Includes
Petrol pumps, CNG stations, EV charging stations.

### Key characteristics
- Very high transaction volume, small average ticket per transaction
- RuPay debit dominates (fleet cards, customer debit cards)
- UPI is growing rapidly (TPAP UPI)
- Fleet cards and corporate payment programs are common
- Reconciliation complexity for fuel allocation reports

### Product fit
- **UPI QR** is primary — high UPI adoption, low setup cost
- **POS** if fleet card or corporate card acceptance is needed
- **eCollection** for corporate fleet billing and reconciliation
- Settlement cycle matters: high daily volume × pending days = large float

### Key signals that confirm fit
- High RuPay debit share + high transaction count + low avg ticket
- Nature of business contains: fuel, petrol, cng, petroleum, pump, ev charging

---

## Education

### Includes
Schools, colleges, coaching institutes, skill centers, ed-tech providers.

### Key characteristics
- Lumpy cashflows — large inflows at admission time (June–July, Jan–Feb)
- High EMI demand for large fee installments
- Many payers (parents) paying to a single merchant
- Online collections are essential for fee portals and admission flows

### Product fit
- **Online Collections** (Payment Gateway or Payment Links) for fee portals
- **eCollection / iValidate** for bulk admission payments with student-wise reconciliation
- **POS** at physical counters for walk-in fee collection
- **Merchant OD** to bridge seasonal cashflow gaps between intake cycles

### Key signals that confirm fit
- Lumpy transaction pattern (spikes in specific months)
- Nature of business contains: school, college, coaching, education, institute, university

---

## Kirana, Grocery, and General Retail

### Includes
Neighborhood grocery stores, general merchandise retailers, stationery shops, small-format retail.

### Key characteristics
- Very high RuPay and UPI share (domestic, low-income segments)
- Low avg ticket (₹50–₹300)
- Cash still common; digital adoption is growing
- No card-acceptance need for most

### Product fit
- **UPI QR** is the right starting point — lowest friction, no terminal cost
- **Sound Box** if the merchant has counter noise or staff-heavy operations
- **Instant Settlement** for fast inventory replenishment cashflow

### Key signals that confirm fit
- RuPay share > 65% or UPI share > 70%
- Low avg ticket, high transaction count
- Nature of business contains: grocery, kirana, retail, shop, general store, stationery

---

## B2B, Manufacturing, and Distribution

### Includes
Wholesalers, manufacturers, distributors, raw material suppliers, dealer networks.

### Key characteristics
- Large transaction sizes (₹10,000–₹10,00,000+)
- NEFT/RTGS/IMPS dominate for most payments
- Reconciliation is a major operational pain — many payers, many invoices
- eRupi and corporate payment programs are relevant

### Product fit
- **eCollection / iValidate** is the primary recommendation — virtual IDs for payer tracking, API MIS
- **Online Collections (Payment Links or Bulk Upload)** for invoice-linked payment requests
- **Merchant OD** or current-account linked working capital for inventory financing
- **Corporate Net Banking / BizPay360** for the merchant's own outbound bulk payments

### Key signals that confirm fit
- High NEFT/RTGS share
- Nature of business contains: wholesale, distributor, manufacturer, b2b, dealer, supplier

---

## D2C and E-commerce

### Includes
Online-first brands, marketplaces, subscription commerce, delivery-first businesses.

### Key characteristics
- Online checkout is primary
- Card, UPI, and wallet are all important
- Chargeback rate can be elevated (returns, non-delivery claims)
- Reconciliation across SKUs and marketplaces is complex

### Product fit
- **Online Collections (Payment Gateway)** is the primary recommendation
- **Chargeback Assist** if chargeback rate is elevated
- **eCollection** for marketplace payout reconciliation or subscription billing
- **Instant Settlement** for cashflow against high daily online volumes

### Key signals that confirm fit
- Nature of business contains: ecommerce, online, d2c, digital, marketplace, subscription
