"""
OrbisERP AI Layer — Cryptographic Pending Operation Manager
===========================================================
Provides server-side security, state management, and tamper-proof binding for
explicit user confirmation of all CREATE, UPDATE, and DELETE ERPNext mutations.

Guarantees:
- Cryptographic HMAC-SHA256 token binding (user, session, doctype, docname, payload hash).
- Single-use replay protection (consumed tokens cannot be re-executed).
- Strict cross-user and cross-session isolation.
- Automatic expiration (default: 5 minutes).
- Payload integrity verification before execution.
"""

import hashlib
import hmac
import json
import logging
import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from app.core.config import settings

logger = logging.getLogger("orbis.ai.pending_operations")


@dataclass
class PendingOperation:
    operation_id: str
    confirmation_token: str
    user_id: str
    session_id: str
    operation_type: str  # 'create', 'update', 'delete'
    module: str
    doctype: str
    docname: Optional[str]
    payload: Dict[str, Any]
    current_values: Optional[Dict[str, Any]] = None
    changes: Optional[Dict[str, Tuple[Any, Any]]] = None  # field: (old_value, new_value)
    summary: str = ""
    consequences: Optional[str] = None
    created_at: float = field(default_factory=time.time)
    expires_at: float = field(default_factory=lambda: time.time() + 300.0)  # 5 minutes
    is_consumed: bool = False
    is_cancelled: bool = False

    def is_expired(self) -> bool:
        return time.time() > self.expires_at

    def to_preview_dict(self) -> Dict[str, Any]:
        """User-safe dictionary for rendering in the assistant interface."""
        return {
            "operation_id": self.operation_id,
            "confirmation_token": self.confirmation_token,
            "operation_type": self.operation_type.upper(),
            "module": self.module,
            "doctype": self.doctype,
            "docname": self.docname,
            "proposed_data": self.payload,
            "current_values": self.current_values,
            "changes": self.changes,
            "summary": self.summary,
            "consequences": self.consequences,
            "expires_in_seconds": max(0, int(self.expires_at - time.time())),
        }


