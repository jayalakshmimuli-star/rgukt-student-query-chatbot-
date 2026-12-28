"""Lightweight, beginner-friendly keyword & TF-IDF scoring helpers.

Using pure Python avoids heavy ML dependencies so the MVP installs and runs fast
on Windows laptops and low-memory servers.
"""

from __future__ import annotations

import math
import re
from collections import Counter

STOPWORDS = {
    "a", "an", "the", "is", "are", "was", "were", "be", "been", "being",
    "in", "on", "at", "to", "for", "of", "with", "by", "from", "as", "into",
    "and", "or", "but", "if", "then", "than", "so", "that", "this", "these",
    "those", "it", "its", "i", "me", "my", "we", "our", "you", "your", "they",
    "their", "what", "when", "where", "who", "whom", "which", "how", "why",
    "can", "could", "should", "would", "do", "does", "did", "have", "has",
    "had", "will", "shall", "may", "might", "about", "there", "here", "any",
    "some", "all", "please", "tell", "give", "know", "want", "need",
}

TOKEN_PATTERN = re.compile(r"[a-z0-9]+")


def tokenize(text: str) -> list[str]:
    """Lowercase text and return meaningful alphanumeric tokens."""
    if not text:
        return []
    tokens = TOKEN_PATTERN.findall(text.lower())
    return [tok for tok in tokens if tok not in STOPWORDS and (len(tok) > 1 or tok.isdigit())]


def _stem_lite(token: str) -> str:
    """Tiny suffix normalization (e.g., 'exams' -> 'exam', 'rules' -> 'rule')."""
    if len(token) > 4 and token.endswith("ies"):
        return token[:-3] + "y"
    if len(token) > 4 and token.endswith("ing"):
        return token[:-3]
    if len(token) > 3 and token.endswith("es"):
        return token[:-2]
    if len(token) > 3 and token.endswith("s") and not token.endswith("ss"):
        return token[:-1]
    return token


def score_documents(query: str, documents: list[str]) -> list[tuple[int, float]]:
    """Rank documents against a query using a simple BM25-inspired TF-IDF score.

    Returns a list of (doc_index, score) tuples sorted by descending score,
    including only documents with score > 0.
    """
    query_tokens = [_stem_lite(t) for t in tokenize(query)]
    if not query_tokens or not documents:
        return []

    query_lower = query.lower().strip()
    doc_tokens_list = [[_stem_lite(t) for t in tokenize(doc)] for doc in documents]
    n_docs = len(doc_tokens_list)

    # Document frequency for each token
    df: Counter[str] = Counter()
    for tokens in doc_tokens_list:
        for unique_tok in set(tokens):
            df[unique_tok] += 1

    avg_len = sum(len(t) for t in doc_tokens_list) / max(1, n_docs)
    k1 = 1.2
    b = 0.75

    scored: list[tuple[int, float]] = []
    unique_query_tokens = set(query_tokens)

    for idx, tokens in enumerate(doc_tokens_list):
        if not tokens:
            continue

        tf = Counter(tokens)
        doc_len = len(tokens)
        score = 0.0

        for q_tok in unique_query_tokens:
            freq = tf.get(q_tok, 0)
            if freq == 0:
                continue
            # Smoothed IDF
            idf = math.log(1.0 + (n_docs - df[q_tok] + 0.5) / (df[q_tok] + 0.5))
            denom = freq + k1 * (1.0 - b + b * (doc_len / max(1.0, avg_len)))
            score += idf * ((freq * (k1 + 1.0)) / max(1e-6, denom))

        # Gentle boost if exact query phrase appears
        if len(query_lower) >= 4 and query_lower in documents[idx].lower():
            score += 1.5

        if score > 0.0:
            scored.append((idx, round(score, 4)))

    scored.sort(key=lambda item: item[1], reverse=True)
    return scored


def make_excerpt(text: str, query: str, max_length: int = 340) -> str:
    """Create a readable snippet centered near the first query token match."""
    cleaned = re.sub(r"\s+", " ", text).strip()
    if len(cleaned) <= max_length:
        return cleaned

    lower = cleaned.lower()
    best_pos = 0
    for tok in tokenize(query):
        pos = lower.find(tok)
        if pos != -1:
            best_pos = max(0, pos - 80)
            break

    snippet = cleaned[best_pos : best_pos + max_length].strip()
    if best_pos > 0:
        snippet = "..." + snippet
    if best_pos + max_length < len(cleaned):
        snippet = snippet + "..."
    return snippet
