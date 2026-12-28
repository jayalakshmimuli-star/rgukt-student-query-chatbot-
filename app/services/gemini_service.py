"""Optimized Google Gemini API integration (official google-genai SDK, Interactions API).

Performance & reliability improvements:
- Reuses a single thread-safe genai.Client instance (HTTP keep-alive pooling).
- Disables hidden SDK retries (attempts=1) so OUR bounded exponential backoff + jitter
  retries ONLY transient 503/429 errors without long waits.
- Uses explicit httpx.Timeout per request.
- Supports genuine SSE streaming via client.interactions.create(..., stream=True).
- Keeps prompts compact and enforces strict anti-hallucination rules.
- Logs timing metrics (TTFT and total Gemini latency).
"""

from __future__ import annotations

import logging
import random
import threading
import time
from collections.abc import Iterator
from typing import Sequence

import httpx
from google import genai
from google.genai import errors as genai_errors

from app.config import (
    GEMINI_API_KEY,
    GEMINI_FALLBACK_MODEL,
    GEMINI_MAX_OUTPUT_TOKENS,
    GEMINI_MAX_RETRIES,
    GEMINI_MODEL,
    GEMINI_THINKING_LEVEL,
    GEMINI_TIMEOUT_SECONDS,
    is_gemini_configured,
)
from app.models import ChatMessage
from app.schemas import SourceItem

logger = logging.getLogger(__name__)

SYSTEM_INSTRUCTION = """You are the **RGUKT RK Valley Smart Student Assistant** for IIIT RGUKT RK Valley (Andhra Pradesh).

STRICT ACCURACY RULES:
1. NEVER invent or guess official RGUKT rules, attendance percentages, fees, exam dates, deadlines, grading cutoffs, scholarships, hostel timings, room numbers, phone numbers, or emails.
2. For any official RGUKT policy, schedule, fee, admission, or contact question, rely ONLY on the provided VERIFIED SOURCES (PDF excerpts and FAQs).
3. If the VERIFIED SOURCES do not contain the exact official answer, say clearly that it is not available in the verified campus documents yet, and advise checking official RGUKT RK Valley notices/offices or asking an admin to upload the circular.
4. When using VERIFIED SOURCES, cite them clearly (e.g., *Source: circular.pdf, Page 2* or *Source: FAQ*).
5. For general study/academic questions (Python, C, SQL, DSA, OS, DBMS, math, physics, career prep), answer clearly and concisely, keeping general guidance separate from official RGUKT rules.
6. Use short paragraphs and bullet points for readability.
"""

_client_lock = threading.Lock()
_cached_client: genai.Client | None = None
_cached_key: str | None = None

RETRYABLE_STATUS_CODES = {429, 503}


def _build_client() -> genai.Client:
    """Create a Google Gen AI client with hidden SDK retries disabled (attempts=1)."""
    return genai.Client(
        api_key=GEMINI_API_KEY,
        http_options={"retry_options": {"attempts": 1}},
    )


def get_client() -> genai.Client:
    """Return a reusable singleton genai.Client keyed by the configured API key."""
    global _cached_client, _cached_key
    with _client_lock:
        if _cached_client is None or _cached_key != GEMINI_API_KEY:
            _cached_client = _build_client()
            _cached_key = GEMINI_API_KEY
        return _cached_client


def reset_client_cache() -> None:
    """Clear the cached client (useful in tests or config reloads)."""
    global _cached_client, _cached_key
    with _client_lock:
        _cached_client = None
        _cached_key = None


def _thinking_level_for_model(model: str) -> str:
    """Map configured thinking level cleanly to values supported by the target model."""
    level = (GEMINI_THINKING_LEVEL or "low").strip().lower()
    is_gemini_4 = model.startswith("gemini-4-") or model.startswith("gemini-3.8-")
    if is_gemini_4 and level == "minimal":
        return "low"
    if level not in {"minimal", "low", "medium", "high", "xhigh"}:
        return "low" if is_gemini_4 else "minimal"
    return level


def _candidate_models() -> list[str]:
    """Return ordered deduplicated list of primary + optional fallback Gemini model."""
    models: list[str] = [GEMINI_MODEL]
    fb = (GEMINI_FALLBACK_MODEL or "").strip()
    if fb and fb not in models:
        models.append(fb)
    return models


def _format_sources_context(sources: Sequence[SourceItem]) -> str:
    if not sources:
        return "VERIFIED SOURCES: None matched."

    lines = ["VERIFIED SOURCES (strictly for official RGUKT details):"]
    for idx, src in enumerate(sources, start=1):
        excerpt = src.excerpt.strip()
        if len(excerpt) > 360:
            excerpt = excerpt[:360] + "..."
        if src.type == "pdf":
            lines.append(f"[{idx}] PDF: {src.title} (Page {src.page_number})\n{excerpt}")
        else:
            lines.append(f"[{idx}] FAQ: {src.title}\n{excerpt}")
    return "\n".join(lines)


