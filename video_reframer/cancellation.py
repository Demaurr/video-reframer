"""Cooperative cancellation for long-running crop jobs."""

import threading
from collections.abc import Callable


class CancelToken:
    """Thread-safe flag that lets one thread stop work running in another.

    Pass the same token to ``VideoCropper.crop`` or ``crop_many`` and call
    :meth:`cancel` from any thread (or a signal handler). FFmpeg is stopped
    promptly, the partial output is removed and ``OperationCancelledError`` is
    raised. A token is single-use: once cancelled it stays cancelled.
    """

    def __init__(self) -> None:
        self._event = threading.Event()
        self._lock = threading.Lock()
        self._callbacks: list[Callable[[], None]] = []

    @property
    def cancelled(self) -> bool:
        return self._event.is_set()

    def cancel(self) -> None:
        with self._lock:
            if self._event.is_set():
                return
            self._event.set()
            callbacks = list(self._callbacks)
        for callback in callbacks:
            try:
                callback()
            except Exception:  # a failing hook must not block the others
                pass

    def wait(self, timeout: float | None = None) -> bool:
        return self._event.wait(timeout)

    def add_callback(self, callback: Callable[[], None]) -> None:
        """Run ``callback`` on cancel; immediately if already cancelled."""
        with self._lock:
            if not self._event.is_set():
                self._callbacks.append(callback)
                return
        callback()

    def remove_callback(self, callback: Callable[[], None]) -> None:
        with self._lock:
            try:
                self._callbacks.remove(callback)
            except ValueError:
                pass
