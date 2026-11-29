"""
OrbisERP Per-Session Request Isolation Coordinator
===================================================
Coordinates concurrent command-processing requests per authenticated user and session.
Prevents overlapping reasoning execution and race conditions on conversation history
by fast-rejecting duplicate concurrent requests with HTTP 409.

Ensures:
1. Strict per-user and per-session isolation without global locks.
2. Independent concurrent execution across different users and different sessions.
3. Fast-reject duplicate requests without queuing.
4. Active workers NEVER evicted by elapsed time / TTL.
5. Non-premature lock release on client disconnect/abort while background thread computes.
6. Safe pre-start abort: if request cancelled before worker runs, worker does not execute.
7. Safe cleanup of confirmed completed sessions preventing memory leaks.
"""

import time
import logging
import threading
import uuid
from typing import Any, Callable, Dict, Optional
from fastapi.concurrency import run_in_threadpool

logger = logging.getLogger("orbis.ai.session_coordinator")


class SessionBusyError(Exception):
    """Raised when an operation cannot be acquired because the session is already active."""
    pass


class SessionEntry:
    """Tracks the state and synchronization primitives for an active request."""

    def __init__(self, token: str, start_time: float):
        self.token = token
        self.start_time = start_time
        self.lock = threading.Lock()
        self.started = False
        self.aborted = False
        self.started_event = threading.Event()
        self.done_event = threading.Event()
        self.worker_thread: Optional[threading.Thread] = None

    @property
    def is_completed(self) -> bool:
        """Returns True only when the worker has finished execution."""
        return self.done_event.is_set()

    @property
    def is_running(self) -> bool:
        """Returns True if the worker is currently executing in a background thread."""
        return self.started_event.is_set() and not self.done_event.is_set()