def _format_history_context(history: Sequence[ChatMessage]) -> str:
    if not history:
        return ""
    lines = ["RECENT CHAT:"]
    for msg in history[-6:]:
        speaker = "Student" if msg.role == "user" else "Assistant"
        snippet = msg.content.strip()
        if len(snippet) > 320:
            snippet = snippet[:320] + "..."
        lines.append(f"{speaker}: {snippet}")
    return "\n".join(lines)


def build_prompt(question: str, sources: Sequence[SourceItem], history: Sequence[ChatMessage]) -> str:
    """Build a compact, grounded prompt for fast Gemini responses."""
    blocks = [_format_sources_context(sources)]
    hist_block = _format_history_context(history)
    if hist_block:
        blocks.append(hist_block)
    blocks.append(f"QUESTION:\n{question.strip()}")
    return "\n\n".join(blocks)


def build_retrieval_fallback(sources: Sequence[SourceItem], reason: str) -> str:
    """Return a fast, grounded response using verified sources when Gemini is unavailable."""
    if sources:
        parts = [
            f"*(Retrieval-only mode: {reason})*",
            "",
            "Here is what I found in the verified campus sources:",
            "",
        ]
        for idx, src in enumerate(sources, start=1):
            label = f"{src.title} (Page {src.page_number})" if src.type == "pdf" else src.title
            parts.append(f"{idx}. **{label}**")
            parts.append(f"   {src.excerpt}")
            parts.append("")
        parts.append("Please verify official deadlines, fees, and rules against the latest RGUKT RK Valley circular.")
        return "\n".join(parts).strip()

    return (
        f"*(Retrieval-only mode: {reason})*\n\n"
        "Gemini AI is temporarily unavailable and no matching verified FAQ or PDF excerpt was found for this question.\n\n"
        "- Please click **Retry** in a moment.\n"
        "- For official RGUKT notices, check the **Study Materials** page.\n"
        "- I never invent official RGUKT rules, fees, dates, or contacts."
    )


def _backoff_delay(attempt: int) -> float:
    """Short bounded exponential backoff with jitter (keeps student waits short)."""
    base = 0.35 * (2 ** attempt)
    return min(1.5, base + random.uniform(0.05, 0.25))


def _is_retryable_api_error(exc: genai_errors.APIError) -> bool:
    code = getattr(exc, "code", None)
    return code in RETRYABLE_STATUS_CODES


def _timeout_config() -> httpx.Timeout:
    return httpx.Timeout(timeout=GEMINI_TIMEOUT_SECONDS, connect=6.0)


def generate_answer(
    question: str,
    sources: Sequence[SourceItem],
    history: Sequence[ChatMessage],
) -> tuple[str, str]:
    """Non-streaming grounded generation with client reuse, timeout, and controlled retries."""
    if not is_gemini_configured():
        return (
            build_retrieval_fallback(sources, "GEMINI_API_KEY is not configured in .env"),
            "retrieval_fallback",
        )

    prompt = build_prompt(question, sources, history)
    client = get_client()
    last_reason = "could not reach Gemini AI right now"
    t_overall = time.perf_counter()

    for model in _candidate_models():
        level = _thinking_level_for_model(model)
        for attempt in range(GEMINI_MAX_RETRIES + 1):
            t0 = time.perf_counter()
            try:
                interaction = client.interactions.create(
                    model=model,
                    system_instruction=SYSTEM_INSTRUCTION,
                    input=prompt,
                    store=False,
                    generation_config={
                        "max_output_tokens": GEMINI_MAX_OUTPUT_TOKENS,
                        "thinking_level": level,
                    },
                    timeout=_timeout_config(),
                )
                answer_text = (interaction.output_text or "").strip()
                if not answer_text:
                    raise ValueError("Gemini returned an empty response.")
                elapsed_ms = (time.perf_counter() - t0) * 1000
                logger.info(
                    "Gemini OK | model=%s level=%s attempt=%d total_ms=%.0f chars=%d",
                    model, level, attempt + 1, elapsed_ms, len(answer_text),
                )
                return answer_text, "gemini"
            except genai_errors.APIError as exc:
                elapsed_ms = (time.perf_counter() - t0) * 1000
                code = getattr(exc, "code", "?")
                last_reason = f"Gemini API returned HTTP {code}"
                logger.warning(
                    "Gemini APIError | model=%s code=%s attempt=%d elapsed_ms=%.0f msg=%s",
                    model, code, attempt + 1, elapsed_ms, str(exc)[:180],
                )
                if _is_retryable_api_error(exc) and attempt < GEMINI_MAX_RETRIES:
                    time.sleep(_backoff_delay(attempt))
                    continue
                break
            except (httpx.TimeoutException, TimeoutError) as exc:
                elapsed_ms = (time.perf_counter() - t0) * 1000
                last_reason = "Gemini API timed out"
                logger.warning(
                    "Gemini timeout | model=%s attempt=%d elapsed_ms=%.0f err=%s",
                    model, attempt + 1, elapsed_ms, exc,
                )
                break
            except Exception as exc:
                elapsed_ms = (time.perf_counter() - t0) * 1000
                last_reason = "could not reach Gemini AI right now"
                logger.warning(
                    "Gemini unexpected error | model=%s attempt=%d elapsed_ms=%.0f err=%s",
                    model, attempt + 1, elapsed_ms, exc,
                )
                break

    logger.info(
        "Gemini fallback triggered | total_ms=%.0f reason=%s",
        (time.perf_counter() - t_overall) * 1000, last_reason,
    )
    return build_retrieval_fallback(sources, last_reason), "gemini_error_fallback"


