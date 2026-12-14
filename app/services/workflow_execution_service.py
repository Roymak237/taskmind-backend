"""Workflow execution engine using Playwright for browser workflows."""

import asyncio
import logging
import re
import time
from datetime import datetime, timezone
from typing import Any

from playwright.async_api import Page

from app.database import SessionLocal
from app.models.workflow import Workflow
from app.models.workflow_execution import WorkflowExecution

logger = logging.getLogger(__name__)

_VARIABLE_RE = re.compile(r"\{\{([a-z][a-z0-9_]*)\}\}")


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def resolve_variables(text: str | None, variables: dict[str, str]) -> str | None:
    """Replace {{variable_name}} placeholders with user-supplied values."""
    if text is None:
        return None

    def replacer(match: re.Match[str]) -> str:
        name = match.group(1)
        return variables.get(name, match.group(0))

    return _VARIABLE_RE.sub(replacer, text)


def unresolved_variables(text: str | None) -> list[str]:
    """Return list of variable names still present as {{name}} in text."""
    if text is None:
        return []
    return _VARIABLE_RE.findall(text)


class WorkflowExecutionService:
    """Runs saved browser workflows with Playwright and records results."""

    def __init__(self, execution_id: int, variables: dict[str, str]) -> None:
        self.execution_id = execution_id
        self.variables = variables
        self.db = SessionLocal()
        self._cancelled = False

    def _mark_cancelled(self) -> None:
        self._cancelled = True

    def is_cancelled(self) -> bool:
        return self._cancelled

    def _update(
        self,
        *,
        status: str | None = None,
        current_step: int | None = None,
        error_message: str | None = None,
        error_step: int | None = None,
        step_result: dict[str, Any] | None = None,
        completed_at: datetime | None = None,
    ) -> None:
        execution = self.db.get(WorkflowExecution, self.execution_id)
        if execution is None:
            return
        if status is not None:
            execution.status = status
        if current_step is not None:
            execution.current_step = current_step
        if error_message is not None:
            execution.error_message = error_message
        if error_step is not None:
            execution.error_step = error_step
        if step_result is not None:
            execution.step_results = list(execution.step_results or [])
            execution.step_results.append(step_result)
        if completed_at is not None:
            execution.completed_at = completed_at
        self.db.add(execution)
        self.db.commit()

    async def _locate_element(self, page: Page, step) -> Any:
        """Locate a page element using the step's target information."""
        target = step.target or ""
        role = (step.target_role or "").lower()
        label = (step.target_label or "").strip()

        # Try role + name first (most reliable for accessible targets)
        if role and target:
            try:
                locator = page.get_by_role(role, name=target)
                if await locator.count() > 0:
                    return locator.first
            except Exception:
                pass

        # Try accessible label
        if label:
            try:
                locator = page.get_by_label(label)
                if await locator.count() > 0:
                    return locator.first
            except Exception:
                pass

        # Try exact text
        if target:
            try:
                locator = page.get_by_text(target, exact=True)
                if await locator.count() > 0:
                    return locator.first
            except Exception:
                pass

        # Fallback: CSS selector if it looks like one
        if target and (
            target.startswith(("#", ".", "[")) or " " in target or ">" in target
        ):
            try:
                locator = page.locator(target)
                if await locator.count() > 0:
                    return locator.first
            except Exception:
                pass

        # Last resort: partial text match
        if target:
            try:
                locator = page.get_by_text(target)
                if await locator.count() > 0:
                    return locator.first
            except Exception:
                pass

        raise RuntimeError(f"Could not locate element: {target} (role={role})")

    async def _run_browser(self, workflow: Workflow) -> None:
        """Launch Playwright and execute the workflow steps."""
        from playwright.async_api import async_playwright

        playwright = await async_playwright().start()
        browser = await playwright.chromium.launch(headless=False)
        context = await browser.new_context(
            viewport={"width": 1280, "height": 720},
        )
        page = await context.new_page()

        step_results: list[dict[str, Any]] = []

        try:
            for index, step in enumerate(workflow.steps, start=1):
                if self.is_cancelled():
                    self._update(
                        status="cancelled",
                        current_step=index - 1,
                        completed_at=utc_now(),
                    )
                    return

                step_start = time.monotonic()
                result: dict[str, Any] = {
                    "step": index,
                    "action": step.action,
                    "status": "ok",
                    "message": None,
                    "duration_ms": None,
                }

                try:
                    if step.action == "navigate":
                        url = resolve_variables(step.url, self.variables)
                        if not url:
                            raise RuntimeError("Navigate step has no URL")
                        await page.goto(url, wait_until="domcontentloaded", timeout=30000)
                        result["message"] = f"Navigated to {url}"

                    elif step.action == "click":
                        element = await self._locate_element(page, step)
                        await element.click(timeout=15000)
                        result["message"] = f"Clicked {step.target or 'element'}"

                    elif step.action == "input":
                        element = await self._locate_element(page, step)
                        value = resolve_variables(step.value, self.variables)
                        unresolved = unresolved_variables(step.value)
                        if unresolved:
                            raise RuntimeError(
                                f"Unresolved variables: {', '.join(unresolved)}"
                            )
                        if value is None:
                            raise RuntimeError("Input step has no value")
                        await element.fill("", timeout=15000)
                        await element.type(value, delay=10, timeout=15000)
                        result["message"] = f"Entered text into {step.target or 'element'}"

                    elif step.action == "scroll":
                        direction = step.direction or "down"
                        distance = step.distance or 300
                        if direction == "down":
                            await page.evaluate(f"window.scrollBy(0, {distance})")
                        elif direction == "up":
                            await page.evaluate(f"window.scrollBy(0, -{distance})")
                        elif direction == "left":
                            await page.evaluate(f"window.scrollBy(-{distance}, 0)")
                        elif direction == "right":
                            await page.evaluate(f"window.scrollBy({distance}, 0)")
                        result["message"] = f"Scrolled {direction} by {distance}px"

                    else:
                        raise RuntimeError(f"Unknown action: {step.action}")

                except Exception as exc:
                    result["status"] = "failed"
                    result["message"] = str(exc)
                    self._update(
                        status="failed",
                        current_step=index,
                        error_message=str(exc),
                        error_step=index,
                        step_result=result,
                        completed_at=utc_now(),
                    )
                    return

                duration_ms = int((time.monotonic() - step_start) * 1000)
                result["duration_ms"] = duration_ms
                step_results.append(result)
                self._update(
                    current_step=index,
                    step_result=result,
                )

            self._update(
                status="completed",
                current_step=len(workflow.steps),
                step_results=step_results,
                completed_at=utc_now(),
            )

        finally:
            try:
                await context.close()
            except Exception:
                pass
            try:
                await browser.close()
            except Exception:
                pass
            try:
                await playwright.stop()
            except Exception:
                pass
            self.db.close()

    async def run(self) -> None:
        """Start execution: load workflow, validate variables, run browser."""
        execution = self.db.get(WorkflowExecution, self.execution_id)
        if execution is None:
            return

        workflow = self.db.get(Workflow, execution.workflow_id)
        if workflow is None:
            self._update(
                status="failed",
                error_message="Workflow not found",
                completed_at=utc_now(),
            )
            return

        # Validate all variable placeholders are supplied
        missing: list[str] = []
        for step in workflow.steps:
            if step.action == "input" and step.value:
                missing.extend(unresolved_variables(step.value))
            if step.action == "navigate" and step.url:
                missing.extend(unresolved_variables(step.url))
        missing = sorted(set(missing))
        if missing:
            self._update(
                status="failed",
                error_message=f"Missing variable values: {', '.join(missing)}",
                completed_at=utc_now(),
            )
            return

        execution.total_steps = len(workflow.steps)
        self.db.add(execution)
        self.db.commit()

        self._update(status="running", current_step=0)
        await self._run_browser(workflow)

        # Update workflow last_executed_at
        if execution.status == "completed":
            wf = self.db.get(Workflow, execution.workflow_id)
            if wf:
                wf.last_executed_at = utc_now()
                self.db.add(wf)
                self.db.commit()


_executions: dict[int, WorkflowExecutionService] = {}


async def start_execution(
    execution_id: int, variables: dict[str, str]
) -> WorkflowExecutionService:
    """Create and start a workflow execution in the background."""
    service = WorkflowExecutionService(execution_id, variables)
    _executions[execution_id] = service
    asyncio.create_task(service.run())
    return service


def get_execution_service(execution_id: int) -> WorkflowExecutionService | None:
    return _executions.get(execution_id)


def cancel_execution(execution_id: int) -> bool:
    service = _executions.get(execution_id)
    if service is None:
        return False
    service._mark_cancelled()
    return True


def stop_all_executions() -> None:
    for service in list(_executions.values()):
        service._mark_cancelled()
