import re
from collections import Counter
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from uuid import uuid4

from app.models.teaching import TeachingSession
from app.schemas.workflow_draft import InferenceReport, InferredStep


_VARIABLE_LABELS = (
    (re.compile(r"\b(customer|contact|full|first|last)?\s*name\b", re.I), "customer_name"),
    (re.compile(r"\b(email|e-mail)\b", re.I), "email"),
    (re.compile(r"\b(phone|mobile|telephone|tel)\b", re.I), "phone_number"),
    (re.compile(r"\b(date of birth|birth date|dob)\b", re.I), "date_of_birth"),
    (re.compile(r"\b(date|due date)\b", re.I), "date"),
    (re.compile(r"\b(address)\b", re.I), "address"),
    (re.compile(r"\b(company|organization|organisation)\b", re.I), "company_name"),
    (re.compile(r"\b(amount|price|total)\b", re.I), "amount"),
)
_SENSITIVE_QUERY_KEYS = re.compile(r"password|secret|token|auth|session|credential|code", re.I)


def _safe_url(value: object) -> str | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        parts = urlsplit(value)
        if parts.scheme not in {"http", "https"} or not parts.netloc:
            return None
        hostname = parts.hostname
        if not hostname:
            return None
        if ":" in hostname and not hostname.startswith("["):
            hostname = f"[{hostname}]"
        netloc = hostname if parts.port is None else f"{hostname}:{parts.port}"
        query = [(key, "[REDACTED]" if _SENSITIVE_QUERY_KEYS.search(key) else item)
                 for key, item in parse_qsl(parts.query, keep_blank_values=True)]
        safe = urlunsplit((parts.scheme, netloc, parts.path, urlencode(query), ""))
        return safe if len(safe) <= 2000 else None
    except ValueError:
        return None


def _variable_candidate(label: str, value: str) -> tuple[str | None, float]:
    if not value.strip():
        return None, 0.4
    for pattern, variable in _VARIABLE_LABELS:
        if pattern.search(label):
            return variable, 0.86
    if re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", value):
        return "email", 0.78
    digits = re.sub(r"\D", "", value)
    if len(digits) >= 7 and len(value) <= 24:
        return "phone_number", 0.58
    return None, 0.5