class SessionRequestCoordinator:
    """
    Coordinates per-session request execution.
    Maintains active busy status mapped by canonical composite key: {user_id}:{session_id}.
    """

    def __init__(self, ttl_seconds: float = 300.0):
        self._active_sessions: Dict[str, SessionEntry] = {}  # key -> SessionEntry
        self._lock = threading.Lock()
        self._ttl_seconds = ttl_seconds

    @staticmethod
    def make_key(session_id: Optional[str], user_id: str) -> str:
        """
        Builds canonical composite key matching ConversationManager's namespace isolation.
        Format: {user_id}:{session_id} or user:{user_id} if session_id is empty.
        """
        uid = (user_id or "anonymous").strip().lower()
        skey = (session_id or "").strip()
        if not skey:
            return f"user:{uid}"
        if skey.startswith(f"{uid}:"):
            return skey
        return f"{uid}:{skey}"

    def try_acquire(self, session_id: Optional[str], user_id: str) -> Optional[str]:
        """
        Attempts to acquire busy lock for user/session without waiting.
        Returns a unique token string if acquired, or None if already busy.
        """
        key = self.make_key(session_id, user_id)
        token = uuid.uuid4().hex
        now = time.time()
        with self._lock:
            self._prune_stale_locked(now)
            if key in self._active_sessions:
                logger.warning(
                    "Session '%s' for user '%s' is already busy; rejecting duplicate request.",
                    session_id,
                    user_id,
                )
                return None
            self._active_sessions[key] = SessionEntry(token, now)
            return token

    def release(self, session_id: Optional[str], user_id: str, token: Optional[str] = None) -> bool:
        """
        Releases the session lock if the provided token matches the active token.
        Returns True if released, False if key not found or token mismatch.
        """
        key = self.make_key(session_id, user_id)
        with self._lock:
            entry = self._active_sessions.get(key)
            if entry is None:
                return False
            if not token or entry.token != token:
                logger.warning(
                    "Token mismatch or missing token releasing session '%s'; expected %s, got %s",
                    key,
                    entry.token,
                    token,
                )
                return False
            entry.done_event.set()
            del self._active_sessions[key]
            return True

    def force_release(self, session_id: Optional[str], user_id: str) -> bool:
        """Testing/administrative override: unconditionally marks completed and clears lock."""
        key = self.make_key(session_id, user_id)
        with self._lock:
            entry = self._active_sessions.pop(key, None)
            if entry is not None:
                entry.done_event.set()
                return True
            return False

    def is_busy(self, session_id: Optional[str], user_id: str) -> bool:
        """Checks if a session is currently processing a command."""
        key = self.make_key(session_id, user_id)
        now = time.time()
        with self._lock:
            self._prune_stale_locked(now)
            return key in self._active_sessions

    def active_count(self) -> int:
        """Returns the number of active sessions currently being coordinated."""
        now = time.time()
        with self._lock:
            self._prune_stale_locked(now)
            return len(self._active_sessions)

    def reset(self) -> None:
        """Clears all active session locks (for test teardown)."""
        with self._lock:
            for entry in self._active_sessions.values():
                entry.done_event.set()
            self._active_sessions.clear()

    def _prune_stale_locked(self, now: float) -> None:
        """
        Removes confirmed completed session entries older than ttl_seconds.
        CRITICAL SAFETY RULE:
        An active worker's guard must NEVER expire based only on elapsed time.
        Entries are only pruned if entry.done_event.is_set() is True, and the entry
        still matches the exact token. Active or running workers are retained indefinitely.
        """
        stale_keys = []
        for k, entry in list(self._active_sessions.items()):
            # Only prune if confirmed completed AND expired beyond TTL
            if entry.done_event.is_set() and (now - entry.start_time > self._ttl_seconds):
                stale_keys.append((k, entry.token))

        for k, token in stale_keys:
            current_entry = self._active_sessions.get(k)
            if current_entry is not None and current_entry.token == token:
                logger.info("Pruning completed stale session entry for '%s'", k)
                self._active_sessions.pop(k, None)

    async def run_in_threadpool_acquired(
        self,
        session_id: Optional[str],
        user_id: str,
        token: str,
        func: Callable[..., Any],
        /,
        *args: Any,
        **kwargs: Any,
    ) -> Any:
        """
        Runs synchronous func in FastAPI's threadpool while holding the session lock.
        Releases the lock when the worker thread completes.

        Cancellation handling:
        Uses an atomic per-entry lock to guarantee that worker-startup and cancellation
        never interleave:
        1. If cancelled BEFORE worker startup wins the lock:
           Entry is marked aborted atomically, the guard is released, and the worker aborts
           immediately without executing func.
        2. If worker startup wins the lock:
           Entry is marked started atomically. Any subsequent cancellation CANNOT release the guard.
           The worker thread executes func to completion and releases in its own finally: block.
        """
        key = self.make_key(session_id, user_id)
        with self._lock:
            entry = self._active_sessions.get(key)
            if entry is None or entry.token != token:
                raise SessionBusyError(f"Session '{key}' is not acquired with the specified token.")

        def _worker():
            entry.worker_thread = threading.current_thread()
            with entry.lock:
                if entry.aborted:
                    # Cancellation won the race before startup!
                    # Async handler already marked aborted and released guard.
                    # Abort immediately without executing func.
                    return None
                entry.started = True
                entry.started_event.set()

            # Execute reasoning strictly outside entry.lock
            try:
                return func(*args, **kwargs)
            finally:
                with entry.lock:
                    entry.done_event.set()
                self.release(session_id, user_id, token=token)

        try:
            return await run_in_threadpool(_worker)
        except BaseException:
            should_release = False
            with entry.lock:
                if not entry.started:
                    # Cancellation won the race!
                    entry.aborted = True
                    entry.done_event.set()
                    should_release = True
                else:
                    # Worker startup won the race!
                    # The worker is executing or about to execute func.
                    # Do NOT release the guard; worker's finally: block will release it.
                    should_release = False

            if should_release:
                self.release(session_id, user_id, token=token)
            raise


session_coordinator = SessionRequestCoordinator()
