# DUX IQ Product Features

This document captures the current product feature set implemented in the repository as of April 22, 2026.

Scope notes:
- This inventory is based on the active backend in `app/api/server.py`, the merchant mobile app in `IQ/frontend`, and the intelligence/workflow modules under `app/`.
- It excludes stale or legacy surfaces such as `main.py` and the older scaffold under `IQ/backend/`.
- Features are grouped by what is merchant-facing today versus platform capabilities that exist in the backend and can be surfaced in clients or operator workflows.

## 1. Product Summary

DUX IQ is a merchant intelligence and operations copilot for payment businesses. It combines:
- a merchant mobile app
- domain-specific AI agents for payments operations
- a proactive insights and actioning layer
- diagnostics for terminals and dispute evidence
- a payment and banking knowledge base for ICICI-aligned recommendations and support flows

## 2. Merchant Mobile App Features

### 2.1 Access and merchant context
- Merchant selection screen with live merchant list from the backend
- Merchant switching from the profile screen
- Merchant-scoped app state via `MerchantContext`
- Automatic redirect from app entry to merchant login/selection

### 2.2 Bottom-tab navigation
- Dashboard
- Transactions
- Settlements
- Terminals
- Disputes
- Insights
- Profile

### 2.3 Dashboard
- Merchant identity header with merchant name, MID, and city
- Four KPI cards:
  - Total sales / GMV
  - Successful transactions
  - Pending settlement
  - Last payout
- Last payout details card with amount and payout date
- Quick stats strip for:
  - Success rate
  - Terminal count
  - Open disputes
  - Failed transactions
- Shortcut into the transactions workspace
- Pull-to-refresh snapshot loading
- One-tap access to DUX IQ chat from the payout card

### 2.4 Transactions workspace
- 30-day transaction list
- Status filters for all, success, and failed transactions
- Summary pills for successful count, failed count, and total count
- Per-transaction cards showing:
  - transaction ID
  - date and time
  - payment mode
  - amount
  - status
- Tap any transaction to open DUX IQ with a transaction-specific prompt
- Pull-to-refresh support

### 2.5 Settlements workspace
- 60-day settlements list
- Status-aware settlement cards for processed, settled, held, pending, and failed states
- Settlement summary card showing total settled amount and held/pending count
- Per-settlement detail rows with:
  - settlement ID
  - date
  - amount
  - settlement status
- Tap any settlement to open DUX IQ with settlement context
- Pull-to-refresh support

### 2.6 Terminals workspace
- Terminal fleet overview
- Summary card with:
  - total terminals
  - healthy terminals
  - critical terminals
  - average success rate
- Per-terminal performance cards showing:
  - terminal ID
  - health status
  - success rate
  - attempts
  - success GMV
- Visual health bars for terminal performance
- Tap any terminal to ask DUX IQ for terminal analysis
- Pull-to-refresh support

### 2.7 Disputes workspace
- Chargeback summary strip showing:
  - open chargebacks
  - overdue chargebacks
  - total dispute exposure
  - recent refunds count
- Chargeback filters for open, overdue, resolved, and all
- Overdue alert badge in the header
- Top dispute reason banner
- Chargeback cards with:
  - chargeback ID
  - opened date
  - amount
  - urgency / due status
  - reason code
- Merchant actions from each open chargeback:
  - Ask DUX IQ
  - Submit evidence
- Refund list section under the all view
- Pull-to-refresh support

### 2.8 Dispute evidence submission
- Camera capture for receipts and dispute evidence
- Gallery upload for existing evidence
- Chargeback-aware evidence submission flow
- Receipt/evidence extraction preview after upload
- Extracted field display for items such as:
  - amount
  - date
  - time
  - transaction ID
  - approval code
  - card last four digits
  - card scheme
  - terminal ID
  - merchant name
  - status
- Upload guidance for the merchant on what documents to submit

### 2.9 Insights inbox
- Proactive insights feed backed by the intelligence layer
- Refresh button to regenerate cards
- Pull-to-refresh support
- Insight cards with:
  - lane label
  - icon
  - title
  - descriptive body
  - optional rupee impact badge
- Tap-to-open DUX IQ from an insight
- Card dismissal
- Card acknowledgement and conversion tracking via API
- Empty state when no fresh insights are available

### 2.10 Profile
- Merchant avatar and identity card
- Merchant profile details:
  - business name
  - merchant ID
  - business type
  - city
- Performance summary:
  - successful transactions
  - failed transactions
  - success rate
  - active terminals
  - open chargebacks
- Merchant switch action

### 2.11 DUX IQ chat experience in the app
- Chat modal available from dashboard, transactions, settlements, terminals, disputes, and insights
- General chat entry point plus context-aware chat entry from specific objects
- Context object support for at least settlements today, with backend support for other entity types
- Suggested follow-up chips in chat
- Conversation history carried into subsequent turns
- Specialized settlement chat path when opened from the settlements surface
- Support flow UX in chat for:
  - issue resolution check
  - support ticket offer
  - auto-generated ticket ID
  - post-chat star rating
- Loading / thinking state
- Error fallback message for failed API calls

## 3. Copilot and AI Features

### 3.1 Multi-agent merchant copilot
- Router endpoint that classifies the user’s intent and selects the right specialist agent
- Dedicated domain agents for:
  - settlements
  - transactions
  - disputes
  - terminals
  - growth
- General fallback agent for ambiguous or casual prompts
- Cross-domain fan-out when a question spans two domains
- Merge/composer step to unify multiple specialist responses into one answer

