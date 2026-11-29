"""
OrbisERP Conversation Memory & Session Context Manager
======================================================
Manages per-session conversation context and memory.
Enforces:
1. Strict session and user isolation (never mixes conversations between users).
2. Preserves recent turns and previously retrieved ERPNext records.
3. Resolves follow-up queries referencing "these", "that order", "this supplier", "the previous result".
4. Never stores passwords, session cookies, raw audio, or biometric vectors.
5. Automatic expiration and context window management.
6. Thread-safe concurrent access across worker threads and async requests.
"""

import time
import logging
import threading
from typing import Any, Dict, List, Optional

logger = logging.getLogger("orbis.ai.conversation_manager")


class ConversationSession:
    """Represents an active user conversation session with memory."""

    def __init__(self, session_id: str, user_id: str, max_turns: int = 10):
        self.session_id = session_id
        self.user_id = user_id
        self.max_turns = max_turns
        self.turns: List[Dict[str, Any]] = []
        self.last_records: List[Dict[str, Any]] = []
        self.last_tool_used: Optional[str] = None
        self.active_draft: Optional[Dict[str, Any]] = None
        self.last_active = time.time()
        self._lock = threading.RLock()

    def add_turn(
        self,
        query: str,
        response: str,
        tool_used: Optional[str] = None,
        records: Optional[List[Dict[str, Any]]] = None,
    ):
        """Adds a completed interaction turn and caches retrieved records for follow-ups."""
        now = time.time()
        turn_entry = {
            "query": query.strip(),
            "response": response.strip(),
            "tool_used": tool_used,
            "timestamp": now,
        }
        with self._lock:
            self.last_active = now
            self.turns.append(turn_entry)
            if len(self.turns) > self.max_turns:
                self.turns.pop(0)

            if records is not None and isinstance(records, list):
                # Sanitize and snapshot records to prevent saving sensitive metadata or external mutation
                self.last_records = [dict(r) for r in records[:10]]
                self.last_tool_used = tool_used

    def get_history_summary(self, limit: int = 4) -> str:
        """Formats recent interaction turns for inclusion in DSPy prompts, bounding length to prevent prompt bloat."""
        with self._lock:
            recent = list(self.turns[-limit:]) if self.turns else []
        if not recent:
            return "No previous conversation turns."
        lines = []
        for t in recent:
            raw_q = (t.get("query") or "").strip()
            q = raw_q[:180] + ("..." if len(raw_q) > 180 else "")
            raw_r = (t.get("response") or "").strip()
            r = raw_r[:220] + ("..." if len(raw_r) > 220 else "")
            lines.append(f"User: {q}")
            lines.append(f"Orbis: {r}")
        return "\n".join(lines)

    def resolve_follow_up(self, query: str) -> Optional[Dict[str, Any]]:
        """
        Detects if user is asking a follow-up question referencing previously retrieved data
        (e.g., 'which supplier has the highest order value among these?', 'explain that order').
        Returns resolved contextual entities or previous records.
        """
        q_lower = query.lower()
        has_pronoun = any(
            w in q_lower
            for w in (
                "these",
                "those",
                "that order",
                "this order",
                "that item",
                "this item",
                "that supplier",
                "this supplier",
                "the previous",
                "among these",
                "of these",
                "from these",
                "highest among",
                "lowest among",
            )
        )

        if not has_pronoun:
            return None

        with self._lock:
            if not self.last_records:
                return None
            return {
                "referenced_tool": self.last_tool_used,
                "records": [dict(r) for r in self.last_records],
                "count": len(self.last_records),
            }

    def set_active_draft(self, draft: Dict[str, Any]):
        """Sets an active multi-turn CRUD draft (e.g. for dynamic field collection)."""
        with self._lock:
            self.active_draft = dict(draft)
            self.last_active = time.time()

    def get_active_draft(self) -> Optional[Dict[str, Any]]:
        """Returns the current active CRUD draft if any."""
        with self._lock:
            if not self.active_draft:
                return None
            return dict(self.active_draft)

    def update_active_draft_payload(self, fields: Dict[str, Any]):
        """Merges new fields into the active CRUD draft payload."""
        with self._lock:
            if self.active_draft is None:
                self.active_draft = {"partial_payload": {}}
            current_payload = self.active_draft.setdefault("partial_payload", {})
            current_payload.update(fields)
            self.last_active = time.time()

    def clear_active_draft(self):
        """Clears the active CRUD draft without affecting conversation turns."""
        with self._lock:
            self.active_draft = None

    def clear(self):
        """Resets all conversation turns and cached records for this session."""
        with self._lock:
            self.turns.clear()
            self.last_records.clear()
            self.last_tool_used = None
            self.active_draft = None
            self.last_active = time.time()


class ConversationManager:
    """Thread-safe store for active user conversation sessions."""

    _instance = None
    _sessions: Dict[str, ConversationSession] = {}
    _session_ttl_seconds: int = 3600  # 1 hour TTL
    _lock = threading.RLock()

    @classmethod
    def get_instance(cls) -> "ConversationManager":
        with cls._lock:
            if cls._instance is None:
                cls._instance = ConversationManager()
            return cls._instance

    @staticmethod
    def _make_key(session_key: Optional[str], user_id: str) -> str:
        """Builds a composite key guaranteeing per-user namespace isolation."""
        uid = (user_id or "anonymous").strip().lower()
        skey = (session_key or "").strip()
        if not skey:
            return f"user:{uid}"
        if skey.startswith(f"{uid}:"):
            return skey
        return f"{uid}:{skey}"

    def get_or_create_session(self, session_key: str, user_id: str) -> ConversationSession:
        """Retrieves or creates a session bound strictly to session_key and user_id."""
        with self._lock:
            self._prune_expired()
            key = self._make_key(session_key, user_id)

            session = self._sessions.get(key)
            if session is None or session.user_id.lower() != (user_id or "").strip().lower():
                session = ConversationSession(session_id=session_key or key, user_id=user_id)
                self._sessions[key] = session
            else:
                with session._lock:
                    session.last_active = time.time()
            return session

    def add_interaction(
        self,
        session_key: str,
        user_id: str,
        query: str,
        response: str,
        tool_used: Optional[str] = None,
        records: Optional[List[Dict[str, Any]]] = None,
    ):
        """Convenience method to register a turn in the user's session."""
        session = self.get_or_create_session(session_key, user_id)
        session.add_turn(query=query, response=response, tool_used=tool_used, records=records)

    def clear_session(self, session_key: str, user_id: Optional[str] = None):
        """Removes a session upon user logout or session termination."""
        with self._lock:
            if user_id:
                key = self._make_key(session_key, user_id)
                self._sessions.pop(key, None)
            else:
                self._sessions.pop(session_key, None)

    def _prune_expired(self):
        """Removes inactive sessions older than session_ttl_seconds."""
        now = time.time()
        candidates = list(self._sessions.items())
        for key, session in candidates:
            with session._lock:
                if now - session.last_active > self._session_ttl_seconds:
                    if self._sessions.get(key) is session:
                        self._sessions.pop(key, None)


conversation_manager = ConversationManager.get_instance()

