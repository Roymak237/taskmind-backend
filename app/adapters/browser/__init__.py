"""Playwright browser adapter for teaching sessions."""

from app.adapters.browser.playwright_observer import (
    PlaywrightObserver,
    pause_observer,
    start_observer,
    stop_all_observers,
    stop_observer,
)

__all__ = ["PlaywrightObserver", "start_observer", "pause_observer", "stop_observer", "stop_all_observers"]
