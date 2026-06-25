"""
kb_rag.py — Domain Knowledge RAG for DUX IQ Agent

Architecture:
  - Embedding model : all-MiniLM-L6-v2 (local, 22MB, 384-dim, fast)
  - Vector store    : ChromaDB (local persistent, no server needed)
  - Chunking        : Markdown-aware, section-level chunks (~400 tokens)
  - Index location  : ./kb_index/   (built once, reloaded on startup)

Usage:
    from kb_rag import KnowledgeBase
    kb = KnowledgeBase()           # loads existing index (or raises if not built)
    chunks = kb.search("what is MDR for UPI?", n=4)
    context = kb.format_context(chunks)  # → ready to inject into system prompt

Build (run once, or after docs change):
    python kb_build.py
"""
from __future__ import annotations

import json
import logging
import os
import re
from pathlib import Path
from typing import Any

logger = logging.getLogger("duxiq.kb_rag")

# ── Paths ─────────────────────────────────────────────────────────────────────
KB_DIR    = Path(__file__).parent / "bank_kb"
INDEX_DIR = Path(__file__).parent / "kb_index"

# ── Embedding model name ──────────────────────────────────────────────────────
# all-MiniLM-L6-v2: 22MB, 384-dim, excellent retrieval quality for short passages
EMBED_MODEL = "all-MiniLM-L6-v2"
COLLECTION  = "bank_kb"

# ── Chunk settings ────────────────────────────────────────────────────────────
CHUNK_SIZE    = 400   # target tokens per chunk (approx; split on chars ≈ 1600)
CHUNK_OVERLAP = 80    # token overlap between consecutive chunks
CHARS_PER_TOK = 4     # rough chars-per-token estimate


def _char_limit() -> int:
    return CHUNK_SIZE * CHARS_PER_TOK


def _overlap_chars() -> int:
    return CHUNK_OVERLAP * CHARS_PER_TOK


# ─────────────────────────────────────────────────────────────────────────────
# Markdown-aware chunker
# ─────────────────────────────────────────────────────────────────────────────

def _split_markdown(text: str, source: str) -> list[dict]:
    """
    Split a markdown document into chunks.

    Strategy:
    1. Split on H2/H3 headers so each chunk stays within a topic section.
    2. If a section exceeds CHUNK_SIZE, slide a window with overlap.

    Each chunk dict: { text, source, section, chunk_idx }
    """
    import re

    lines = text.splitlines(keepends=True)
    sections: list[tuple[str, str]] = []   # (header, body)
    current_header = ""
    current_lines: list[str] = []

    for line in lines:
        if re.match(r"^#{1,3} ", line):
            if current_lines:
                sections.append((current_header, "".join(current_lines).strip()))
            current_header = line.strip().lstrip("#").strip()
            current_lines = []
        else:
            current_lines.append(line)

    if current_lines:
        sections.append((current_header, "".join(current_lines).strip()))

    chunks: list[dict] = []
    char_limit = _char_limit()
    overlap    = _overlap_chars()

    for section_header, body in sections:
        if not body.strip():
            continue

        if len(body) <= char_limit:
            chunks.append({
                "text":      f"[{section_header}]\n{body}" if section_header else body,
                "source":    source,
                "section":   section_header,
                "chunk_idx": len(chunks),
            })
        else:
            # Sliding window over long sections
            start = 0
            while start < len(body):
                end  = start + char_limit
                part = body[start:end]
                chunks.append({
                    "text":      f"[{section_header}]\n{part}" if section_header else part,
                    "source":    source,
                    "section":   section_header,
                    "chunk_idx": len(chunks),
                })
                if end >= len(body):
                    break
                start = end - overlap

    return chunks


# ─────────────────────────────────────────────────────────────────────────────
# Index builder  (called from kb_build.py)
# ─────────────────────────────────────────────────────────────────────────────

