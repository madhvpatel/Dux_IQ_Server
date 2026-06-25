"""
kb_build.py — Build (or rebuild) the ChromaDB knowledge base index.

Run this once after copying documents into bank_kb/, and again whenever
documents are added or updated.

Usage:
    cd /Users/madhavpatel/Dux_IQ_Layered
    /Users/madhavpatel/DuxIQ/.venv/bin/python kb_build.py

Options:
    --force     Drop and rebuild the existing index from scratch.
    --verify    After building, run 5 sample queries and print results.
"""
from __future__ import annotations

import argparse
import logging
import sys
import time

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)-7s  %(message)s",
    datefmt="%H:%M:%S",
)

def main() -> None:
    parser = argparse.ArgumentParser(description="Build DUX IQ bank KB index")
    parser.add_argument("--force",  action="store_true", help="Rebuild even if index exists")
    parser.add_argument("--verify", action="store_true", help="Run sample queries after build")
    args = parser.parse_args()

    from kb_rag import build_index, KnowledgeBase, KB_DIR, INDEX_DIR

    print(f"\n{'═'*60}")
    print(f"  DUX IQ — Bank KB Index Builder")
    print(f"  Source   : {KB_DIR}")
    print(f"  Index    : {INDEX_DIR}")
    print(f"{'═'*60}\n")

    t0 = time.monotonic()
    n  = build_index(force=args.force)
    elapsed = time.monotonic() - t0

    print(f"\n✓ Indexed {n} chunks in {elapsed:.1f}s\n")

    if args.verify:
        print("Running 5 sample queries …\n")
        kb = KnowledgeBase()

        test_queries = [
            "What does response code 51 mean?",
            "How does settlement work for UPI transactions?",
            "What is MDR for credit cards?",
            "How do I dispute a chargeback?",
            "What terminals does ICICI support?",
        ]

        for q in test_queries:
            chunks = kb.search(q, n=3)
            top    = chunks[0] if chunks else None
            if top:
                print(f"  Q: {q}")
                print(f"     → [{top['source']}]  score={top['score']:.3f}")
                print(f"       {top['text'][:120].replace(chr(10),' ')}…\n")
            else:
                print(f"  Q: {q}  → NO RESULTS\n")

    print("Done. You can now restart agent_app.py.\n")


if __name__ == "__main__":
    main()
