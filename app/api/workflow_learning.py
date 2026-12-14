from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.database import get_db
from app.models.teaching import TeachingSession
from app.models.workflow import Workflow
from app.models.workflow_draft import WorkflowDraft
from app.schemas.workflow import WorkflowCreate, WorkflowRead
from app.schemas.workflow_draft import DraftWorkflowUpdate, WorkflowDraftRead
from app.services.workflow_learning_service import infer_draft

router = APIRouter(prefix="/api/v1/teaching-sessions", tags=["workflow learning"])


def _session_or_404(db: Session, session_id: str) -> TeachingSession:
    session = db.get(TeachingSession, session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="Teaching session not found")
    return session


def _draft_or_404(db: Session, session_id: str) -> WorkflowDraft:
    draft = db.query(WorkflowDraft).filter_by(session_id=session_id).one_or_none()
    if draft is None:
        raise HTTPException(status_code=404, detail="Workflow draft not found; generate one from the finished session first")
    return draft


@router.post("/{session_id}/draft-workflow", response_model=WorkflowDraftRead)
def generate_workflow_draft(session_id: str, db: Session = Depends(get_db)) -> WorkflowDraft:
    session = _session_or_404(db, session_id)
    existing = db.query(WorkflowDraft).filter_by(session_id=session_id).one_or_none()
    if existing is not None:
        return existing
    if session.status != "finished":
        raise HTTPException(status_code=409, detail="Finish the teaching session before generating a workflow draft")

    draft_data, _ = infer_draft(session)
    draft = WorkflowDraft(session_id=session_id, **draft_data, status="reviewing")
    db.add(draft)
    db.commit()
    db.refresh(draft)
    return draft


@router.get("/{session_id}/draft-workflow", response_model=WorkflowDraftRead)
def get_workflow_draft(session_id: str, db: Session = Depends(get_db)) -> WorkflowDraft:
    _session_or_404(db, session_id)
    return _draft_or_404(db, session_id)


@router.put("/{session_id}/draft-workflow", response_model=WorkflowDraftRead)
def update_workflow_draft(
    session_id: str,
    payload: DraftWorkflowUpdate,
    db: Session = Depends(get_db),
) -> WorkflowDraft:
    session = _session_or_404(db, session_id)
    draft = _draft_or_404(db, session_id)
    if session.status != "finished" or draft.status != "reviewing":
        raise HTTPException(status_code=409, detail="Only a reviewing draft from a finished session can be edited")
    values = payload.model_dump(exclude={"report"}, mode="json")
    for field, value in values.items():
        setattr(draft, field, value)
    draft.updated_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(draft)
    return draft


@router.post("/{session_id}/draft-workflow/save", response_model=WorkflowRead, status_code=status.HTTP_201_CREATED)
def save_workflow_draft(session_id: str, db: Session = Depends(get_db)) -> Workflow:
    draft = _draft_or_404(db, session_id)
    if draft.status == "saved" and draft.workflow_id is not None:
        workflow = db.get(Workflow, draft.workflow_id)
        if workflow is not None:
            return workflow
        raise HTTPException(status_code=409, detail="The workflow created from this draft no longer exists")
    if draft.status != "reviewing":
        raise HTTPException(status_code=409, detail="This workflow draft cannot be saved")

    canonical_steps = []
    for item in draft.steps:
        canonical_steps.append({key: item[key] for key in (
            "order", "action", "target", "target_role", "target_label", "value", "variable_name",
            "direction", "distance", "url",
        ) if key in item and item[key] is not None})
    try:
        payload = WorkflowCreate.model_validate({
            "name": draft.name,
            "description": draft.description,
            "platform": draft.platform,
            "application_name": draft.application_name,
            "status": "active",
            "steps": canonical_steps,
        })
    except Exception as exc:
        raise HTTPException(status_code=422, detail=f"Review the draft steps before saving: {exc}") from exc

    workflow = Workflow(**payload.model_dump(mode="json"))
    db.add(workflow)
    db.flush()
    draft.status = "saved"
    draft.workflow_id = workflow.id
    draft.updated_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(workflow)
    return workflow