def build_index(force: bool = False) -> int:
    """
    Load all markdown files from KB_DIR, chunk them, embed, and store in ChromaDB.

    Returns: number of chunks indexed.
    Raises: FileNotFoundError if KB_DIR does not exist.
    """
    import chromadb
    from sentence_transformers import SentenceTransformer

    if not KB_DIR.exists():
        raise FileNotFoundError(f"bank_kb directory not found: {KB_DIR}")

    INDEX_DIR.mkdir(exist_ok=True)

    client     = chromadb.PersistentClient(path=str(INDEX_DIR))
    model      = SentenceTransformer(EMBED_MODEL)

    # Drop existing collection if rebuilding
    if force:
        try:
            client.delete_collection(COLLECTION)
            logger.info("Dropped existing collection %r", COLLECTION)
        except Exception:
            pass

    try:
        collection = client.get_collection(COLLECTION)
        existing   = collection.count()
        if existing > 0 and not force:
            logger.info("Index already has %d chunks — skipping rebuild. Use force=True.", existing)
            return existing
    except Exception:
        pass

    collection = client.get_or_create_collection(
        name=COLLECTION,
        metadata={"hnsw:space": "cosine"},
    )

    # Discover all markdown files
    md_files = sorted(KB_DIR.rglob("*.md"))
    logger.info("Found %d markdown files in %s", len(md_files), KB_DIR)

    all_chunks: list[dict] = []
    for md_file in md_files:
        rel = str(md_file.relative_to(KB_DIR))
        text = md_file.read_text(encoding="utf-8", errors="ignore")
        chunks = _split_markdown(text, source=rel)
        all_chunks.extend(chunks)
        logger.debug("  %s → %d chunks", rel, len(chunks))

    # Generate embeddings in batch (fast on CPU for MiniLM)
    texts = [c["text"] for c in all_chunks]
    logger.info("Embedding %d chunks with %s …", len(texts), EMBED_MODEL)
    embeddings = model.encode(texts, batch_size=64, show_progress_bar=True, normalize_embeddings=True)

    # Upsert into ChromaDB
    collection.upsert(
        ids        = [f"chunk_{i}" for i in range(len(all_chunks))],
        embeddings = embeddings.tolist(),
        documents  = texts,
        metadatas  = [
            {"source": c["source"], "section": c["section"], "chunk_idx": c["chunk_idx"]}
            for c in all_chunks
        ],
    )

    logger.info("Index built: %d chunks across %d documents", len(all_chunks), len(md_files))
    return len(all_chunks)


# ─────────────────────────────────────────────────────────────────────────────
# KnowledgeBase  (used at runtime)
# ─────────────────────────────────────────────────────────────────────────────

class KnowledgeBase:
    """
    Runtime interface to the pre-built ChromaDB index.

    Thread-safe: ChromaDB client and SentenceTransformer are both thread-safe
    after initialisation. Safe for concurrent Streamlit sessions.
    """

    def __init__(self) -> None:
        import chromadb
        from sentence_transformers import SentenceTransformer

        if not INDEX_DIR.exists() or not any(INDEX_DIR.iterdir()):
            raise RuntimeError(
                "KB index not built. Run:  python kb_build.py"
            )

        self._model      = SentenceTransformer(EMBED_MODEL)
        self._client     = chromadb.PersistentClient(path=str(INDEX_DIR))
        self._collection = self._client.get_collection(COLLECTION)
        self._n_chunks   = self._collection.count()
        logger.info("KnowledgeBase loaded: %d chunks", self._n_chunks)

    @property
    def chunk_count(self) -> int:
        return self._n_chunks

    def search(
        self,
        query: str,
        n: int = 4,
        min_score: float = 0.50,
        source_filter: str | None = None,
    ) -> list[dict[str, Any]]:
        """
        Semantic search over the KB.

        Args:
            query:         Natural language query.
            n:             Max chunks to return.
            min_score:     Minimum cosine similarity (0–1). Chunks below this
                           are excluded to avoid injecting irrelevant context.
            source_filter: Optional partial path to restrict search to one doc
                           (e.g. "response_codes" or "disputes").

        Returns: list of { text, source, section, score }
        """
        if not query or not query.strip():
            return []

        q_embed = self._model.encode([query.strip()], normalize_embeddings=True)

        where: dict | None = None
        if source_filter:
            # ChromaDB $contains for partial path match
            where = {"source": {"$contains": source_filter}}

        try:
            results = self._collection.query(
                query_embeddings=q_embed.tolist(),
                n_results=min(n, self._n_chunks),
                where=where,
                include=["documents", "metadatas", "distances"],
            )
        except Exception as exc:
            logger.error("KB search failed: %s", exc)
            return []

        chunks = []
        docs      = results.get("documents", [[]])[0]
        metas     = results.get("metadatas", [[]])[0]
        distances = results.get("distances", [[]])[0]

        for doc, meta, dist in zip(docs, metas, distances):
            # ChromaDB cosine distance → similarity: score = 1 - distance
            score = round(1.0 - float(dist), 4)
            if score < min_score:
                continue
            chunks.append({
                "text":    doc,
                "source":  meta.get("source", ""),
                "section": meta.get("section", ""),
                "score":   score,
            })

        return chunks

    def format_context(
        self,
        chunks: list[dict],
        max_chars: int = 3000,
    ) -> str:
        """
        Format retrieved chunks into a compact context block for injection
        into the system prompt.

        Limits total characters to max_chars to avoid bloating the context window.
        Deduplicates by source+section.
        """
        if not chunks:
            return ""

        seen: set[str] = set()
        lines = ["== DOMAIN KNOWLEDGE (retrieved from bank KB) =="]
        total = 0

        for c in sorted(chunks, key=lambda x: -x["score"]):
            key = f"{c['source']}::{c['section']}"
            if key in seen:
                continue
            seen.add(key)

            source_label = c["source"].replace("/", " › ").replace(".md", "")
            chunk_text   = c["text"].strip()

            block = f"\n[{source_label}  score={c['score']:.2f}]\n{chunk_text}\n"
            if total + len(block) > max_chars:
                break

            lines.append(block)
            total += len(block)

        lines.append("== END DOMAIN KNOWLEDGE ==")
        return "\n".join(lines)

    def search_and_format(
        self,
        query: str,
        n: int = 4,
        min_score: float = 0.50,
        max_chars: int = 3000,
    ) -> tuple[str, list[dict]]:
        """
        Convenience: search + format in one call.

        Returns (formatted_context_string, raw_chunks_list).
        formatted_context_string is empty string if no relevant chunks found.
        """
        chunks = self.search(query, n=n, min_score=min_score)
        context = self.format_context(chunks, max_chars=max_chars)
        return context, chunks


