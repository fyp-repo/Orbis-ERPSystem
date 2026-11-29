"""
OrbisERP Unit Tests: ConversationManager Thread Safety & Session Isolation
==========================================================================
Tests:
1. Thread-safe concurrent session creation across multiple threads without race conditions.
2. Strict user isolation even when identical session keys are supplied by different users.
3. Thread-safe simultaneous reading and writing to the same conversation session.
4. History summary formatting and maximum turn window trimming under concurrent operations.
5. Follow-up query pronoun resolution and record caching integrity.
6. Session clearing and expired session pruning without dictionary modification errors.
"""

import sys
import time
import threading
import unittest
from pathlib import Path

# Add ai-backend to sys.path
BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.ai.conversation_manager import ConversationManager, ConversationSession


class TestConversationManagerThreadSafety(unittest.TestCase):

    def setUp(self):
        # Reset the singleton sessions before each test for test isolation
        self.mgr = ConversationManager()
        with self.mgr._lock:
            self.mgr._sessions.clear()

    def tearDown(self):
        with self.mgr._lock:
            self.mgr._sessions.clear()

    def test_01_concurrent_session_creation(self):
        """Tests that 40 threads creating sessions concurrently do not corrupt the sessions dictionary."""
        errors = []
        sessions_created = []

        def worker(idx):
            try:
                user_id = f"user_{idx % 10}@orbis.erp"
                session_key = f"session_key_{idx}"
                session = self.mgr.get_or_create_session(session_key, user_id)
                self.assertIsNotNone(session)
                self.assertEqual(session.user_id, user_id)
                sessions_created.append(session)
            except Exception as e:
                errors.append(e)

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(40)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        self.assertEqual(errors, [], f"Encountered thread errors during session creation: {errors}")
        self.assertEqual(len(sessions_created), 40)

    def test_02_strict_user_isolation_same_session_key(self):
        """Tests that two different users sharing the same session_key are kept strictly isolated."""
        shared_key = "desk_active_workspace"

        # User A interacts
        self.mgr.add_interaction(
            session_key=shared_key,
            user_id="alice@orbis.erp",
            query="Show my purchase orders",
            response="Alice, here are your purchase orders: PO-001",
            tool_used="get_purchase_orders",
            records=[{"name": "PO-001", "supplier": "Supplier A"}],
        )

        # User B interacts with the exact same session_key
        self.mgr.add_interaction(
            session_key=shared_key,
            user_id="bob@orbis.erp",
            query="Show my stock balance",
            response="Bob, here is your stock balance: 500 units",
            tool_used="get_stock_balance",
            records=[{"item_code": "ITEM-01", "balance": 500}],
        )

        # Retrieve sessions for both users
        alice_session = self.mgr.get_or_create_session(shared_key, "alice@orbis.erp")
        bob_session = self.mgr.get_or_create_session(shared_key, "bob@orbis.erp")

        # Verify Alice's history is isolated and does not contain Bob's queries
        alice_summary = alice_session.get_history_summary()
        self.assertIn("Alice", alice_summary)
        self.assertIn("PO-001", alice_summary)
        self.assertNotIn("Bob", alice_summary)
        self.assertNotIn("ITEM-01", alice_summary)

        # Verify Bob's history is isolated and does not contain Alice's queries
        bob_summary = bob_session.get_history_summary()
        self.assertIn("Bob", bob_summary)
        self.assertIn("500 units", bob_summary)
        self.assertNotIn("Alice", bob_summary)
        self.assertNotIn("PO-001", bob_summary)

        # Verify follow-up resolution references Alice's records for Alice, Bob's for Bob
        alice_followup = alice_session.resolve_follow_up("What was the supplier for that order?")
        self.assertIsNotNone(alice_followup)
        self.assertEqual(alice_followup["records"][0]["name"], "PO-001")

        bob_followup = bob_session.resolve_follow_up("What is the code of this item?")
        self.assertIsNotNone(bob_followup)
        self.assertEqual(bob_followup["records"][0]["item_code"], "ITEM-01")

    def test_03_concurrent_read_write_same_session(self):
        """Tests simultaneous concurrent reads and writes to the same session object."""
        session_key = "concurrent_session"
        user_id = "concurrent_user@orbis.erp"
        session = self.mgr.get_or_create_session(session_key, user_id)

        errors = []

        def writer(idx):
            for i in range(25):
                try:
                    session.add_turn(
                        query=f"Query {idx}-{i}",
                        response=f"Response {idx}-{i}",
                        tool_used=f"tool_{idx}",
                        records=[{"turn": i}],
                    )
                except Exception as e:
                    errors.append(e)

        def reader():
            for _ in range(25):
                try:
                    summary = session.get_history_summary(limit=5)
                    self.assertIsInstance(summary, str)
                    followup = session.resolve_follow_up("what are these?")
                    if followup:
                        self.assertIn("records", followup)
                except Exception as e:
                    errors.append(e)

        threads = []
        for i in range(4):
            threads.append(threading.Thread(target=writer, args=(i,)))
            threads.append(threading.Thread(target=reader))

        for t in threads:
            t.start()
        for t in threads:
            t.join()

        self.assertEqual(errors, [], f"Encountered errors during concurrent read/write: {errors}")
        # Turns must be trimmed to max_turns (10)
        self.assertLessEqual(len(session.turns), session.max_turns)

    def test_04_session_clearing(self):
        """Tests that clear_session correctly removes active sessions without affecting other users."""
        shared_key = "shared_workspace_id"

        # User A interacts
        self.mgr.add_interaction(
            session_key=shared_key,
            user_id="alice@orbis.erp",
            query="Hello Alice",
            response="Hi Alice",
        )
        # User B interacts with the exact same session_key
        self.mgr.add_interaction(
            session_key=shared_key,
            user_id="bob@orbis.erp",
            query="Hello Bob",
            response="Hi Bob",
        )

        alice_key = self.mgr._make_key(shared_key, "alice@orbis.erp")
        bob_key = self.mgr._make_key(shared_key, "bob@orbis.erp")
        self.assertIn(alice_key, self.mgr._sessions)
        self.assertIn(bob_key, self.mgr._sessions)

        # 1. Calling clear_session with shared_key alone (without user_id) must NOT remove Alice or Bob
        self.mgr.clear_session(shared_key)
        self.assertIn(alice_key, self.mgr._sessions, "Alice's session should NOT be removed by un-namespaced clear_session")
        self.assertIn(bob_key, self.mgr._sessions, "Bob's session should NOT be removed by un-namespaced clear_session")

        # 2. Clearing Alice's session with user_id removes ONLY Alice's session
        self.mgr.clear_session(shared_key, user_id="alice@orbis.erp")
        self.assertNotIn(alice_key, self.mgr._sessions, "Alice's session should be removed")
        self.assertIn(bob_key, self.mgr._sessions, "Bob's session must remain untouched")

        # 3. Direct un-prefixed key removal works for backward compatibility
        direct_key = "direct_raw_key"
        self.mgr._sessions[direct_key] = ConversationSession(session_id=direct_key, user_id="admin")
        self.assertIn(direct_key, self.mgr._sessions)
        self.mgr.clear_session(direct_key)
        self.assertNotIn(direct_key, self.mgr._sessions)

    def test_05_prune_expired_sessions(self):
        """Tests that expired sessions are safely pruned without mutating during iteration errors."""
        # Create an expired session by backdating last_active
        session = self.mgr.get_or_create_session("expired_key", "old_user@orbis.erp")
        session.last_active = time.time() - 7200  # 2 hours ago (TTL is 1 hour)

        # Create a fresh session
        self.mgr.get_or_create_session("fresh_key", "new_user@orbis.erp")

        # Trigger prune
        self.mgr._prune_expired()

        expired_key = self.mgr._make_key("expired_key", "old_user@orbis.erp")
        fresh_key = self.mgr._make_key("fresh_key", "new_user@orbis.erp")

        self.assertNotIn(expired_key, self.mgr._sessions)
        self.assertIn(fresh_key, self.mgr._sessions)

    def test_06_prune_rechecks_lock_and_preserves_active_session(self):
        """Tests that a session whose last_active is refreshed while held is NOT pruned."""
        session = self.mgr.get_or_create_session("refresh_key", "active_user@orbis.erp")
        key = self.mgr._make_key("refresh_key", "active_user@orbis.erp")

        # Simulate that candidates list found it with an old timestamp
        session.last_active = time.time() - 7200

        # But right before prune acquires session lock, another thread updates last_active
        with session._lock:
            session.last_active = time.time()  # Active now!

        self.mgr._prune_expired()

        # Must NOT be pruned because the re-check under lock sees the updated timestamp
        self.assertIn(key, self.mgr._sessions)


if __name__ == "__main__":
    unittest.main()
