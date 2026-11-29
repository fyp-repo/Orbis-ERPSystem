"""
Unit Tests for Per-Session Request Coordinator (Batch D Targeted Corrections)
=============================================================================
Tests:
1. Same user + same session: second request is rejected while first is active.
2. Same user + different sessions: both can proceed independently.
3. Different users + same session ID: both can proceed independently.
4. Guard is released after successful completion.
5. Guard is released after an exception.
6. A rejected request does not release or interfere with the original request's guard.
7. Disconnect / cancellation after worker start preserves guard until worker completes.
8. Canonical key generation and case-normalization.
9. Active worker remains protected beyond TTL (never expires merely by elapsed time).
10. Confirmed completed entries can be safely pruned after TTL.
11. An old token cannot release a newer request's guard.
12. Atomic cancellation wins race: reasoning function is never executed.
13. Logout route boundary: clear_voice_session does NOT evict an active coordinator guard.
14. Deterministic race: worker startup wins race -> cancellation cannot release guard.
15. Invariant check: reasoning function executes ONLY while coordinator guard is actively held.
"""

import asyncio
import threading
import time
import unittest
from unittest.mock import MagicMock
from app.ai.session_coordinator import SessionRequestCoordinator, session_coordinator
from app.api.routes.voice import clear_voice_session