# ─────────────────────────────────────────────────────────────────────────────
# Query routing  (Upgrade 1 + 3)
# ─────────────────────────────────────────────────────────────────────────────

def classify_query(question: str) -> str | None:
    """
    Map a user question to a KB source_filter subdirectory path fragment.

    Returns a string for KnowledgeBase.search(source_filter=...) or None
    for an unrouted broad search.

    Priority order:
      1. UPI response codes  (U16, U30, U91 …)
      2. ISO 8583 card codes  (2-digit code + card context)
      3. Dispute / chargeback domain
    """
    q = question

    # Upgrade 3: UPI-specific response codes — unambiguous pattern
    if re.search(r'\bU\d{2,3}\b', q):
        return "upi_response_codes"

    # Upgrade 3: ISO 8583 card codes — require explicit card rail context to avoid
    # false positives (e.g. "last 30 days" contains a 2-digit number)
    if re.search(r'(?<!\w)\d{2}(?!\w)', q) and re.search(
        r'\b(card|visa|mastercard|rupay|debit|credit|pos|iso.?8583)\b', q, re.I
    ):
        return "iso8583_codes"

    # Upgrade 1: Dispute / chargeback domain
    if re.search(
        r'\b(dispute|chargeback|representment|udir|pre.?arbitration|arbitration|disputed)\b',
        q, re.I
    ):
        return "disputes"

    return None


# ─────────────────────────────────────────────────────────────────────────────
# Relationship expansion  (Upgrade 2)
# ─────────────────────────────────────────────────────────────────────────────

_relationships_cache: list[dict] | None = None


def _load_relationships() -> list[dict]:
    global _relationships_cache
    if _relationships_cache is None:
        rel_path = KB_DIR / "kb_relationships.json"
        if rel_path.exists():
            _relationships_cache = json.loads(rel_path.read_text(encoding="utf-8"))
            logger.debug("Loaded %d KB relationships", len(_relationships_cache))
        else:
            _relationships_cache = []
    return _relationships_cache


def expand_related(kb: KnowledgeBase, question: str, chunks: list[dict]) -> list[dict]:
    """
    Post-retrieval relationship expansion.

    For each retrieved chunk, check kb_relationships.json for related sources
    that should be included. Fetches the top-1 chunk from each related source
    using the original question as the query.

    Uses min_score=0.0 for expansion — inclusion is forced by the defined
    relationship, not by score, so any chunk from the related doc is preferable
    to none.
    """
    rels = _load_relationships()
    if not rels or not chunks:
        return chunks

    retrieved_sources = {c["source"] for c in chunks}
    already_added: set[str] = set(retrieved_sources)
    extra: list[dict] = []

    for rel in rels:
        trigger = rel["trigger"]
        also_include = rel["also_include"]
        if any(trigger in src for src in retrieved_sources):
            if not any(also_include in src for src in already_added):
                related = kb.search(question, n=1, min_score=0.0, source_filter=also_include)
                if related:
                    extra.extend(related)
                    already_added.add(also_include)

    return chunks + extra