def stream_answer(
    question: str,
    sources: Sequence[SourceItem],
    history: Sequence[ChatMessage],
) -> Iterator[tuple[str, str]]:
    """Yield genuine streaming events: ('delta', text_chunk) or ('fallback', full_text).

    Ends by yielding ('meta', mode) where mode is 'gemini', 'retrieval_fallback',
    or 'gemini_error_fallback'.
    """
    if not is_gemini_configured():
        fallback = build_retrieval_fallback(sources, "GEMINI_API_KEY is not configured in .env")
        yield ("fallback", fallback)
        yield ("meta", "retrieval_fallback")
        return

    prompt = build_prompt(question, sources, history)
    client = get_client()
    last_reason = "could not reach Gemini AI right now"

    for model in _candidate_models():
        level = _thinking_level_for_model(model)
        for attempt in range(GEMINI_MAX_RETRIES + 1):
            t0 = time.perf_counter()
            ttft_ms: float | None = None
            emitted_any = False
            total_chars = 0
            try:
                stream = client.interactions.create(
                    model=model,
                    system_instruction=SYSTEM_INSTRUCTION,
                    input=prompt,
                    store=False,
                    stream=True,
                    generation_config={
                        "max_output_tokens": GEMINI_MAX_OUTPUT_TOKENS,
                        "thinking_level": level,
                    },
                    timeout=_timeout_config(),
                )
                for event in stream:
                    ev_type = getattr(event, "event_type", None)
                    if ev_type == "step.delta":
                        delta = getattr(event, "delta", None)
                        if getattr(delta, "type", None) == "text":
                            chunk = getattr(delta, "text", "") or ""
                            if chunk:
                                if ttft_ms is None:
                                    ttft_ms = (time.perf_counter() - t0) * 1000
                                emitted_any = True
                                total_chars += len(chunk)
                                yield ("delta", chunk)
                    elif ev_type == "error":
                        err_obj = getattr(event, "error", None)
                        raise RuntimeError(getattr(err_obj, "message", "Streaming error from Gemini"))

                if emitted_any:
                    logger.info(
                        "Gemini stream OK | model=%s level=%s ttft_ms=%.0f total_ms=%.0f chars=%d",
                        model, level, ttft_ms or 0, (time.perf_counter() - t0) * 1000, total_chars,
                    )
                    yield ("meta", "gemini")
                    return

                raise ValueError("Gemini stream completed without text output.")
            except genai_errors.APIError as exc:
                code = getattr(exc, "code", "?")
                last_reason = f"Gemini API returned HTTP {code}"
                logger.warning(
                    "Gemini stream APIError | model=%s code=%s attempt=%d emitted=%s msg=%s",
                    model, code, attempt + 1, emitted_any, str(exc)[:180],
                )
                if emitted_any:
                    yield ("meta", "gemini")
                    return
                if _is_retryable_api_error(exc) and attempt < GEMINI_MAX_RETRIES:
                    time.sleep(_backoff_delay(attempt))
                    continue
                break
            except (httpx.TimeoutException, TimeoutError) as exc:
                last_reason = "Gemini API timed out"
                logger.warning(
                    "Gemini stream timeout | model=%s attempt=%d emitted=%s err=%s",
                    model, attempt + 1, emitted_any, exc,
                )
                if emitted_any:
                    yield ("meta", "gemini")
                    return
                break
            except Exception as exc:
                last_reason = "could not reach Gemini AI right now"
                logger.warning(
                    "Gemini stream error | model=%s attempt=%d emitted=%s err=%s",
                    model, attempt + 1, emitted_any, exc,
                )
                if emitted_any:
                    yield ("meta", "gemini")
                    return
                break

    fallback = build_retrieval_fallback(sources, last_reason)
    yield ("fallback", fallback)
    yield ("meta", "gemini_error_fallback")
