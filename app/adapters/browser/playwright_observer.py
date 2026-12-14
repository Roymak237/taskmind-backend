"""Playwright browser observer for teaching sessions."""

import asyncio
import logging
import uuid
from datetime import datetime, timezone
from typing import Any
from playwright.async_api import Browser, BrowserContext, Page, async_playwright

from app.database import SessionLocal
from app.models.teaching import RecordedEvent, TeachingSession
from app.schemas.events import ActionType, ApplicationContext, NormalizedWorkflowEvent, Platform

logger = logging.getLogger(__name__)


class PlaywrightObserver:
    """Observes browser interactions and converts to normalized events."""

    def __init__(self, session_id: str, target_url: str, db_session):
        self.session_id = session_id
        self.target_url = target_url
        self.db = db_session
        self.browser: Browser | None = None
        self.context: BrowserContext | None = None
        self.page: Page | None = None
        self._playwright = None
        self._event_task: asyncio.Task | None = None
        self._running = False
        self._sequence = 0
        self._seen_event_ids = set()

    async def start(self) -> None:
        """Start the browser observer."""
        if self._running:
            return

        self._running = True
        self._playwright = await async_playwright().start()
        self.browser = await self._playwright.chromium.launch(headless=False)
        self.context = await self.browser.new_context(
            viewport={"width": 1280, "height": 720},
            record_video_dir=None,
        )
        self.page = await self.context.new_page()

        # Inject event capture script
        await self._inject_capture_script()

        # Navigate to target URL
        await self.page.goto(self.target_url, wait_until="domcontentloaded", timeout=30000)

        # Start event processing loop
        self._event_task = asyncio.create_task(self._process_events())

        logger.info(f"Observer started for session {self.session_id}")

    async def stop(self) -> None:
        """Stop the browser observer."""
        self._running = False
        if self._event_task:
            self._event_task.cancel()
            try:
                await self._event_task
            except asyncio.CancelledError:
                pass
            except Exception:
                logger.exception("Browser event collector stopped with an error for %s", self.session_id)
        try:
            if self.page:
                try:
                    await self._drain_events()
                except Exception:
                    logger.exception("Could not flush final browser events for %s", self.session_id)
                await self.page.close()
            if self.context:
                await self.context.close()
            if self.browser:
                await self.browser.close()
        except Exception:
            logger.exception("Error while closing browser observer for %s", self.session_id)
        finally:
            if self._playwright:
                await self._playwright.stop()
            self.db.close()
        logger.info(f"Observer stopped for session {self.session_id}")

    async def set_paused(self, paused: bool) -> None:
        if self.page and self._running:
            await self.page.evaluate("paused => { window.__taskmind_capture = !paused; }", paused)

    async def _inject_capture_script(self) -> None:
        """Inject JavaScript to capture user interactions."""
        script = """
        (() => {
            window.__taskmind_events = [];
            window.__taskmind_capture = true;

            function getSelector(element) {
                // Try to get accessible name first
                const label = element.getAttribute('aria-label') ||
                              element.getAttribute('aria-labelledby') ||
                              (element.tagName === 'INPUT' && element.labels?.[0]?.textContent) ||
                              element.getAttribute('title') ||
                              element.textContent?.trim().slice(0, 50) ||
                              element.tagName.toLowerCase();

                // Try role
                const role = element.getAttribute('role') ||
                             (element.tagName === 'A' ? 'link' :
                              element.tagName === 'BUTTON' ? 'button' :
                              element.tagName === 'INPUT' ? 'textbox' :
                              element.tagName === 'SELECT' ? 'combobox' :
                              element.tagName === 'TEXTAREA' ? 'textbox' : null);

                return { label, role };
            }

            function createEventId() {
                if (window.crypto && typeof window.crypto.randomUUID === 'function') {
                    return window.crypto.randomUUID();
                }
                return 'xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx'.replace(/[xy]/g, (char) => {
                    const random = Math.floor(Math.random() * 16);
                    return (char === 'x' ? random : (random & 0x3) | 0x8).toString(16);
                });
            }

            function captureEvent(type, element, extra = {}) {
                if (!window.__taskmind_capture) return;

                const { label, role } = getSelector(element);
                const event = {
                    event_id: createEventId(),
                    sequence: window.__taskmind_events.length + 1,
                    timestamp: new Date().toISOString(),
                    event_type: type,
                    application_context: {
                        platform: 'windows',
                        name: document.title || 'Unknown',
                        page_url: window.location.href,
                    },
                    target: { role, name: label },
                    input: { kind: 'none', value: null },
                    capture_capabilities: ['accessible_name'],
                    ...extra,
                };
                window.__taskmind_events.push(event);

                // Send to Flutter via postMessage
                if (window.flutter_inappwebview) {
                    window.flutter_inappwebview.callHandler('onEventCaptured', event);
                }
            }

            // Click capture
            document.addEventListener('click', (e) => {
                captureEvent('click', e.target);
            }, true);

            // Input capture
            document.addEventListener('change', (e) => {
                const target = e.target;
                if (target.tagName === 'INPUT' || target.tagName === 'TEXTAREA' || target.tagName === 'SELECT') {
            const sensitive = target.type === 'password' ||
                /password|secret|token|credit.?card|card|cc-|cvv|cvc|ssn/i.test(
                    [target.name, target.id, target.autocomplete].join(' '));
                    captureEvent('input', target, {
                        input: {
                    kind: sensitive ? 'password' : 'text',
                    value: sensitive ? null : target.value,
                    redacted: sensitive,
                        },
                    });
                }
            }, true);

            // Navigation capture
            let lastUrl = window.location.href;
            const originalPushState = history.pushState;
            const originalReplaceState = history.replaceState;
            history.pushState = function(...args) {
                originalPushState.apply(this, args);
                setTimeout(() => {
                    if (window.location.href !== lastUrl) {
                        captureEvent('navigation', document.body, {
                            application_context: {
                                platform: 'windows',
                                name: document.title || 'Unknown',
                                page_url: window.location.href,
                            },
                        });
                        lastUrl = window.location.href;
                    }
                }, 0);
            };
            history.replaceState = function(...args) {
                originalReplaceState.apply(this, args);
                setTimeout(() => {
                    if (window.location.href !== lastUrl) {
                        captureEvent('navigation', document.body, {
                            application_context: {
                                platform: 'windows',
                                name: document.title || 'Unknown',
                                page_url: window.location.href,
                            },
                        });
                        lastUrl = window.location.href;
                    }
                }, 0);
            };
            window.addEventListener('popstate', () => {
                if (window.location.href !== lastUrl) {
                    captureEvent('navigation', document.body, {
                        application_context: {
                            platform: 'windows',
                            name: document.title || 'Unknown',
                            page_url: window.location.href,
                        },
                    });
                    lastUrl = window.location.href;
                }
            });

            // Scroll capture
            let scrollTimeout;
            window.addEventListener('scroll', () => {
                clearTimeout(scrollTimeout);
                scrollTimeout = setTimeout(() => {
                    captureEvent('scroll', document.body);
                }, 150);
            }, { passive: true });

            console.log('TaskMind observer injected');
        })();
        """
        await self.page.add_init_script(script)

    async def _process_events(self) -> None:
        """Process captured events from the page."""
        while self._running:
            try:
                await self._drain_events()
            except Exception as e:
                logger.error(f"Error processing events: {e}")
            await asyncio.sleep(0.5)

    async def _drain_events(self) -> None:
        if not self.page:
            return
        events = await self.page.evaluate("() => { const e = window.__taskmind_events || []; window.__taskmind_events = []; return e; }")
        for event in events:
            await self._save_event(event)

    async def _save_event(self, event: dict[str, Any]) -> None:
        """Save event to database."""
        event_id = event.get("event_id") or str(uuid.uuid4())
        if event_id in self._seen_event_ids:
            return
        self._seen_event_ids.add(event_id)

        self._sequence = max(self._sequence, max((item.sequence for item in self.db.query(RecordedEvent).filter_by(session_id=self.session_id)), default=0)) + 1

        # Create normalized event
        normalized = NormalizedWorkflowEvent(
            action_type=ActionType(event.get("event_type", "click")),
            target=event.get("target", {}).get("name"),
            target_role=event.get("target", {}).get("role"),
            target_label=event.get("target", {}).get("name"),
            application_context=ApplicationContext(
                platform=Platform.WINDOWS,
                application_name=event.get("application_context", {}).get("name"),
                page_url=event.get("application_context", {}).get("page_url"),
            ),
            input_value=event.get("input", {}).get("value"),
            timestamp=datetime.fromisoformat(event["timestamp"].replace("Z", "+00:00")),
            confidence=1.0,
        )

        # Save to database
        recorded = RecordedEvent(
            id=event_id,
            session_id=self.session_id,
            sequence=self._sequence,
            timestamp=normalized.timestamp,
            event_type=normalized.action_type.value,
            application_context=normalized.application_context.model_dump(mode="json"),
            target={"role": normalized.target_role, "name": normalized.target},
            input_data=event.get("input", {"kind": "none", "value": None}),
            screenshot_ref=None,
            capture_capabilities=event.get("capture_capabilities", ["accessible_name"]),
        )
        self.db.add(recorded)
        self.db.commit()


_observers: dict[str, PlaywrightObserver] = {}


async def start_observer(session_id: str, target_url: str) -> PlaywrightObserver:
    """Start a new observer for a teaching session."""
    if session_id in _observers:
        raise ValueError("An observer is already running for this session")
    db = SessionLocal()
    session = db.get(TeachingSession, session_id)
    if not session:
        db.close()
        raise ValueError(f"Session {session_id} not found")
    if session.status != "recording":
        db.close()
        raise ValueError(f"Session {session_id} is not recording")

    observer = PlaywrightObserver(session_id, target_url, db)
    try:
        await observer.start()
    except Exception:
        await observer.stop()
        raise
    _observers[session_id] = observer
    return observer


async def pause_observer(session_id: str, paused: bool) -> None:
    observer = _observers.get(session_id)
    if observer and observer.page and observer._running:
        await observer.set_paused(paused)


async def stop_observer(session_id: str) -> None:
    observer = _observers.pop(session_id, None)
    if observer:
        await observer.stop()


async def stop_all_observers() -> None:
    for session_id in list(_observers):
        await stop_observer(session_id)
