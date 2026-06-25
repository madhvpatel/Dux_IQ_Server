# Merchant Simulation Script (`simulate_merchant.py`)

## What it is
`simulate_merchant.py` is a test script designed to simulate a realistic, multi-turn conversation between a merchant and Dux IQ. It gives a separate AI agent (the "Merchant Simulator") a system prompt to act like a busy merchant on the ICICI Bank platform. This merchant then sends queries to the local `api_server.py` endpoint (`/api/v1/ask`) and responds dynamically to Dux IQ's answers.

## Why it's useful
Testing multi-turn agent logic manually can be time-consuming. This script automates realistic back-and-forth interactions—such as a merchant asking about their sales, Dux IQ diagnosing an issue (like an offline terminal), and the merchant asking for follow-up troubleshooting steps. It validates that:
- Context is properly maintained across conversational turns.
- The Dux IQ agent provides actionable, RM-style insights.
- The backend API (`/api/v1/ask`) reliably handles sequential history.

## How to use it
1. Ensure your local API server is running on port `8000`:
   ```bash
   uvicorn api_server:app --reload
   ```
2. Run the simulation script:
   ```bash
   python simulate_merchant.py
   ```
3. Watch the logs as the Merchant Simulator and Dux IQ interact for up to 5 turns.

## Model Configuration
The script defaults to using `llama-3.3-70b-versatile` via Groq for the merchant personality (since older Llama 3 models like `llama3-70b-8192` have been decommissioned). You can change this by setting the `MERCHANT_SIMULATOR_MODEL` environment variable.
