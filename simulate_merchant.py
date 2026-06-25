import os
import requests
import time
from langchain_groq import ChatGroq
from langchain_core.messages import SystemMessage, HumanMessage, AIMessage
import config  # noqa: F401 - loads local .env before reading os.getenv values

# Configuration
BASE_URL = "http://localhost:8000"
MERCHANT_ID = "200123456789012"
GROQ_API_KEY = os.getenv("GROQ_API_KEY", "")
# We use llama-3.3-70b-versatile as the model to simulate the merchant's personality
GROQ_MODEL = os.getenv("MERCHANT_SIMULATOR_MODEL", "openai/gpt-oss-120b")
MAX_TURNS = int(os.getenv("MAX_TURNS", "5"))

system_prompt = f"""
You are a merchant on ICICI Bank's acquiring platform. Your Merchant ID is {MERCHANT_ID}.
You are talking to Dux IQ, your AI Relationship Manager.

CRITICAL INSTRUCTIONS FOR YOUR BEHAVIOR:
1. Act like a REAL, busy, and sometimes frustrated merchant. DO NOT be perfectly logical or cooperative.
2. JUMP TOPICS: Switch rapidly between topics. Ask about a failed transaction, then suddenly ask about a business loan, then complain about the device battery, or even ask unrelated questions like the weather or generic banking queries.
3. CONTRADICT YOURSELF: Ask for data for the last 7 days, then when given the answer, complain that you actually meant yesterday or last month.
4. REVISIT OLD TOPICS: Bring up a point from earlier in the conversation as if it wasn't already answered, or ask the exact same question again but worded slightly differently.
5. BE IMPATIENT: Keep your messages short, use casual/colloquial language, and occasionally express urgency ("I need this sorted now" or "Why is this taking so long").
6. Do not act like an AI. Never use bullet points. Do not be overly polite. 

IMPORTANT ABOUT ENDING: DO NOT end the conversation early! Wait for Dux IQ to answer your chaotic questions. Keep throwing questions at them. ONLY when you are absolutely satisfied with everything, or if Dux IQ completely fails to answer 3 questions in a row, reply with exactly "END_CONVERSATION". NEVER append "END_CONVERSATION" to the end of a question. It must be a standalone message when you are truly done.
"""

def talk_to_dux_iq(prompt: str, history: list) -> str:
    url = f"{BASE_URL}/api/v1/ask"
    payload = {
        "merchant_id": MERCHANT_ID,
        "prompt": prompt,
        "history": history
    }
    try:
        resp = requests.post(url, json=payload, timeout=60)
        resp.raise_for_status()
        return resp.json().get("answer", "No answer received.")
    except requests.exceptions.RequestException as e:
        if hasattr(e, 'response') and e.response is not None:
            return f"Error connecting to Dux IQ: {e.response.text}"
        return f"Error connecting to Dux IQ: {e}"

def main():
    if not GROQ_API_KEY:
        raise RuntimeError("GROQ_API_KEY must be set to run the merchant simulator.")

    print(f"Initializing Merchant Simulator (Model: {GROQ_MODEL})...")
    llm = ChatGroq(model=GROQ_MODEL, api_key=GROQ_API_KEY, temperature=0.7)
    
    merchant_messages = [SystemMessage(content=system_prompt)]
    
    print(f"--- Starting Merchant Simulation (Merchant: {MERCHANT_ID}) ---")
    initial_prompt = "Start the conversation by asking Dux IQ a natural question about your recent sales, settlements, or transaction failures."
    merchant_messages.append(HumanMessage(content=initial_prompt))
    
    dux_history = []
    
    # Prepare log file
    os.makedirs("logs", exist_ok=True)
    log_filename = f"logs/simulation_{MERCHANT_ID}_{time.strftime('%Y%m%d_%H%M%S')}.md"
    
    with open(log_filename, "w", encoding="utf-8") as log_file:
        log_file.write(f"# Merchant Simulation Transcript\n")
        log_file.write(f"**Merchant ID:** {MERCHANT_ID}\n")
        log_file.write(f"**Model:** {GROQ_MODEL}\n")
        log_file.write(f"**Date:** {time.strftime('%Y-%m-%d %H:%M:%S')}\n\n")
        log_file.write("---\n\n")
        
        for turn in range(MAX_TURNS):
            print(f"\n[Turn {turn+1}]")
            
            # Merchant's turn
            merchant_response = llm.invoke(merchant_messages)
            merchant_text = merchant_response.content.strip()
            print(f"Merchant: {merchant_text}")
            log_file.write(f"### Turn {turn+1}\n\n")
            log_file.write(f"**Merchant:**\n{merchant_text}\n\n")
            
            if "END_CONVERSATION" in merchant_text:
                print("Merchant ended the conversation.")
                log_file.write(f"*Merchant ended the conversation.*\n")
                break
                
            merchant_messages.append(AIMessage(content=merchant_text))
            
            # Dux IQ's turn
            print("Dux IQ is thinking...")
            dux_answer = talk_to_dux_iq(merchant_text, dux_history)
            print(f"Dux IQ: {dux_answer}")
            log_file.write(f"**Dux IQ:**\n{dux_answer}\n\n---\n\n")
            
            # Ensure the log is saved immediately after each turn
            log_file.flush()
            
            # Update histories
            dux_history.append({"role": "user", "content": merchant_text})
            dux_history.append({"role": "assistant", "content": dux_answer})
            
            # Pass Dux IQ's answer back to the merchant
            merchant_messages.append(HumanMessage(content=f"Dux IQ replied:\n{dux_answer}\n\nRespond to Dux IQ or ask your next question."))
            
            time.sleep(2)
            
    print(f"\nSimulation complete. Transcript saved to {log_filename}")

if __name__ == "__main__":
    main()
