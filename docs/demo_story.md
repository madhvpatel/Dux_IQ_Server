# DUX IQ Demo Story

## Demo Goal

Show DUX IQ as an AI relationship manager for ICICI merchants: it does not just answer dashboard questions, it turns payment data, settlement data, terminal health, disputes, and bank product knowledge into concrete next steps.

The demo is built around merchant `200123456789012`, the Sharma merchant seed. This merchant has realistic 90-day payment activity, recent settlements, failed transactions, terminal/device health data, and enough signal for proactive insights.

## Audience Framing

For bank stakeholders, position the story as:

> A merchant opens the ICICI merchant app after a busy sales week. They want to know why money is still pending, whether failures are customer-side or bank-side, and what actions they should take before the problem becomes a support ticket. DUX IQ reads the merchant's operational data, explains the issue in plain language, and recommends the next best action.

For product/engineering stakeholders, emphasize:

- The mobile app calls FastAPI endpoints under `/api/v1`.
- The backend uses the semantic metrics/tool layer rather than exposing SQL to the agent.
- The agent uses merchant-scoped tools, chat history, and bank knowledge base retrieval.
- Proactive cards come from the insights engine and can be acknowledged, dismissed, or converted.

## Setup

Start the backend:

```bash
python -m uvicorn api_server:app --port 8000 --reload
```

Start the Expo frontend:

```bash
cd IQ/frontend
npm start
```

Use merchant:

```text
200123456789012
```

Useful verification endpoints:

```bash
curl -sS 'http://127.0.0.1:8000/api/v1/merchant/snapshot?merchant_id=200123456789012&days=60'
curl -sS 'http://127.0.0.1:8000/api/v1/merchant/transactions?merchant_id=200123456789012&days=30&status=ALL&limit=5'
curl -sS 'http://127.0.0.1:8000/api/v1/merchant/terminal-performance?merchant_id=200123456789012&days=30&limit=20'
curl -sS 'http://127.0.0.1:8000/api/v1/copilot/proactive?merchant_id=200123456789012&lane=all'
```

If proactive cards are empty, refresh them from the app or call:

```bash
curl -sS -X POST 'http://127.0.0.1:8000/api/v1/copilot/proactive/refresh' \
  -H 'Content-Type: application/json' \
  -d '{"merchant_id":"200123456789012","days":30,"force":true}'
```

## Story Arc

### 1. The Merchant Starts With Cashflow Anxiety

Open the app and select merchant `200123456789012`.

What to show:

- Dashboard merchant context.
- Sales, transaction attempts, success rate, terminal count, and pending settlement.
- Recent settlements and cashflow status.

Presenter line:

> The merchant is not asking for a generic report. They are asking, "Where is my money, and what should I do next?"

Open DUX IQ and ask:

```text
Why is my settlement for the last 7 days lower than expected?
```

Expected beat:

- DUX IQ should summarize settled vs pending money.
- It should explain likely payout timing or deductions.
- It should offer a next step such as checking settlement details, transaction voids, or charges.

Follow-up:

```text
Break down the deductions and fees.
```

Expected beat:

- DUX IQ should move from a high-level cashflow answer into MDR/GST/charges.
- This demonstrates multi-turn context and metric drill-down.

### 2. The Merchant Finds a Failed Payment

Go to Transactions or keep using chat.

Ask:

```text
Show me the last 5 failed transactions.
```

Expected beat:

- DUX IQ returns failed rows with date, amount, status, terminal, response code, and meaning where available.
- Markdown tables render as mobile-friendly cards in the chat UI.

Follow-up:

```text
What does response code 91 mean, and was this my fault?
```

Expected beat:

- DUX IQ explains the failure in merchant language.
- It distinguishes customer-side, merchant-side, terminal-side, and issuer/bank-side causes.
- It recommends an action that is appropriate for the code.

Presenter line:

> This is the difference between a dashboard and an AI RM. The merchant does not need to know ISO response codes; they need to know whether to retry, call support, replace a terminal, or reassure the customer.

### 3. The Copilot Checks Terminal Health

Navigate to the Terminals tab.

What to show:

- Terminal performance list.
- Attempts, success rate, and success GMV.

Ask:

```text
Is terminal 91024001 healthy, or is it causing payment failures?
```

Expected beat:

- DUX IQ should use terminal/device context where available.
- It should mention terminal health, last heartbeat, battery/network/memory status, or disconnect patterns if found.
- It should recommend practical actions such as charging, checking network, or escalating replacement.

Follow-up:

```text
What should I tell my store manager to do right now?
```

Expected beat:

- DUX IQ should produce a short operational checklist.
- This shows that the assistant can translate diagnosis into frontline action.