### 3.2 Agent reasoning and grounding
- SQL-first reasoning against live PostgreSQL data
- Live schema registry injected into agent prompts
- Context-aware prompts based on the screen object the merchant is viewing
- Tool-calling loop for SQL and computation tools
- Validation layer that checks claims against retrieved evidence
- Response normalization with:
  - answer
  - follow-up questions
  - sources
  - selected agent name
  - handoff chain
  - validation status
  - trace metadata

### 3.3 Session memory and conversational continuity
- Session key generation by merchant, surface, terminal, and thread scope
- Stored turn history with capped memory windows
- Entity carry-forward for referenced settlements, transactions, terminals, chargebacks, and refunds
- Referencing support for prompts like “that one”, “same window”, or “tell me more”
- Topic-aware memory and follow-up continuity

### 3.4 Knowledge and product-intelligence capabilities
- Bank and payments knowledge-base search over `bank_kb/`
- Response-code and compliance explanation support
- Product intelligence agent that generates 2-3 contextual proactive cards using merchant signals and bank knowledge
- ICICI-specific recommendation support for:
  - lending / working capital
  - EMI
  - DCC
  - online collections / gateway
  - instant settlement
  - smart routing / retries
  - in-store acceptance products
  - merchant programmes and current account / banking products

## 4. Proactive Intelligence Features

### 4.1 Proactive inbox and card lifecycle
- Background proactive card generation
- Card listing by lane:
  - operations
  - growth
  - all
- Card state management:
  - NEW
  - ACKNOWLEDGED
  - DISMISSED
  - CONVERTED
- Manual refresh of proactive cards
- Card action preview and confirmation APIs

### 4.2 Implemented proactive card categories
- Chargeback deadline approaching
- KYC renewal / expiry risk
- Terminal anomaly / failure anomaly
- Refund rate spike
- Payout shortfall monitoring when enabled by configuration
- Product-intelligence cards generated from merchant profile and payment mix

### 4.3 Feature-gated or currently disabled templates present in the repo
- Success rate drop detected
- Settlement delay / hold
- High-value failed transactions
- UPI callback delay spike
- EMI opportunity
- DCC opportunity
- RuPay-heavy customer base / UPI QR recommendation

## 5. Merchant Operations and Actioning Features

### 5.1 Merchant action center APIs
- Preview merchant action
- Confirm merchant action
- Update action status
- Update action owner / notes / blocked reason / follow-up date
- Cleanup legacy or low-signal actions

### 5.2 Action types supported in workflow generation
- Settlement investigation
- Chargeback review
- Settlement detail review
- Terminal review
- KYC renewal
- Growth playbook
- Acceptance review
- Follow-up tasks

### 5.3 Auto-generated tasks in merchant snapshot
- Operational task candidates
- Growth task candidates
- Existing action retrieval for the merchant
- Deduplication of similar active actions

## 6. Merchant Workspace and Data APIs

### 6.1 Merchant workspace APIs
- Merchant options list
- Merchant snapshot
- Merchant reports
- Terminal options for scoping

### 6.2 Merchant data APIs
- Transaction list
- Terminal performance list
- Chargeback list
- Chargeback summary
- Refund list

### 6.3 Scope-aware data experience
- Merchant-wide snapshot generation
- Terminal-scoped filtering for selected terminal context
- Terminal-scoped KPI recalculation
- Terminal-scoped failure-driver analysis
- Scope metadata returned with responses

## 7. Reporting Features

### 7.1 Report generation
- Merchant reports endpoint at `/api/v1/merchant/reports`
- Report payload built from the merchant snapshot
- Summary-oriented report briefs
- Dataset-oriented report packs

### 7.2 Report pack types
- Finance Pack
- Operations Pack
- Growth Pack

### 7.3 Report outputs
- Summary lines per report pack
- Dataset inventory per pack
- Email-ready text brief
- Print-ready HTML brief
- CSV conversion utility for row sets
- Terminal-aware report scoping notes

## 8. Diagnostics and Document Processing

### 8.1 Terminal diagnostics
- POS terminal error image upload and analysis
- OCR / extraction over terminal error screens
- Structured diagnosis output
- Matched PAX error entry lookup
- Troubleshooting steps returned to the caller
- Error category listing
- Keyword search over terminal error catalog

### 8.2 Dispute document intelligence
- Receipt upload API for dispute evidence
- OCR / field extraction from uploaded receipts
- Chargeback context passed into extraction
- Confidence indication and extracted evidence payload

## 9. Data, Knowledge, and Content Assets

### 9.1 Knowledge-base coverage
- Payments:
  - cards
  - UPI
  - wallets / prepaid
  - NEFT / RTGS / IMPS
  - online collections and gateway
- Settlements:
  - lifecycle
  - reconciliation
  - payout holds
- Disputes:
  - chargeback lifecycle
  - representment
  - UPI disputes
- Terminals:
  - terminal types
  - in-store acceptance / POS / QR / soundbox
- Compliance:
  - tokenization
  - RBI PA/PG guidelines
  - MDR rules
- Response codes:
  - ISO 8583
  - UPI response codes
- Merchant and banking products:
  - merchant solutions overview
  - smart routing / retries
  - instant settlement
  - merchant credit / working capital
  - lending and cash management
  - merchant programmes
  - current account and digital banking

### 9.2 Playbooks and guidance content
- Agent playbooks for:
  - transactions
  - settlements
  - chargebacks
- Actionable card templates under `agent/CARDS`
- ICICI product playbooks and recommendation ontology



