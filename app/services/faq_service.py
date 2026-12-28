"""FAQ knowledge base loader and search service."""

from __future__ import annotations

import json
import logging
from sqlalchemy.orm import Session

from app.config import FAQ_SEED_PATH, MAX_FAQ_RESULTS
from app.models import FAQEntry
from app.schemas import SourceItem
from app.services.text_search import make_excerpt, score_documents

logger = logging.getLogger(__name__)


def seed_faqs_if_empty(db: Session) -> int:
    """Load starter FAQs from data/faqs.json if the faq_entries table is empty."""
    existing_count = db.query(FAQEntry).count()
    if existing_count > 0:
        return 0

    if not FAQ_SEED_PATH.exists():
        logger.warning("FAQ seed file not found at %s", FAQ_SEED_PATH)
        return 0

    try:
        items = json.loads(FAQ_SEED_PATH.read_text(encoding="utf-8"))
    except Exception as exc:
        logger.error("Failed to read FAQ seed JSON: %s", exc)
        return 0

    added = 0
    for item in items:
        question = str(item.get("question", "")).strip()
        answer = str(item.get("answer", "")).strip()
        category = str(item.get("category", "General")).strip()
        if not question or not answer:
            continue

        entry = FAQEntry(
            category=category,
            question=question,
            answer=answer,
            keywords=str(item.get("keywords", "")).strip(),
            source_label=str(item.get("source_label", "FAQ Knowledge Base")).strip(),
        )
        db.add(entry)
        added += 1

    if added > 0:
        db.commit()
    return added


def search_faqs(
    db: Session,
    query: str,
    top_k: int = MAX_FAQ_RESULTS,
    min_score: float = 0.65,
) -> list[SourceItem]:
    """Return top matching FAQ entries as SourceItem objects."""
    entries = db.query(FAQEntry).all()
    if not entries:
        return []

    corpus = [
        f"{entry.question} {entry.question} {entry.category} {entry.keywords} {entry.answer}"
        for entry in entries
    ]
    ranked = score_documents(query, corpus)

    results: list[SourceItem] = []
    for idx, score in ranked[:top_k]:
        if score < min_score:
            continue
        entry = entries[idx]
        results.append(
            SourceItem(
                type="faq",
                title=entry.question,
                subtitle=f"FAQ · {entry.category} ({entry.source_label})",
                page_number=None,
                excerpt=make_excerpt(entry.answer, query, max_length=420),
                score=score,
            )
        )
    return results
