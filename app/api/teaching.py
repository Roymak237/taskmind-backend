from datetime import datetime, timezone
import logging
from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, HttpUrl
from sqlalchemy.orm import Session

from app.adapters.browser import pause_observer, start_observer, stop_observer
from app.database import get_db
from app.models.teaching import RecordedEvent, TeachingSession
from app.schemas.teaching import EventInput, TeachingSessionCreate, TeachingSessionRead

router = APIRouter(prefix="/api/v1/teaching-sessions", tags=["teaching"])
logger = logging.getLogger(__name__)


class ObserverStartRequest(BaseModel):
    target_url: HttpUrl


class ObserverStartResponse(BaseModel):
    status: str
    message: str


@router.post("/{session_id}/start-observer", response_model=ObserverStartResponse)
async def start_observer_endpoint(
    session_id: str,
    payload: ObserverStartRequest,
    db: Session = Depends(get_db),
) -> ObserverStartResponse:
    session = _session_or_404(db, session_id)
    if session.platform != "windows":
        raise HTTPException(status_code=409, detail="Playwright observer is reserved for Windows sessions")
    if session.status != "recording":
        raise HTTPException(status_code=409, detail="Can only start an observer for a recording session")
    try:
        await start_observer(session_id, str(payload.target_url))
    except Exception as exc:
        logger.exception("Could not start Playwright observer for session %s", session_id)
        raise HTTPException(status_code=503, detail="Could not start the browser observer. Check that Playwright Chromium is installed.") from exc
    session.target_context = {**session.target_context, "target_url": str(payload.target_url)}
    db.commit()
    return ObserverStartResponse(status="started", message="Playwright opened a browser window for this session")


@router.post("/{session_id}/target", response_model=ObserverStartResponse)
def set_session_target(
    session_id: str,
    payload: ObserverStartRequest,
    db: Session = Depends(get_db)
) -> ObserverStartResponse:
    session = _session_or_404(db, session_id)
    if session.platform != "android":
        raise HTTPException(status_code=409, detail="Embedded Flutter browser capture is reserved for Android sessions")
    if session.status != "recording":
        raise HTTPException(status_code=409, detail="Can only start observer for recording session")
    
    # The Flutter browser is the capture surface. Do not launch a second browser
    # process here: doing so would record a different page and duplicate events.
    session.target_context = {**session.target_context, "target_url": str(payload.target_url)}
    db.commit()
    return ObserverStartResponse(status="ready", message="Target URL saved for this teaching session")


def _session_or_404(db: Session, session_id: str) -> TeachingSession:
    session = db.get(TeachingSession, session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="Teaching session not found")
    return session


@router.post("", response_model=TeachingSessionRead, status_code=status.HTTP_201_CREATED)
def create_session(payload: TeachingSessionCreate, db: Session = Depends(get_db)) -> TeachingSession:
    if not payload.consent_confirmed:
        raise HTTPException(status_code=422, detail="Explicit consent is required to start teaching")
    session = TeachingSession(platform=payload.platform.value, target_context=payload.target_context,
                              status="recording", consent_record={"confirmed": True, "at": datetime.now(timezone.utc).isoformat()})
    db.add(session)
    db.commit()
    db.refresh(session)
    return session


@router.get("/{session_id}", response_model=TeachingSessionRead)
def get_session(session_id: str, db: Session = Depends(get_db)) -> TeachingSession:
    return _session_or_404(db, session_id)


@router.post("/{session_id}/events", response_model=TeachingSessionRead)
def add_events(session_id: str, events: list[EventInput], db: Session = Depends(get_db)) -> TeachingSession:
    session = _session_or_404(db, session_id)
    if session.status != "recording":
        raise HTTPException(status_code=409, detail="Events can only be added while recording")
    existing = {event.id for event in session.events}
    last_sequence = max((event.sequence for event in session.events), default=0)
    pending = []
    for event in events:
        event_id = str(event.event_id)
        if event_id in existing:
            continue
        # Allocate sequence numbers on the server. Browser document reloads can
        # reset JavaScript state, while the persisted session sequence must not.
        last_sequence += 1
        pending.append(RecordedEvent(id=event_id, session_id=session.id, sequence=last_sequence,
            timestamp=event.timestamp, event_type=event.event_type, application_context=event.application_context,
            target=event.target, input_data=event.input, screenshot_ref=event.screenshot_ref,
            capture_capabilities=event.capture_capabilities))
        existing.add(event_id)
    db.add_all(pending)
    db.commit()
    return _session_or_404(db, session_id)


def _transition(session_id: str, action: str, db: Session) -> TeachingSession:
    session = _session_or_404(db, session_id)
    expected = "recording" if action == "pause" else "paused" if action == "resume" else {"recording", "paused"}
    allowed = expected if isinstance(expected, set) else {expected}
    if session.status not in allowed:
        raise HTTPException(status_code=409, detail=f"Cannot {action} a {session.status} session")
    if action == "pause":
        session.status = "paused"
    elif action == "resume":
        session.status = "recording"
    else:
        session.status = "finished"
        session.ended_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(session)
    return session


@router.post("/{session_id}/pause", response_model=TeachingSessionRead)
async def pause_session(session_id: str, db: Session = Depends(get_db)) -> TeachingSession:
    session = _transition(session_id, "pause", db)
    await pause_observer(session_id, True)
    return session


@router.post("/{session_id}/resume", response_model=TeachingSessionRead)
async def resume_session(session_id: str, db: Session = Depends(get_db)) -> TeachingSession:
    session = _transition(session_id, "resume", db)
    await pause_observer(session_id, False)
    return session


@router.post("/{session_id}/finish", response_model=TeachingSessionRead)
async def finish_session(session_id: str, db: Session = Depends(get_db)) -> TeachingSession:
    session = _transition(session_id, "finish", db)
    await stop_observer(session_id)
    return session