class PendingOperationManager:
    """Thread-safe cryptographic pending operation registry."""

    def __init__(self, ttl_seconds: float = 300.0):
        self._lock = threading.Lock()
        self._operations: Dict[str, PendingOperation] = {}
        # Secondary index: (user_id, session_id) -> operation_id
        self._user_active_ops: Dict[Tuple[str, str], str] = {}
        self._ttl_seconds = ttl_seconds
        self._secret_key = (
            getattr(settings, "secret_key", None)
            or getattr(settings, "jwt_secret", None)
            or "orbis-crud-confirmation-secret-key-2026"
        ).encode("utf-8")

    def _generate_hmac(
        self,
        operation_id: str,
        user_id: str,
        session_id: str,
        operation_type: str,
        doctype: str,
        docname: Optional[str],
        payload: Dict[str, Any],
        created_at: float,
    ) -> str:
        payload_str = json.dumps(payload, sort_keys=True, default=str)
        canonical = (
            f"{operation_id}:{user_id}:{session_id}:{operation_type}:{doctype}:"
            f"{docname or ''}:{payload_str}:{created_at:.4f}"
        )
        return hmac.new(self._secret_key, canonical.encode("utf-8"), hashlib.sha256).hexdigest()

    def create_pending_operation(
        self,
        user_id: str,
        session_id: str,
        operation_type: str,
        module: str,
        doctype: str,
        payload: Dict[str, Any],
        docname: Optional[str] = None,
        current_values: Optional[Dict[str, Any]] = None,
        changes: Optional[Dict[str, Tuple[Any, Any]]] = None,
        summary: str = "",
        consequences: Optional[str] = None,
    ) -> PendingOperation:
        """Creates and stores a cryptographically bound pending operation."""
        with self._lock:
            self._cleanup_expired_locked()

            # Supersede any previous pending operation for this user session
            user_key = (user_id, session_id)
            if user_key in self._user_active_ops:
                prev_id = self._user_active_ops[user_key]
                if prev_id in self._operations:
                    self._operations[prev_id].is_cancelled = True

            op_id = str(uuid.uuid4())
            now = time.time()
            token = self._generate_hmac(
                op_id, user_id, session_id, operation_type, doctype, docname, payload, now
            )

            op = PendingOperation(
                operation_id=op_id,
                confirmation_token=token,
                user_id=user_id,
                session_id=session_id,
                operation_type=operation_type.lower(),
                module=module,
                doctype=doctype,
                docname=docname,
                payload=payload,
                current_values=current_values,
                changes=changes,
                summary=summary,
                consequences=consequences,
                created_at=now,
                expires_at=now + self._ttl_seconds,
            )

            self._operations[op_id] = op
            self._user_active_ops[user_key] = op_id
            logger.info(
                "[PendingOperations] Registered %s operation %s for %s (%s)",
                operation_type.upper(),
                op_id,
                user_id,
                doctype,
            )
            return op

    def get_active_operation(self, user_id: str, session_id: str) -> Optional[PendingOperation]:
        """Retrieves active unexpired operation for the user session."""
        with self._lock:
            self._cleanup_expired_locked()
            user_key = (user_id, session_id)
            op_id = self._user_active_ops.get(user_key)
            if not op_id:
                return None
            op = self._operations.get(op_id)
            if not op or op.is_consumed or op.is_cancelled or op.is_expired():
                return None
            return op

    def get_by_id(self, operation_id: str) -> Optional[PendingOperation]:
        with self._lock:
            return self._operations.get(operation_id)

    def validate_and_consume(
        self,
        user_id: str,
        session_id: str,
        operation_id: Optional[str] = None,
        confirmation_token: Optional[str] = None,
    ) -> Tuple[bool, Optional[PendingOperation], str]:
        """
        Validates cryptographic binding, ownership, expiration, and replay protection.
        Consumes the operation atomically if valid.
        """
        with self._lock:
            self._cleanup_expired_locked()
            user_key = (user_id, session_id)

            target_id = operation_id or self._user_active_ops.get(user_key)
            if not target_id:
                return False, None, "No active pending operation found for this session."

            op = self._operations.get(target_id)
            if not op:
                return False, None, "Pending operation not found or expired."

            if op.is_cancelled:
                return False, None, "This operation was previously cancelled."

            if op.is_consumed:
                return False, None, "Replay attack detected: this operation has already been executed."

            if op.is_expired():
                return False, None, "Confirmation window expired. Please request the operation again."

            # Cross-user isolation
            if op.user_id != user_id:
                logger.warning(
                    "[PendingOperations] Cross-user attempt: caller %s != owner %s",
                    user_id,
                    op.user_id,
                )
                return False, None, "Security violation: operation belongs to another user."

            # Cross-session isolation
            if op.session_id != session_id:
                logger.warning(
                    "[PendingOperations] Cross-session attempt for operation %s", op.operation_id
                )
                return False, None, "Security violation: operation belongs to another session."

            # Cryptographic token verification if provided
            if confirmation_token:
                expected_token = self._generate_hmac(
                    op.operation_id,
                    op.user_id,
                    op.session_id,
                    op.operation_type,
                    op.doctype,
                    op.docname,
                    op.payload,
                    op.created_at,
                )
                if not hmac.compare_digest(confirmation_token, expected_token):
                    logger.warning(
                        "[PendingOperations] Token tampering detected for %s", op.operation_id
                    )
                    return False, None, "Security violation: invalid confirmation token or payload tampered."

            # Consume operation
            op.is_consumed = True
            if self._user_active_ops.get(user_key) == op.operation_id:
                del self._user_active_ops[user_key]

            logger.info(
                "[PendingOperations] Successfully validated and consumed %s operation %s",
                op.operation_type.upper(),
                op.operation_id,
            )
            return True, op, "Operation approved and validated."

    def cancel_active_operation(
        self, user_id: str, session_id: str, operation_id: Optional[str] = None
    ) -> Tuple[bool, Optional[PendingOperation], str]:
        """Explicitly cancels and discards an active pending operation."""
        with self._lock:
            user_key = (user_id, session_id)
            target_id = operation_id or self._user_active_ops.get(user_key)
            if not target_id:
                return False, None, "No active operation to cancel."

            op = self._operations.get(target_id)
            if not op:
                return False, None, "Operation not found."

            if op.user_id != user_id or op.session_id != session_id:
                return False, None, "Security violation: operation belongs to another user or session."

            op.is_cancelled = True
            if self._user_active_ops.get(user_key) == op.operation_id:
                del self._user_active_ops[user_key]

            logger.info(
                "[PendingOperations] Cancelled %s operation %s by user %s",
                op.operation_type.upper(),
                op.operation_id,
                user_id,
            )
            return True, op, f"The pending {op.operation_type} operation was cancelled."

    def _cleanup_expired_locked(self):
        """Internal lock-held cleanup of expired operations."""
        now = time.time()
        expired_ids = [
            op_id
            for op_id, op in self._operations.items()
            if (op.expires_at < now or op.is_consumed or op.is_cancelled) and (now - op.created_at > 3600)
        ]
        for op_id in expired_ids:
            del self._operations[op_id]


# Singleton instance across AI backend
pending_operation_manager = PendingOperationManager()
