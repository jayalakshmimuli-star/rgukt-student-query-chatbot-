"""Authenticated, user-scoped chat & genuine SSE streaming endpoints."""

from __future__ import annotations

import json
import logging
import time
from collections.abc import AsyncIterator

import anyio
from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import StreamingResponse
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.config import MAX_HISTORY_MESSAGES
from app.database import SessionLocal, get_db
from app.models import ChatMessage, ChatSession, User, utc_now
from app.schemas import (
    ChatRequest,
    ChatResponse,
    MessageOut,
    SessionDetailOut,
    SessionOut,
    SourceItem,
)
from app.services.auth_service import get_current_user, log_activity
from app.services.faq_service import search_faqs
from app.services.gemini_service import generate_answer, stream_answer
from app.services.pdf_service import search_pdf_chunks

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api", tags=["Chat"])


def _serialize_message(message: ChatMessage) -> MessageOut:
    try:
        raw_sources = json.loads(message.sources_json or "[]")
        sources = [SourceItem(**src) for src in raw_sources]
    except Exception:
        sources = []
    return MessageOut(
        id=message.id,
        session_id=message.session_id,
        role=message.role,  # type: ignore[arg-type]
        content=message.content,
        sources=sources,
        mode=message.mode,
        created_at=message.created_at,
    )


def _make_session_title(message_text: str) -> str:
    cleaned = " ".join(message_text.strip().split())
    if len(cleaned) <= 46:
        return cleaned or "New Chat"
    return cleaned[:43].rstrip() + "..."


