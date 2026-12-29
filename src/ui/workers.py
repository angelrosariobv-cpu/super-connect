"""QThread bridges that run asyncio coroutines away from the UI thread."""

from __future__ import annotations

import asyncio
import threading
import traceback
from typing import Any, Awaitable, Callable

from PyQt6.QtCore import QThread, pyqtSignal

from src.core.bluetooth_manager import BluetoothManager
from src.core.models import (
    ConnectionStatus,
    ControllerProfile,
    DisconnectOutcome,
    DiscoveredDevice,
    ReconnectOutcome,
)


class AsyncWorker(QThread):
    """Run one coroutine on a dedicated event loop and report through signals.

    Emits exactly one of ``succeeded``, ``failed`` or ``cancelled`` before the
    thread finishes. ``cancel()`` is thread-safe and cancels the running task.
    """

    succeeded = pyqtSignal(object)
    failed = pyqtSignal(str, str)
    cancelled = pyqtSignal()

    def __init__(
        self,
        coro_factory: Callable[[], Awaitable[Any]],
        parent: Any = None,
    ) -> None:
        super().__init__(parent)
        self._coro_factory = coro_factory
        self._lock = threading.Lock()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._task: asyncio.Task[Any] | None = None
        self._cancel_requested = False

    def run(self) -> None:  # noqa: D401 - QThread API
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        with self._lock:
            self._loop = loop
            already_cancelled = self._cancel_requested
        if already_cancelled:
            loop.close()
            with self._lock:
                self._loop = None
            self.cancelled.emit()
            return

        task: asyncio.Task[Any] | None = None
        try:
            task = loop.create_task(self._coro_factory())
            with self._lock:
                self._task = task
                should_cancel = self._cancel_requested
            if should_cancel:
                loop.call_soon_threadsafe(task.cancel)
            result = loop.run_until_complete(task)
        except asyncio.CancelledError:
            self.cancelled.emit()
        except Exception as exc:  # defensive boundary: never let a worker die silently
            message = str(exc).strip() or f"Error inesperado ({type(exc).__name__})."
            self.failed.emit(message, traceback.format_exc())
        else:
            self.succeeded.emit(result)
        finally:
            with self._lock:
                self._loop = None
                self._task = None
            try:
                pending = [item for item in asyncio.all_tasks(loop) if not item.done()]
                for item in pending:
                    item.cancel()
                if pending:
                    loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
            except Exception:
                pass
            try:
                loop.close()
            except Exception:
                pass

    def cancel(self) -> None:
        """Request cooperative cancellation. Safe to call from the UI thread."""

        with self._lock:
            self._cancel_requested = True
            loop = self._loop
            task = self._task
        if loop is not None and task is not None:
            try:
                loop.call_soon_threadsafe(task.cancel)
            except RuntimeError:
                # The loop already finished between the check and the call.
                pass


class ReconnectWorker(AsyncWorker):
    """Runs :meth:`BluetoothManager.reconnect` and streams progress snapshots."""

    progress = pyqtSignal(object)

    def __init__(
        self,
        manager: BluetoothManager,
        profile: ControllerProfile,
        *,
        clean_only: bool = False,
    ) -> None:
        self._manager = manager
        self._profile = profile
        self._clean_only = clean_only
        super().__init__(self._run_operation)

    async def _run_operation(self) -> ReconnectOutcome:
        return await self._manager.reconnect(
            self._profile,
            on_progress=self._on_progress,
            clean_only=self._clean_only,
        )

    def _on_progress(self, status: ConnectionStatus) -> None:
        self.progress.emit(status)


class DisconnectWorker(AsyncWorker):
    """Runs the Win32 ACL disconnect in a worker thread and streams progress."""

    progress = pyqtSignal(object)

    def __init__(self, manager: BluetoothManager, profile: ControllerProfile) -> None:
        self._manager = manager
        self._profile = profile
        super().__init__(self._run_operation)

    async def _run_operation(self) -> DisconnectOutcome:
        return await self._manager.power_off(self._profile, on_progress=self._on_progress)

    def _on_progress(self, status: ConnectionStatus) -> None:
        self.progress.emit(status)


class ScanWorker(AsyncWorker):
    """Streams devices while :meth:`BluetoothManager.scan_pairing` is running."""

    discovered = pyqtSignal(object)

    def __init__(self, manager: BluetoothManager, duration: float = 12.0) -> None:
        self._manager = manager
        self._duration = duration
        super().__init__(self._run_scan)

    async def _run_scan(self) -> list[DiscoveredDevice]:
        return await self._manager.scan_pairing(
            duration=self._duration,
            on_device=self._on_device,
        )

    def _on_device(self, device: DiscoveredDevice) -> None:
        self.discovered.emit(device)
