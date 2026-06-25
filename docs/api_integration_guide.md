# DUX IQ API Integration Guide

This document explains the integration layer connecting the React Native Expo Mobile App (`/IQ/frontend`) with the Python LLM/Data Backend (`/Dux_IQ_Layered`).

## The Problem
Originally, the project utilized Streamlit (`agent_app.py`) for the frontend UI. A new React Native app was designed to replace this, however, the Expo app expected a standard REST JSON API on `localhost:8000/api/v1` that did not exist yet in the Python environment.

## The Solution
We introduced `api_server.py`, a minimal **FastAPI** web server. This server wraps the existing data functions (found in `tool_layer.py`) and the ChatGroq LangChain agent (`run_agent` in `agent_app.py`).

### Key Mappings:
1. **`/api/v1/merchant/snapshot`**:
   - Instead of fetching directly from one source, the API invokes standard `tool_layer.py` functions like `get_merchant_profile()` and `get_settlement_summary()` to compose the `{ merchant_profile, summary, cashflow, settlements }` payload exactly as the frontend expects it.
2. **`/api/v1/ask` and `/api/v1/ask/settlement`**:
   - The frontend's DUX IQ Chat calls these POST endpoints dynamically.
   - The API server catches these, adapts the chat history into LangChain `HumanMessage`/`AIMessage` formats, and delegates to the core `run_agent()` function.

## How to Verify
1. **Start the API Server**:
   Ensure you are in your Python virtual environment and run:
   ```bash
   python -m uvicorn api_server:app --port 8000 --reload
   ```
2. **Start the Frontend**:
   Navigate to `/IQ/frontend` and run:
   ```bash
   npm start
   ```
3. **Verify App Flow**:
   Upon loading, the web or mobile simulation should actively pull transaction and settlement data. You can trace API errors to the Uvicorn log, and most schema/data inconsistencies usually appear as "Uncaught (in promise) TypeError" in the browser console.