### 4. Proactive Insights Turn Data Into Action

Open the dashboard proactive insights area or refresh insights.

What to show:

- Alert cards for operational risk.
- Cashflow notices.
- Product opportunities such as UPI/Soundbox/settlement/lending guidance, depending on generated signals.
- Card actions: acknowledge, dismiss, convert, or ask DUX IQ.

Presenter line:

> The system does not wait for the merchant to know the right question. It watches for patterns and starts the conversation.

Click a card action or ask:

```text
Which one of these insights should I act on first, and why?
```

Expected beat:

- DUX IQ should prioritize by urgency and impact.
- It should connect the recommendation to merchant data and ICICI knowledge base content.

### 5. The Merchant Asks For Growth Help

Ask:

```text
Based on my recent sales, am I eligible for working capital or merchant OD?
```

Expected beat:

- DUX IQ should give a cautious, non-binding eligibility-style answer.
- It should explain what data matters: settlement volume, stability, business tenure, KYC, disputes, and bank policy.
- It should not invent a guaranteed sanctioned limit or exact interest rate.

Follow-up:

```text
What documents or next steps would ICICI need from me?
```

Expected beat:

- DUX IQ should use the bank knowledge base to list practical next steps.
- This demonstrates RAG beyond raw metrics.

### 6. Optional Disputes Flow

Navigate to Disputes if the demo environment has chargeback rows.

What to show:

- Open, overdue, and total dispute summary.
- Chargeback cards.
- Ask IQ and upload evidence actions.

Ask:

```text
Tell me about this chargeback and what evidence I should upload.
```

Expected beat:

- DUX IQ explains the chargeback reason and deadline.
- It gives evidence guidance such as receipt, invoice, delivery proof, customer communication, or authorization details.
- Upload receipt returns a simulated extraction result with confidence.

If no chargebacks are present, skip this section and say:

> This build has the evidence upload and extraction path wired, but the current seeded merchant may not have active chargebacks. The flow is available from the Disputes tab when dispute rows are present.

## Recommended Live Script

Use this exact sequence for a 7-10 minute demo:

1. Select merchant `200123456789012`.
2. Show dashboard KPIs and pending settlement.
3. Ask: `Why is my settlement for the last 7 days lower than expected?`
4. Ask: `Break down the deductions and fees.`
5. Ask: `Show me the last 5 failed transactions.`
6. Ask: `What does response code 91 mean, and was this my fault?`
7. Open Terminals.
8. Ask: `Is terminal 91024001 healthy, or is it causing payment failures?`
9. Refresh/show proactive insights.
10. Ask: `Which insight should I act on first, and why?`
11. Ask: `Based on my recent sales, am I eligible for working capital or merchant OD?`
12. Close with the value proposition: DUX IQ reduces support load, improves merchant trust, and creates contextual cross-sell moments from existing bank data.

## Fallback Prompts

If a response is too short:

```text
Explain that in merchant-friendly language and give me the next action.
```

If the model asks for an ID:

```text
Use my current merchant context and the most recent matching record.
```

If the settlement answer is generic:

```text
Use my last 7 days of settlement data and show settled, pending, MDR, GST, and other charges.
```

If terminal health is generic:

```text
Check terminal 91024001 and include last heartbeat, battery, network, and disconnect events.
```

If proactive cards are empty:

```text
Refresh proactive insights for this merchant and summarize any alerts, cashflow notices, or product opportunities.
```

## What Good Looks Like

A successful demo should show:

- Merchant-specific answers, not generic banking copy.
- Tables rendered clearly in the chat.
- Follow-up questions preserving context.
- Clear distinction between settled and pending funds.
- Failure-code explanations that become practical advice.
- Terminal/device diagnosis connected to payments impact.
- Proactive cards that feel like an RM calling out a real issue.
- Bank product guidance that is useful but does not overpromise guaranteed credit terms.

## Known Demo Risks

- Proactive insights are cached in memory. After a backend restart, refresh them before the demo.
- Live LLM responses may vary. Keep the fallback prompts handy.
- Exact metrics depend on the active database behind `DATABASE_URL`.
- Set `DATABASE_URL` explicitly for each demo environment. Do not rely on a checked-in remote database default.
- Weather, external URLs, and real-time market data are out of scope for the app and should be handled as unsupported external requests.

## Close

End with:

> DUX IQ combines the bank's merchant data, semantic metrics, agent tools, and ICICI product knowledge into one merchant-facing relationship layer. The merchant gets immediate answers, the bank gets fewer repetitive support tickets, and the RM gets a clearer view of where to intervene.