def _sse_event(event: str, payload: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"


def _get_owned_session(db: Session, session_id: int, user: User) -> ChatSession:
    session = db.get(ChatSession, session_id)
    if not session or session.user_id != user.id:
        raise HTTPException(status_code=404, detail="Chat session not found.")
    return session


def _retrieve_sources(db: Session, question: str) -> tuple[list[SourceItem], float]:
    t0 = time.perf_counter()
    pdf_sources = search_pdf_chunks(db, question)
    faq_sources = search_faqs(db, question)
    combined = sorted(
        [*pdf_sources, *faq_sources],
        key=lambda item: (1 if item.type == "pdf" else 0, item.score),
        reverse=True,
    )
    elapsed_ms = (time.perf_counter() - t0) * 1000
    return combined, elapsed_ms


@router.get("/sessions", response_model=list[SessionOut])
def list_sessions(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[SessionOut]:
    """List only the authenticated user's chat sessions, newest updated first."""
    rows = (
        db.query(ChatSession, func.count(ChatMessage.id).label("msg_count"))
        .outerjoin(ChatMessage, ChatMessage.session_id == ChatSession.id)
        .filter(ChatSession.user_id == current_user.id)
        .group_by(ChatSession.id)
        .order_by(ChatSession.updated_at.desc(), ChatSession.id.desc())
        .all()
    )
    return [
        SessionOut(
            id=session.id,
            title=session.title,
            message_count=int(msg_count),
            created_at=session.created_at,
            updated_at=session.updated_at,
        )
        for session, msg_count in rows
    ]


@router.post("/sessions", response_model=SessionOut, status_code=status.HTTP_201_CREATED)
def create_session(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> SessionOut:
    """Create a new empty chat session belonging to the current user."""
    session = ChatSession(title="New Chat", user_id=current_user.id)
    db.add(session)
    db.commit()
    db.refresh(session)
    return SessionOut(
        id=session.id,
        title=session.title,
        message_count=0,
        created_at=session.created_at,
        updated_at=session.updated_at,
    )


@router.get("/sessions/{session_id}", response_model=SessionDetailOut)
def get_session_detail(
    session_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> SessionDetailOut:
    session = _get_owned_session(db, session_id, current_user)
    messages = [_serialize_message(msg) for msg in session.messages]
    return SessionDetailOut(
        id=session.id,
        title=session.title,
        created_at=session.created_at,
        updated_at=session.updated_at,
        messages=messages,
    )


@router.delete("/sessions/{session_id}/messages", status_code=status.HTTP_200_OK)
def clear_session_messages(
    session_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, str]:
    """Clear all messages inside the user's chat session without deleting the session."""
    session = _get_owned_session(db, session_id, current_user)
    db.query(ChatMessage).filter(ChatMessage.session_id == session.id).delete(
        synchronize_session=False
    )
    session.title = "New Chat"
    session.updated_at = utc_now()
    db.commit()
    return {"status": "cleared"}


@router.delete("/sessions/{session_id}", status_code=status.HTTP_200_OK)
def delete_session(
    session_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, str]:
    session = _get_owned_session(db, session_id, current_user)
    db.delete(session)
    db.commit()
    return {"status": "deleted"}


@router.post("/chat", response_model=ChatResponse)
def send_chat_message(
    payload: ChatRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ChatResponse:
    """Non-streaming chat endpoint (preserved for compatibility & tests)."""
    question = payload.message.strip()
    if not question:
        raise HTTPException(status_code=400, detail="Message cannot be empty.")

    t_db = time.perf_counter()
    if payload.session_id is not None:
        session = _get_owned_session(db, payload.session_id, current_user)
    else:
        session = ChatSession(title=_make_session_title(question), user_id=current_user.id)
        db.add(session)
        db.flush()

    history = (
        db.query(ChatMessage)
        .filter(ChatMessage.session_id == session.id)
        .order_by(ChatMessage.created_at.desc(), ChatMessage.id.desc())
        .limit(MAX_HISTORY_MESSAGES)
        .all()
    )
    history.reverse()
    db_ms = (time.perf_counter() - t_db) * 1000

    combined_sources, retrieval_ms = _retrieve_sources(db, question)
    logger.info(
        "Chat timing | user=%d db_ms=%.1f retrieval_ms=%.1f sources=%d",
        current_user.id, db_ms, retrieval_ms, len(combined_sources),
    )

    answer_text, mode = generate_answer(
        question=question,
        sources=combined_sources,
        history=history,
    )

    if session.title == "New Chat" and len(history) == 0:
        session.title = _make_session_title(question)
    session.updated_at = utc_now()

    user_msg = ChatMessage(
        session_id=session.id,
        role="user",
        content=question,
        sources_json="[]",
        mode="user",
    )
    assistant_msg = ChatMessage(
        session_id=session.id,
        role="assistant",
        content=answer_text,
        sources_json=json.dumps([src.model_dump() for src in combined_sources]),
        mode=mode,
    )
    db.add(user_msg)
    db.add(assistant_msg)
    db.commit()
    db.refresh(user_msg)
    db.refresh(assistant_msg)
    db.refresh(session)

    if len(history) == 0:
        log_activity(db, current_user.id, "chat_started", f"Started chat: {session.title[:80]}")

    return ChatResponse(
        session_id=session.id,
        session_title=session.title,
        user_message=_serialize_message(user_msg),
        assistant_message=_serialize_message(assistant_msg),
        mode=mode,
    )


@router.post("/chat/stream")
async def stream_chat_message(
    payload: ChatRequest,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Genuine SSE streaming endpoint powered by Gemini Interactions API stream=True."""
    question = payload.message.strip()
    if not question:
        raise HTTPException(status_code=400, detail="Message cannot be empty.")

    t_db = time.perf_counter()
    if payload.session_id is not None:
        session = _get_owned_session(db, payload.session_id, current_user)
    else:
        session = ChatSession(title=_make_session_title(question), user_id=current_user.id)
        db.add(session)
        db.flush()

    history = (
        db.query(ChatMessage)
        .filter(ChatMessage.session_id == session.id)
        .order_by(ChatMessage.created_at.desc(), ChatMessage.id.desc())
        .limit(MAX_HISTORY_MESSAGES)
        .all()
    )
    history.reverse()

    if session.title == "New Chat" and len(history) == 0:
        session.title = _make_session_title(question)
    session.updated_at = utc_now()

    user_msg = ChatMessage(
        session_id=session.id,
        role="user",
        content=question,
        sources_json="[]",
        mode="user",
    )
    db.add(user_msg)
    db.commit()
    db.refresh(user_msg)
    db.refresh(session)

    session_id = session.id
    session_title = session.title
    user_msg_dict = _serialize_message(user_msg).model_dump(mode="json")
    is_first_turn = len(history) == 0
    user_id = current_user.id
    db_ms = (time.perf_counter() - t_db) * 1000

    # Snapshot plain history content so the background streaming thread never touches closed ORM state
    history_snapshot = [
        ChatMessage(role=m.role, content=m.content) for m in history
    ]

    combined_sources, retrieval_ms = _retrieve_sources(db, question)
    sources_dicts = [src.model_dump() for src in combined_sources]
    logger.info(
        "Stream chat prep | user=%d session=%d db_ms=%.1f retrieval_ms=%.1f sources=%d",
        user_id, session_id, db_ms, retrieval_ms, len(combined_sources),
    )

    async def event_generator() -> AsyncIterator[str]:
        # 1. Immediately send session metadata + verified sources before Gemini begins generating
        yield _sse_event(
            "sources",
            {
                "session_id": session_id,
                "session_title": session_title,
                "user_message": user_msg_dict,
                "sources": sources_dicts,
            },
        )

        # 2. Stream real incremental Gemini text chunks using a worker thread + anyio stream
        send_stream, recv_stream = anyio.create_memory_object_stream(64)

        def _producer() -> None:
            try:
                for kind, value in stream_answer(question, combined_sources, history_snapshot):
                    anyio.from_thread.run(send_stream.send, (kind, value))
            except Exception as exc:
                logger.exception("Stream producer error: %s", exc)
                anyio.from_thread.run(send_stream.send, ("error", "Stream interrupted."))
            finally:
                anyio.from_thread.run(send_stream.aclose)

        accumulated: list[str] = []
        mode = "gemini"
        disconnected = False

        async with anyio.create_task_group() as tg:
            tg.start_soon(anyio.to_thread.run_sync, _producer)
            async with recv_stream:
                async for kind, value in recv_stream:
                    if await request.is_disconnected():
                        disconnected = True
                        logger.info("Client disconnected during stream | session=%d", session_id)
                        break

                    if kind == "delta":
                        accumulated.append(value)
                        yield _sse_event("delta", {"text": value})
                    elif kind == "fallback":
                        accumulated = [value]
                        yield _sse_event("delta", {"text": value, "replace": True})
                    elif kind == "meta":
                        mode = value
                    elif kind == "error":
                        yield _sse_event("error", {"detail": value})

        full_text = "".join(accumulated).strip()
        if not full_text and not disconnected:
            full_text = "Sorry, no response could be generated. Please try again."
            mode = "gemini_error_fallback"

        # 3. Persist assistant response in SQLite using a fresh DB session
        assistant_dict = None
        if full_text:
            save_db = SessionLocal()
            try:
                sess = save_db.get(ChatSession, session_id)
                if sess:
                    sess.updated_at = utc_now()
                assistant_msg = ChatMessage(
                    session_id=session_id,
                    role="assistant",
                    content=full_text,
                    sources_json=json.dumps(sources_dicts),
                    mode=mode,
                )
                save_db.add(assistant_msg)
                save_db.commit()
                save_db.refresh(assistant_msg)
                assistant_dict = _serialize_message(assistant_msg).model_dump(mode="json")
                if is_first_turn:
                    log_activity(save_db, user_id, "chat_started", f"Started chat: {session_title[:80]}")
            finally:
                save_db.close()

        if not disconnected:
            yield _sse_event(
                "done",
                {
                    "session_id": session_id,
                    "session_title": session_title,
                    "mode": mode,
                    "assistant_message": assistant_dict,
                },
            )

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