class TestSessionRequestCoordinator(unittest.IsolatedAsyncioTestCase):
    """Verifies per-session isolation, concurrency, exception safety, and cancellation."""

    def setUp(self):
        self.coordinator = SessionRequestCoordinator(ttl_seconds=300.0)
        session_coordinator.reset()

    def tearDown(self):
        self.coordinator.reset()
        session_coordinator.reset()

    def test_01_same_user_same_session_rejected_while_active(self):
        """Same user + same session: second request is rejected immediately while first is active."""
        user_id = "administrator"
        session_id = "sid_abc123"

        token1 = self.coordinator.try_acquire(session_id, user_id)
        self.assertIsNotNone(token1)
        self.assertTrue(self.coordinator.is_busy(session_id, user_id))

        # Second simultaneous attempt for the same user and session
        token2 = self.coordinator.try_acquire(session_id, user_id)
        self.assertIsNone(token2, "Second request on same session must be rejected")
        self.assertTrue(self.coordinator.is_busy(session_id, user_id))

    def test_02_same_user_different_sessions_independent(self):
        """Same user + different sessions: both can proceed independently."""
        user_id = "administrator"
        session_1 = "sid_browser_tab1"
        session_2 = "sid_browser_tab2"

        token1 = self.coordinator.try_acquire(session_1, user_id)
        token2 = self.coordinator.try_acquire(session_2, user_id)

        self.assertIsNotNone(token1)
        self.assertIsNotNone(token2)
        self.assertNotEqual(token1, token2)
        self.assertTrue(self.coordinator.is_busy(session_1, user_id))
        self.assertTrue(self.coordinator.is_busy(session_2, user_id))

    def test_03_different_users_same_session_independent(self):
        """Different users + same session ID: both can proceed independently."""
        session_id = "shared_terminal_session"
        user_a = "alice@example.com"
        user_b = "bob@example.com"

        token_a = self.coordinator.try_acquire(session_id, user_a)
        token_b = self.coordinator.try_acquire(session_id, user_b)

        self.assertIsNotNone(token_a)
        self.assertIsNotNone(token_b)
        self.assertNotEqual(token_a, token_b)
        self.assertTrue(self.coordinator.is_busy(session_id, user_a))
        self.assertTrue(self.coordinator.is_busy(session_id, user_b))

    async def test_04_guard_released_after_successful_completion(self):
        """Guard is released after successful completion of background reasoning."""
        user_id = "john"
        session_id = "sid_john_1"

        token = self.coordinator.try_acquire(session_id, user_id)
        self.assertIsNotNone(token)
        self.assertTrue(self.coordinator.is_busy(session_id, user_id))

        def dummy_reasoning(x, y):
            return x + y

        result = await self.coordinator.run_in_threadpool_acquired(
            session_id, user_id, token, dummy_reasoning, 10, 20
        )
        self.assertEqual(result, 30)
        self.assertFalse(self.coordinator.is_busy(session_id, user_id))

        # A subsequent request can now acquire the session
        subsequent_token = self.coordinator.try_acquire(session_id, user_id)
        self.assertIsNotNone(subsequent_token)

    async def test_05_guard_released_after_exception(self):
        """Guard is released cleanly after an exception in reasoning."""
        user_id = "sarah"
        session_id = "sid_sarah_1"

        token = self.coordinator.try_acquire(session_id, user_id)
        self.assertIsNotNone(token)

        def failing_reasoning():
            raise ValueError("ERPNext connection dropped")

        with self.assertRaises(ValueError):
            await self.coordinator.run_in_threadpool_acquired(
                session_id, user_id, token, failing_reasoning
            )

        # Ensure session is no longer busy after exception
        self.assertFalse(self.coordinator.is_busy(session_id, user_id))
        retry_token = self.coordinator.try_acquire(session_id, user_id)
        self.assertIsNotNone(retry_token, "Session must be re-acquirable after exception")

    def test_06_rejected_request_does_not_release_or_interfere_with_original(self):
        """A rejected request does not release or interfere with the original request's guard."""
        user_id = "mike"
        session_id = "sid_mike_1"

        original_token = self.coordinator.try_acquire(session_id, user_id)
        self.assertIsNotNone(original_token)

        # Second request rejected
        rejected_token = self.coordinator.try_acquire(session_id, user_id)
        self.assertIsNone(rejected_token)

        # Rejected attempt tries to call release (with None or dummy token)
        released_none = self.coordinator.release(session_id, user_id, token=None)
        self.assertFalse(released_none)
        released_dummy = self.coordinator.release(session_id, user_id, token="bogus_token")
        self.assertFalse(released_dummy)

        # Original session must STILL be busy
        self.assertTrue(self.coordinator.is_busy(session_id, user_id))

        # Only the original token releases it
        released_orig = self.coordinator.release(session_id, user_id, token=original_token)
        self.assertTrue(released_orig)
        self.assertFalse(self.coordinator.is_busy(session_id, user_id))

    async def test_07_disconnect_after_start_preserves_guard_until_worker_thread_completes(self):
        """Client disconnect / cancellation after worker start does NOT release guard while worker is computing."""
        user_id = "elena"
        session_id = "sid_elena_1"

        token = self.coordinator.try_acquire(session_id, user_id)
        self.assertIsNotNone(token)

        thread_started = threading.Event()
        thread_release_gate = threading.Event()

        def slow_worker():
            thread_started.set()
            thread_release_gate.wait(timeout=2.0)
            return "worker_finished"

        async def runner():
            return await self.coordinator.run_in_threadpool_acquired(
                session_id, user_id, token, slow_worker
            )

        task = asyncio.create_task(runner())

        # Wait until the worker thread actually starts
        while not thread_started.is_set():
            await asyncio.sleep(0.01)

        # Now simulate browser disconnect / AbortController.abort()
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass

        # The guard must STILL BE BUSY because slow_worker is still running!
        self.assertTrue(
            self.coordinator.is_busy(session_id, user_id),
            "Guard must NOT be released while worker thread is still computing",
        )

        # Release the worker thread
        thread_release_gate.set()

        # Give the thread a moment to complete its finally block
        for _ in range(50):
            if not self.coordinator.is_busy(session_id, user_id):
                break
            await asyncio.sleep(0.02)

        # Once worker completes, guard is finally released
        self.assertFalse(self.coordinator.is_busy(session_id, user_id))

    def test_08_canonical_key_generation(self):
        """Canonical keys normalize user IDs and preserve session isolation."""
        # Case normalization and whitespace
        key1 = self.coordinator.make_key("SID_123", " Administrator ")
        key2 = self.coordinator.make_key("SID_123", "administrator")
        self.assertEqual(key1, "administrator:SID_123")
        self.assertEqual(key1, key2)

        # Empty session_id falls back to user-scoped key
        key_empty = self.coordinator.make_key(None, "user_one")
        self.assertEqual(key_empty, "user:user_one")

        # Already composite key
        key_already = self.coordinator.make_key("user_one:custom_sid", "user_one")
        self.assertEqual(key_already, "user_one:custom_sid")

    def test_09_active_worker_remains_protected_beyond_ttl(self):
        """An active worker's guard must NEVER expire based only on elapsed time."""
        short_ttl_coord = SessionRequestCoordinator(ttl_seconds=0.05)
        user_id = "long_worker_user"
        session_id = "sid_long_worker"

        token = short_ttl_coord.try_acquire(session_id, user_id)
        self.assertIsNotNone(token)
        self.assertTrue(short_ttl_coord.is_busy(session_id, user_id))

        # Wait for duration exceeding TTL
        time.sleep(0.08)

        # Because the worker is active (done_event is NOT set), pruning must NOT evict it!
        self.assertTrue(
            short_ttl_coord.is_busy(session_id, user_id),
            "Active worker must remain protected beyond TTL",
        )

        # Attempting to acquire must still be fast-rejected
        duplicate_token = short_ttl_coord.try_acquire(session_id, user_id)
        self.assertIsNone(duplicate_token, "Active worker must not allow duplicate acquisition")

        # Only explicit release frees it
        released = short_ttl_coord.release(session_id, user_id, token=token)
        self.assertTrue(released)
        self.assertFalse(short_ttl_coord.is_busy(session_id, user_id))

    def test_10_completed_worker_can_be_safely_pruned(self):
        """A confirmed completed entry can be pruned safely after TTL."""
        short_ttl_coord = SessionRequestCoordinator(ttl_seconds=0.05)
        user_id = "completed_user"
        session_id = "sid_completed"

        token = short_ttl_coord.try_acquire(session_id, user_id)
        key = short_ttl_coord.make_key(session_id, user_id)

        # Simulate completion without deletion (e.g. retained for TTL cleanup)
        with short_ttl_coord._lock:
            entry = short_ttl_coord._active_sessions[key]
            with entry.lock:
                entry.done_event.set()

        # Wait for TTL expiry
        time.sleep(0.08)

        # Pruning should now clean up the completed entry
        self.assertFalse(short_ttl_coord.is_busy(session_id, user_id))
        new_token = short_ttl_coord.try_acquire(session_id, user_id)
        self.assertIsNotNone(new_token)

    def test_11_old_token_cannot_release_newer_request_guard(self):
        """An old token cannot release a newer request's guard."""
        user_id = "token_tester"
        session_id = "sid_token_1"

        token_old = self.coordinator.try_acquire(session_id, user_id)
        self.coordinator.release(session_id, user_id, token=token_old)

        # Request 2 acquires a new token
        token_new = self.coordinator.try_acquire(session_id, user_id)
        self.assertIsNotNone(token_new)
        self.assertNotEqual(token_old, token_new)

        # Stale request 1 attempts to release with token_old
        released_stale = self.coordinator.release(session_id, user_id, token=token_old)
        self.assertFalse(released_stale, "Old token must not release a newer token's session")

        # Session must still be busy with token_new
        self.assertTrue(self.coordinator.is_busy(session_id, user_id))

        # Proper release with token_new succeeds
        released_valid = self.coordinator.release(session_id, user_id, token=token_new)
        self.assertTrue(released_valid)
        self.assertFalse(self.coordinator.is_busy(session_id, user_id))

    async def test_12_atomic_cancellation_wins_race_never_executes_reasoning(self):
        """If cancellation atomically wins the race before worker startup, reasoning is never executed."""
        user_id = "atomic_abort_user"
        session_id = "sid_atomic_abort"

        token = self.coordinator.try_acquire(session_id, user_id)
        self.assertIsNotNone(token)

        key = self.coordinator.make_key(session_id, user_id)
        entry = self.coordinator._active_sessions[key]

        executed = threading.Event()

        def reasoning_task():
            executed.set()
            return "executed"

        # Atomically mark aborted before worker starts (simulating cancellation winning the race)
        with entry.lock:
            entry.aborted = True
            entry.done_event.set()

        # Run threadpool worker
        result = await self.coordinator.run_in_threadpool_acquired(
            session_id, user_id, token, reasoning_task
        )

        # Worker startup checked entry.aborted under entry.lock, saw it was aborted, and returned None!
        self.assertFalse(executed.is_set(), "Reasoning function MUST NEVER execute if cancellation won the race")
        self.assertIsNone(result)

    async def test_13_logout_does_not_evict_active_worker_guard(self):
        """Logging out must NOT force-release an active worker's coordinator guard."""
        user_id = "active_logout_user"
        session_id = "sid_active_logout"

        # Active worker acquires the session
        token = session_coordinator.try_acquire(session_id, user_id)
        self.assertIsNotNone(token)
        self.assertTrue(session_coordinator.is_busy(session_id, user_id))

        # Mock a request object for clear_voice_session
        mock_request = MagicMock()
        mock_request.cookies = {"sid": session_id}

        # Mock _verified_current_session inside clear_voice_session's module
        from unittest.mock import patch
        with patch("app.api.routes.voice._verified_current_session", return_value=(session_id, {"user": user_id})):
            with patch("app.api.routes.voice.speaker_verifier.clear_user_session"):
                response = await clear_voice_session(mock_request)
                self.assertEqual(response["status"], "cleared")

        # CRITICAL ASSERTION: The session must STILL be marked as busy in the coordinator!
        # Logout must not have force-released the in-flight worker's guard.
        self.assertTrue(
            session_coordinator.is_busy(session_id, user_id),
            "Coordinator guard must remain intact across user logout while worker is active",
        )

        # Releasing with valid token frees it
        session_coordinator.release(session_id, user_id, token=token)
        self.assertFalse(session_coordinator.is_busy(session_id, user_id))

    async def test_14_deterministic_race_worker_startup_wins(self):
        """Deterministic race: worker startup wins -> cancellation CANNOT release the guard."""
        user_id = "startup_wins_user"
        session_id = "sid_startup_wins"

        token = self.coordinator.try_acquire(session_id, user_id)
        self.assertIsNotNone(token)

        worker_started_barrier = threading.Event()
        worker_finish_barrier = threading.Event()
        reasoning_completed = threading.Event()

        def synchronous_reasoning():
            # Signal that worker startup has won and entered reasoning
            worker_started_barrier.set()
            # Wait for test to attempt cancellation
            worker_finish_barrier.wait(timeout=2.0)
            reasoning_completed.set()
            return "reasoning_done"

        async def worker_coroutine():
            return await self.coordinator.run_in_threadpool_acquired(
                session_id, user_id, token, synchronous_reasoning
            )

        task = asyncio.create_task(worker_coroutine())

        # Wait deterministically until the worker startup has acquired entry.lock and entered reasoning
        while not worker_started_barrier.is_set():
            await asyncio.sleep(0.01)

        # Cancel the async task while synchronous reasoning is in progress
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass

        # CRITICAL ASSERTION: Worker startup won! Cancellation must NOT release the guard!
        self.assertTrue(
            self.coordinator.is_busy(session_id, user_id),
            "Cancellation must NOT release guard when worker startup has won the race",
        )

        # Allow worker to finish
        worker_finish_barrier.set()

        # Wait for threadpool worker to finish its finally block
        for _ in range(50):
            if reasoning_completed.is_set() and not self.coordinator.is_busy(session_id, user_id):
                break
            await asyncio.sleep(0.02)

        self.assertTrue(reasoning_completed.is_set())
        self.assertFalse(self.coordinator.is_busy(session_id, user_id))

    async def test_15_invariant_reasoning_only_executes_with_active_guard(self):
        """Invariant: Reasoning can ONLY execute while coordinator guard is actively held with matching token."""
        user_id = "invariant_user"
        session_id = "sid_invariant"

        token = self.coordinator.try_acquire(session_id, user_id)
        self.assertIsNotNone(token)

        guard_active_during_execution = threading.Event()

        def reasoning_with_invariant_check():
            key = self.coordinator.make_key(session_id, user_id)
            with self.coordinator._lock:
                entry = self.coordinator._active_sessions.get(key)
                if entry is not None and entry.token == token and entry.is_running:
                    guard_active_during_execution.set()
            return "verified"

        result = await self.coordinator.run_in_threadpool_acquired(
            session_id, user_id, token, reasoning_with_invariant_check
        )
        self.assertEqual(result, "verified")
        self.assertTrue(guard_active_during_execution.is_set(), "Guard must be actively held during reasoning")
        self.assertFalse(self.coordinator.is_busy(session_id, user_id))

    async def test_16_run_in_threadpool_with_conflicting_kwargs(self):
        """Regression test for Batch F1: target func accepting session_id and user_id in kwargs must not conflict."""
        user_id = "test_user"
        session_id = "sid_test_123"

        token = self.coordinator.try_acquire(session_id, user_id)
        self.assertIsNotNone(token)

        def mock_process_query(query_text: str, authenticated_user: str, session_id: str = None):
            return {
                "query": query_text,
                "user": authenticated_user,
                "session_id": session_id,
            }

        # Invocation pattern matching /process and /text-query in voice.py:
        result = await self.coordinator.run_in_threadpool_acquired(
            session_id,
            user_id,
            token,
            mock_process_query,
            "Show inventory",
            user_id,
            session_id=session_id,
        )

        self.assertEqual(result["query"], "Show inventory")
        self.assertEqual(result["user"], user_id)
        self.assertEqual(result["session_id"], session_id)
        self.assertFalse(self.coordinator.is_busy(session_id, user_id))

        # Target function accepting both user_id and session_id as kwargs:
        token2 = self.coordinator.try_acquire(session_id, user_id)
        self.assertIsNotNone(token2)

        def mock_func_with_multiple_kwargs(query: str, user_id: str = None, session_id: str = None):
            return {"query": query, "user_id": user_id, "session_id": session_id}

        result2 = await self.coordinator.run_in_threadpool_acquired(
            session_id,
            user_id,
            token2,
            mock_func_with_multiple_kwargs,
            "Check stock",
            user_id=user_id,
            session_id=session_id,
        )
        self.assertEqual(result2["user_id"], user_id)
        self.assertEqual(result2["session_id"], session_id)
        self.assertFalse(self.coordinator.is_busy(session_id, user_id))


if __name__ == "__main__":
    unittest.main()