def infer_draft(session: TeachingSession) -> tuple[dict, dict]:
    """Create an explainable draft and an audit report from stored session evidence."""
    events = sorted(session.events, key=lambda event: (event.sequence, event.timestamp))
    seen: set[str] = set()
    unique_events = []
    ignored: list[dict] = []
    warnings: list[str] = [
        "Evidence scores are heuristic signals, not measured probabilities of successful execution.",
        "Expected-state checks are not inferred from the current browser event evidence.",
    ]
    for event in events:
        if event.id in seen:
            ignored.append({"event_id": event.id, "sequence": event.sequence, "reason": "Duplicate event ID"})
            continue
        seen.add(event.id)
        unique_events.append(event)

    sequences = sorted({event.sequence for event in unique_events})
    missing = sorted(set(range(1, sequences[-1] + 1)) - set(sequences)) if sequences else []
    if missing:
        warnings.append(f"The recording has missing event sequence numbers: {', '.join(map(str, missing[:20]))}.")

    app_names = [str(event.application_context.get("name", "")).strip() for event in unique_events]
    app_name = Counter(name for name in app_names if name).most_common(1)
    application_name = app_name[0][0][:160] if app_name else "Browser application"
    page_contexts = {
        str(event.application_context.get("page_url"))
        for event in unique_events
        if event.application_context.get("page_url")
    }

    steps: list[InferredStep] = []
    for event in unique_events:
        if len(steps) >= 100:
            ignored.append({"event_id": event.id, "sequence": event.sequence, "reason": "Draft limit of 100 steps reached"})
            continue
        event_type = event.event_type
        target_data = event.target or {}
        target_label = str(target_data.get("name") or target_data.get("label") or "").strip() or None
        if target_label is not None:
            target_label = target_label[:300]
        target_role = str(target_data.get("role") or "").strip() or None
        event_context = event.application_context or {}
        event_input = event.input_data or {}
        common = {
            "step_key": str(uuid4()),
            "order": len(steps) + 1,
            "target_role": target_role,
            "target_label": target_label,
            "source_event_ids": [event.id],
            "event_sequence": event.sequence,
            "event_timestamp": event.timestamp,
            "page_url": _safe_url(event_context.get("page_url")),
        }

        if event_type == "click":
            reason = None if target_label else "No accessible target name was recorded; enter a target before saving."
            steps.append(InferredStep(
                **common, action="click", target=target_label,
                confidence=0.9 if target_label and target_role else 0.62 if target_label else 0.2,
                review_reason=reason,
            ))
        elif event_type in {"input", "selection"}:
            kind = str(event_input.get("kind", "none")).lower()
            value = event_input.get("value")
            if event_input.get("redacted") or kind in {"password", "secret", "credential", "sensitive"} or value is None:
                ignored.append({"event_id": event.id, "sequence": event.sequence, "reason": "Sensitive or unavailable input was excluded"})
                continue
            observed = str(value)
            if len(observed) > 2000:
                observed = observed[:2000]
                warnings.append(f"Input from event {event.sequence} was truncated to the 2,000-character workflow limit.")
            variable_name, confidence = _variable_candidate(target_label or "", observed)
            if not target_label:
                reason = "No accessible field name was recorded; identify the input field before saving."
                confidence = min(confidence, 0.25)
            elif variable_name:
                reason = f"Possible {variable_name.replace('_', ' ')} value inferred from the field label or value; confirm or edit it."
            else:
                reason = "Kept as a fixed value; mark it as a variable if it should change between runs."
            steps.append(InferredStep(
                **common,
                action="input",
                target=target_label,
                value=f"{{{{{variable_name}}}}}" if variable_name else observed,
                observed_value=observed,
                variable_name=variable_name,
                is_variable=variable_name is not None,
                confidence=confidence,
                review_reason=reason,
            ))
        elif event_type == "scroll":
            steps.append(InferredStep(
                **common,
                action="scroll",
                target=target_label or "Page",
                direction=str(target_data.get("direction") or "down"),
                distance=target_data.get("distance"),
                confidence=0.45,
                review_reason="Scroll direction and distance were not reliably captured; review this step.",
            ))
        elif event_type == "navigation":
            url = _safe_url(event_context.get("page_url"))
            if url is None:
                ignored.append({"event_id": event.id, "sequence": event.sequence, "reason": "Navigation URL was missing or unsupported"})
                continue
            steps.append(InferredStep(
                **common,
                action="navigate",
                target=target_label,
                url=url,
                confidence=0.85,
                review_reason="Confirm this navigation is part of the workflow.",
            ))
        else:
            ignored.append({"event_id": event.id, "sequence": event.sequence, "reason": f"Unsupported event type: {event_type}"})

    if not steps:
        warnings.append("No usable workflow steps could be inferred. The recording may contain only redacted or unsupported events.")
    if any(step.confidence < 0.6 for step in steps):
        warnings.append("Some steps have low target confidence and need manual review.")
    if len(page_contexts) > 1:
        warnings.append("The recording spans multiple page URLs. Review navigation and page-specific targets.")
    if any(step.is_variable for step in steps):
        warnings.append("Variable suggestions use field labels and simple value patterns, not a trained model.")
    if ignored:
        warnings.append(f"{len(ignored)} event(s) were excluded from the draft; the original evidence remains in the teaching session.")

    report = InferenceReport(
        source_event_count=len(events),
        inferred_step_count=len(steps),
        ignored_event_count=len(ignored),
        page_context_count=len(page_contexts),
        missing_sequences=missing,
        warnings=warnings,
        ignored_events=ignored[:1000],
    )
    name = f"Workflow in {application_name}"[:120]
    description = "Rule-based draft inferred from a reviewed browser teaching session."
    draft = {
        "name": name,
        "description": description,
        "platform": session.platform,
        "application_name": application_name,
        "steps": [step.model_dump(mode="json") for step in steps],
        "report": report.model_dump(mode="json"),
    }
    return draft, report.model_dump(mode="json")
