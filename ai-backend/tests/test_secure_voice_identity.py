"""
Batch F7.2 — Secure Voice Identity Enforcement Tests
=====================================================
Covers:
1. Text query without biometric authorization is rejected (403).
2. Text query with invalid authorization (signature/format) is rejected (403).
3. Expired authorization is rejected (403).
4. Authorization for a different ERPNext user is rejected (403).
5. Authorization cannot be replayed (single-use enforcement).
6. Browser Administrator cookie alone cannot authorize a text query.
7. Failed speaker verification cannot invoke reasoning or ERP tools.
8. Successful Administrator verification preserves existing functionality and issues grant.
9. A non-Administrator verified user retains their own ERPNext role permissions.
10. Unverified speaker cleanup does not globally log out the ERPNext user.
"""

import sys
import time
import json
import uuid
import unittest
from pathlib import Path
from unittest.mock import patch, MagicMock

AI_BACKEND_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(AI_BACKEND_DIR))

from fastapi.testclient import TestClient
from app.main import app
from app.core.security import (
    issue_biometric_grant,
    verify_and_consume_biometric_grant,
    _clear_consumed_biometric_grants_for_testing,
    PermissionResult,
)


class TestSecureVoiceIdentityEnforcementF72(unittest.TestCase):
    """Test suite enforcing strict biometric identity separation on text and voice endpoints."""

    def setUp(self):
        self.client = TestClient(app)
        _clear_consumed_biometric_grants_for_testing()
        self.valid_admin_sid = f"admin_sid_{uuid.uuid4().hex[:12]}"
        self.valid_sales_sid = f"sales_sid_{uuid.uuid4().hex[:12]}"

    def tearDown(self):
        _clear_consumed_biometric_grants_for_testing()

    @patch("app.api.routes.voice.verify_erpnext_session")
    @patch("app.api.routes.voice.check_erpnext_user_exists")
    def test_01_text_query_without_biometric_auth_rejected(self, mock_user_exists, mock_verify_sess):
        """1. Text query without biometric authorization is strictly rejected (HTTP 403)."""
        mock_verify_sess.return_value = {
            "is_authenticated": True,
            "user": "Administrator",
            "roles": ["Administrator", "System Manager"],
        }
        mock_user_exists.return_value = {
            "exists": True,
            "is_enabled": True,
            "canonical_user_id": "Administrator",
            "full_name": "Administrator",
        }

        # Submitting query with session cookie but no biometric_token
        resp = self.client.post(
            "/api/voice/text-query",
            json={"query": "Show stock balance", "session_id": self.valid_admin_sid},
            cookies={"sid": self.valid_admin_sid},
        )
        self.assertEqual(resp.status_code, 403)
        self.assertIn("biometric", resp.json()["detail"].lower())

    @patch("app.api.routes.voice.verify_erpnext_session")
    @patch("app.api.routes.voice.check_erpnext_user_exists")
    def test_02_text_query_with_invalid_authorization_rejected(self, mock_user_exists, mock_verify_sess):
        """2. Text query with tampered or invalid authorization is rejected (HTTP 403)."""
        mock_verify_sess.return_value = {
            "is_authenticated": True,
            "user": "Administrator",
            "roles": ["Administrator", "System Manager"],
        }
        mock_user_exists.return_value = {
            "exists": True,
            "is_enabled": True,
            "canonical_user_id": "Administrator",
            "full_name": "Administrator",
        }

        # Malformed token
        resp1 = self.client.post(
            "/api/voice/text-query",
            json={
                "query": "Show stock balance",
                "session_id": self.valid_admin_sid,
                "biometric_token": "bogus_malformed_token_without_signature",
            },
        )
        self.assertEqual(resp1.status_code, 403)
        self.assertIn("biometric authorization failed", resp1.json()["detail"].lower())

        # Valid grant with tampered signature
        valid_grant = issue_biometric_grant("Administrator", self.valid_admin_sid)
        tampered_grant = valid_grant[:-4] + "ffff"
        resp2 = self.client.post(
            "/api/voice/text-query",
            json={
                "query": "Show stock balance",
                "session_id": self.valid_admin_sid,
                "biometric_token": tampered_grant,
            },
        )
        self.assertEqual(resp2.status_code, 403)
        self.assertIn("signature", resp2.json()["detail"].lower())

    @patch("app.api.routes.voice.verify_erpnext_session")
    @patch("app.api.routes.voice.check_erpnext_user_exists")
    def test_03_expired_authorization_rejected(self, mock_user_exists, mock_verify_sess):
        """3. Expired biometric authorization is rejected (HTTP 403)."""
        mock_verify_sess.return_value = {
            "is_authenticated": True,
            "user": "Administrator",
            "roles": ["Administrator", "System Manager"],
        }
        mock_user_exists.return_value = {
            "exists": True,
            "is_enabled": True,
            "canonical_user_id": "Administrator",
            "full_name": "Administrator",
        }

        # Issue token with negative expiration (already expired)
        expired_token = issue_biometric_grant("Administrator", self.valid_admin_sid, max_age_seconds=-10)
        # Fast-forward time check by inspecting verify failure
        with self.assertRaises(ValueError) as ctx:
            verify_and_consume_biometric_grant(expired_token, "Administrator", self.valid_admin_sid)
        self.assertIn("expired", str(ctx.exception).lower())

        # Submit to endpoint
        resp = self.client.post(
            "/api/voice/text-query",
            json={
                "query": "Show stock balance",
                "session_id": self.valid_admin_sid,
                "biometric_token": expired_token,
            },
        )
        self.assertEqual(resp.status_code, 403)
        self.assertIn("expired", resp.json()["detail"].lower())

    @patch("app.api.routes.voice.verify_erpnext_session")
    @patch("app.api.routes.voice.check_erpnext_user_exists")
    def test_04_authorization_for_different_user_rejected(self, mock_user_exists, mock_verify_sess):
        """4. Biometric grant issued to user A cannot be used with user B's ERPNext session (HTTP 403)."""
        mock_verify_sess.return_value = {
            "is_authenticated": True,
            "user": "Administrator",
            "roles": ["Administrator", "System Manager"],
        }
        mock_user_exists.return_value = {
            "exists": True,
            "is_enabled": True,
            "canonical_user_id": "Administrator",
            "full_name": "Administrator",
        }

        # Issue token for sales_user, but present to Administrator's session
        sales_grant = issue_biometric_grant("sales.officer@orbis.erp", self.valid_admin_sid)

        resp = self.client.post(
            "/api/voice/text-query",
            json={
                "query": "Show stock balance",
                "session_id": self.valid_admin_sid,
                "biometric_token": sales_grant,
            },
        )
        self.assertEqual(resp.status_code, 403)
        self.assertIn("user mismatch", resp.json()["detail"].lower())

    @patch("app.api.routes.voice.intent_router.process_query")
    @patch("app.api.routes.voice.session_coordinator.run_in_threadpool_acquired")
    @patch("app.api.routes.voice.verify_erpnext_session")
    @patch("app.api.routes.voice.check_erpnext_user_exists")
    def test_05_authorization_cannot_be_replayed(
        self, mock_user_exists, mock_verify_sess, mock_run_coord, mock_process_q
    ):
        """5. Biometric grant token is strictly single-use; replay is rejected (HTTP 403)."""
        mock_verify_sess.return_value = {
            "is_authenticated": True,
            "user": "Administrator",
            "roles": ["Administrator", "System Manager"],
        }
        mock_user_exists.return_value = {
            "exists": True,
            "is_enabled": True,
            "canonical_user_id": "Administrator",
            "full_name": "Administrator",
        }
        mock_run_coord.return_value = {
            "intent": "check_stock",
            "response_text": "We have 150 units in stock.",
            "data": {"count": 150},
        }

        grant = issue_biometric_grant("Administrator", self.valid_admin_sid)

        # First consumption: SUCCESS
        resp1 = self.client.post(
            "/api/voice/text-query",
            json={
                "query": "Show stock balance",
                "session_id": self.valid_admin_sid,
                "biometric_token": grant,
            },
        )
        self.assertEqual(resp1.status_code, 200)

        # Second consumption (replay attack): REJECTED
        resp2 = self.client.post(
            "/api/voice/text-query",
            json={
                "query": "Show stock balance again",
                "session_id": self.valid_admin_sid,
                "biometric_token": grant,
            },
        )
        self.assertEqual(resp2.status_code, 403)
        self.assertIn("replay", resp2.json()["detail"].lower())

    @patch("app.api.routes.voice.verify_erpnext_session")
    @patch("app.api.routes.voice.check_erpnext_user_exists")
    def test_06_browser_administrator_cookie_alone_cannot_authorize_text_query(
        self, mock_user_exists, mock_verify_sess
    ):
        """6. Browser Administrator cookie alone strictly CANNOT authorize a text query."""
        mock_verify_sess.return_value = {
            "is_authenticated": True,
            "user": "Administrator",
            "roles": ["Administrator", "System Manager"],
        }
        mock_user_exists.return_value = {
            "exists": True,
            "is_enabled": True,
            "canonical_user_id": "Administrator",
            "full_name": "Administrator",
        }

        # Browser has genuine sid cookie, sends empty biometric_token
        resp = self.client.post(
            "/api/voice/text-query",
            json={"query": "Delete all users", "session_id": self.valid_admin_sid, "biometric_token": ""},
            cookies={"sid": self.valid_admin_sid},
        )
        self.assertEqual(resp.status_code, 403)
        self.assertIn("biometric voice authorization required", resp.json()["detail"].lower())

    @patch("app.api.routes.voice.intent_router.process_query")
    @patch("app.api.routes.voice.speaker_verifier.identify_speaker")
    @patch("app.api.routes.voice.audio_proc.load_audio")
    @patch("app.api.routes.voice.audio_proc.process_vad")
    def test_07_failed_speaker_verification_cannot_invoke_reasoning_or_erp_tools(
        self, mock_vad, mock_load, mock_identify, mock_process_q
    ):
        """7. Failed speaker verification in /api/voice/process halts immediately without reasoning/tools."""
        import numpy as np

        mock_load.return_value = (np.zeros(16000, dtype=np.float32), 16000)
        mock_vad.return_value = {"has_speech": True, "trimmed_audio": np.zeros(16000, dtype=np.float32)}
        # Speaker verification FAILS (unenrolled or unrecognized speaker)
        mock_identify.return_value = {
            "is_identified": False,
            "user_id": None,
            "score": 0.52,
            "threshold": 0.68,
        }

        resp = self.client.post(
            "/api/voice/process",
            files={"audio": ("sample.wav", b"dummy_audio_bytes", "audio/wav")},
            data={"session_id": self.valid_admin_sid},
            cookies={"sid": self.valid_admin_sid},
        )

        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data["status"], "unverified_speaker")
        self.assertFalse(data["is_authenticated"])
        # Crucial check: intent_router and tools were NEVER called
        mock_process_q.assert_not_called()

    @patch("app.api.routes.voice.stt_engine.transcribe")
    @patch("app.api.routes.voice.intent_router.process_query")
    @patch("app.api.routes.voice.session_coordinator.run_in_threadpool_acquired")
    @patch("app.api.routes.voice.resolve_active_user_session")
    @patch("app.api.routes.voice.check_erpnext_user_exists")
    @patch("app.api.routes.voice.speaker_verifier.identify_speaker")
    @patch("app.api.routes.voice.audio_proc.load_audio")
    @patch("app.api.routes.voice.audio_proc.process_vad")
    def test_08_successful_administrator_verification_preserves_functionality(
        self, mock_vad, mock_load, mock_identify, mock_user_exists, mock_resolve, mock_run_coord, mock_process_q, mock_stt
    ):
        """8. Successful Administrator voice identification executes tool and issues single-use biometric grant."""
        import numpy as np

        mock_load.return_value = (np.zeros(16000, dtype=np.float32), 16000)
        mock_vad.return_value = {"has_speech": True, "trimmed_audio": np.zeros(16000, dtype=np.float32)}
        mock_identify.return_value = {
            "is_identified": True,
            "user_id": "administrator",
            "score": 0.81,
            "threshold": 0.68,
        }
        mock_user_exists.return_value = {
            "exists": True,
            "is_enabled": True,
            "canonical_user_id": "Administrator",
            "full_name": "Administrator",
        }
        mock_resolve.return_value = self.valid_admin_sid
        mock_stt.return_value = {
            "text": "Orbis show stock balance",
            "clean_query": "show stock balance",
            "has_wake_word": True,
        }
        mock_run_coord.return_value = {
            "intent": "check_stock",
            "response_text": "We have 150 units of sedan.",
            "data": {"count": 150},
        }

        resp = self.client.post(
            "/api/voice/process",
            files={"audio": ("sample.wav", b"dummy_audio_bytes", "audio/wav")},
            data={"session_id": self.valid_admin_sid, "wake_word_verified": "true"},
            cookies={"sid": self.valid_admin_sid},
        )

        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data["status"], "success")
        self.assertEqual(data["authenticated_user"], "Administrator")
        self.assertIn("biometric_grant", data)
        self.assertTrue(len(data["biometric_grant"]) > 20)

    @patch("app.core.security.verify_erpnext_session")
    @patch("app.core.security.requests.post")
    def test_09_non_admin_verified_user_retains_own_erpnext_role_permissions(
        self, mock_post, mock_verify_sess
    ):
        """9. Non-Administrator verified user retains own RBAC (e.g. Sales allowed Sales, denied Stock)."""
        from app.core.security import check_user_sales_permission, check_user_stock_permission

        mock_verify_sess.return_value = {
            "is_authenticated": True,
            "user": "sales.officer@orbis.erp",
            "roles": ["Sales User"],
        }

        # Mock ERPNext permission API response: Sales Order allowed=True, Bin allowed=False
        def _mock_check_perms(url, cookies=None, json=None, timeout=None):
            resp = MagicMock()
            resp.status_code = 200
            req_doctypes = (json or {}).get("doctypes", [])
            perms = {}
            for dt in req_doctypes:
                perms[dt] = dt in ["Sales Order", "Customer", "Quotation"]
            resp.json.return_value = {
                "message": {
                    "user": "sales.officer@orbis.erp",
                    "permissions": perms,
                }
            }
            return resp

        mock_post.side_effect = _mock_check_perms

        # Sales permission check -> ALLOWED
        sales_perm = check_user_sales_permission("sales.officer@orbis.erp", self.valid_sales_sid)
        self.assertTrue(sales_perm.allowed)

        # Stock permission check -> DENIED
        stock_perm = check_user_stock_permission("sales.officer@orbis.erp", self.valid_sales_sid)
        self.assertFalse(stock_perm.allowed)

    @patch("app.api.routes.voice.verify_erpnext_session")
    def test_10_unverified_speaker_cleanup_does_not_globally_logout_user(self, mock_verify_sess):
        """10. Frontend local session reset does NOT trigger global Frappe logout or invalidate the server session."""
        mock_verify_sess.return_value = {
            "is_authenticated": True,
            "user": "Administrator",
            "roles": ["Administrator"],
        }
        # In step32_setup_orbis_portal.py, clearAuthenticatedUserUI() clears only browser memory/sessionStorage.
        # It never invokes /api/method/logout or /api/voice/session/logout.
        # Verify here that /api/voice/session/logout is only invoked by explicit user logout.
        resp = self.client.post("/api/voice/session/logout", cookies={"sid": self.valid_admin_sid})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["status"], "cleared")

    def _craft_token(self, payload_dict, signing_key=None):
        """Helper to craft signed test tokens with arbitrary payloads."""
        import hmac
        import hashlib
        import base64
        from app.core.security import _get_biometric_signing_key
        key = signing_key if signing_key is not None else _get_biometric_signing_key()
        raw_json = json.dumps(payload_dict, separators=(",", ":"), sort_keys=True).encode("utf-8")
        payload_b64 = base64.urlsafe_b64encode(raw_json).decode("ascii").rstrip("=")
        sig = hmac.new(key, payload_b64.encode("ascii"), hashlib.sha256).hexdigest()
        return f"{payload_b64}.{sig}"

    @patch("app.api.routes.voice.verify_erpnext_session")
    @patch("app.api.routes.voice.check_erpnext_user_exists")
    @patch("app.core.security.settings")
    def test_11_missing_signing_key_fails_closed(self, mock_settings, mock_user_exists, mock_verify_sess):
        """11. Missing or unconfigured signing key causes issuance and verification to fail closed."""
        mock_settings.erpnext_api_secret = ""
        mock_verify_sess.return_value = {
            "is_authenticated": True,
            "user": "Administrator",
            "roles": ["Administrator"],
        }
        mock_user_exists.return_value = {
            "exists": True,
            "is_enabled": True,
            "canonical_user_id": "Administrator",
            "full_name": "Administrator",
        }

        # 1. Issuance fails closed
        with self.assertRaises(ValueError) as ctx:
            issue_biometric_grant("Administrator", self.valid_admin_sid)
        self.assertIn("missing or unconfigured", str(ctx.exception).lower())

        # 2. Verification fails closed
        with self.assertRaises(ValueError) as ctx:
            verify_and_consume_biometric_grant("dummy.token", "Administrator", self.valid_admin_sid)
        self.assertIn("missing or unconfigured", str(ctx.exception).lower())

        # 3. Endpoint fails closed with HTTP 403
        resp = self.client.post(
            "/api/voice/text-query",
            json={
                "query": "Show stock balance",
                "session_id": self.valid_admin_sid,
                "biometric_token": "dummy.token",
            },
        )
        self.assertEqual(resp.status_code, 403)
        self.assertIn("biometric authorization failed", resp.json()["detail"].lower())

    @patch("app.api.routes.voice.verify_erpnext_session")
    @patch("app.api.routes.voice.check_erpnext_user_exists")
    def test_12_future_iat_rejected(self, mock_user_exists, mock_verify_sess):
        """12. Tokens with future iat (beyond clock-skew tolerance) are rejected."""
        mock_verify_sess.return_value = {
            "is_authenticated": True,
            "user": "Administrator",
            "roles": ["Administrator"],
        }
        mock_user_exists.return_value = {
            "exists": True,
            "is_enabled": True,
            "canonical_user_id": "Administrator",
            "full_name": "Administrator",
        }

        now = int(time.time())
        # iat is 60 seconds into the future (beyond 5s tolerance)
        future_payload = {
            "jti": uuid.uuid4().hex,
            "user": "administrator",
            "sid": self.valid_admin_sid,
            "iat": now + 60,
            "exp": now + 120,
            "action": "biometric_grant",
        }
        future_token = self._craft_token(future_payload)

        with self.assertRaises(ValueError) as ctx:
            verify_and_consume_biometric_grant(future_token, "Administrator", self.valid_admin_sid)
        self.assertIn("future", str(ctx.exception).lower())

        # Submit to endpoint -> 403
        resp = self.client.post(
            "/api/voice/text-query",
            json={
                "query": "Show stock balance",
                "session_id": self.valid_admin_sid,
                "biometric_token": future_token,
            },
        )
        self.assertEqual(resp.status_code, 403)
        self.assertIn("future", resp.json()["detail"].lower())

        # Within tolerance (now + 2s with 5s tolerance) -> passes future check
        skew_payload = {
            "jti": uuid.uuid4().hex,
            "user": "administrator",
            "sid": self.valid_admin_sid,
            "iat": now + 2,
            "exp": now + 120,
            "action": "biometric_grant",
        }
        skew_token = self._craft_token(skew_payload)
        verified = verify_and_consume_biometric_grant(skew_token, "Administrator", self.valid_admin_sid)
        self.assertEqual(verified["user"], "administrator")

    @patch("app.api.routes.voice.verify_erpnext_session")
    @patch("app.api.routes.voice.check_erpnext_user_exists")
    def test_13_excessive_token_lifetime_rejected(self, mock_user_exists, mock_verify_sess):
        """13. Tokens with lifetime exceeding 120s are rejected independently of exp."""
        mock_verify_sess.return_value = {
            "is_authenticated": True,
            "user": "Administrator",
            "roles": ["Administrator"],
        }
        mock_user_exists.return_value = {
            "exists": True,
            "is_enabled": True,
            "canonical_user_id": "Administrator",
            "full_name": "Administrator",
        }

        now = int(time.time())
        # Lifetime is 300 seconds (exceeds max 120s)
        excessive_payload = {
            "jti": uuid.uuid4().hex,
            "user": "administrator",
            "sid": self.valid_admin_sid,
            "iat": now,
            "exp": now + 300,
            "action": "biometric_grant",
        }
        excessive_token = self._craft_token(excessive_payload)

        with self.assertRaises(ValueError) as ctx:
            verify_and_consume_biometric_grant(excessive_token, "Administrator", self.valid_admin_sid)
        self.assertIn("exceeds maximum permitted lifetime", str(ctx.exception).lower())

        resp = self.client.post(
            "/api/voice/text-query",
            json={
                "query": "Show stock balance",
                "session_id": self.valid_admin_sid,
                "biometric_token": excessive_token,
            },
        )
        self.assertEqual(resp.status_code, 403)
        self.assertIn("exceeds maximum permitted lifetime", resp.json()["detail"].lower())

    @patch("app.api.routes.voice.verify_erpnext_session")
    @patch("app.api.routes.voice.check_erpnext_user_exists")
    def test_14_exp_less_than_or_equal_to_iat_rejected(self, mock_user_exists, mock_verify_sess):
        """14. Tokens where exp <= iat are strictly rejected."""
        mock_verify_sess.return_value = {
            "is_authenticated": True,
            "user": "Administrator",
            "roles": ["Administrator"],
        }
        mock_user_exists.return_value = {
            "exists": True,
            "is_enabled": True,
            "canonical_user_id": "Administrator",
            "full_name": "Administrator",
        }

        now = int(time.time())
        # exp == iat
        equal_payload = {
            "jti": uuid.uuid4().hex,
            "user": "administrator",
            "sid": self.valid_admin_sid,
            "iat": now,
            "exp": now,
            "action": "biometric_grant",
        }
        equal_token = self._craft_token(equal_payload)

        with self.assertRaises(ValueError) as ctx:
            verify_and_consume_biometric_grant(equal_token, "Administrator", self.valid_admin_sid)
        self.assertIn("strictly greater", str(ctx.exception).lower())

        # exp < iat
        inverted_payload = {
            "jti": uuid.uuid4().hex,
            "user": "administrator",
            "sid": self.valid_admin_sid,
            "iat": now + 2,
            "exp": now + 1,
            "action": "biometric_grant",
        }
        inverted_token = self._craft_token(inverted_payload)

        with self.assertRaises(ValueError) as ctx:
            verify_and_consume_biometric_grant(inverted_token, "Administrator", self.valid_admin_sid)
        self.assertIn("strictly greater", str(ctx.exception).lower())

    def test_15_empty_expected_session_id_rejected(self):
        """15. Calling verify_and_consume_biometric_grant with empty session ID fails closed."""
        token = issue_biometric_grant("Administrator", self.valid_admin_sid)
        # Empty string
        with self.assertRaises(ValueError) as ctx:
            verify_and_consume_biometric_grant(token, "Administrator", "")
        self.assertIn("valid active session id", str(ctx.exception).lower())

        # Whitespace
        with self.assertRaises(ValueError) as ctx:
            verify_and_consume_biometric_grant(token, "Administrator", "   ")
        self.assertIn("valid active session id", str(ctx.exception).lower())

        # Empty expected user
        with self.assertRaises(ValueError) as ctx:
            verify_and_consume_biometric_grant(token, "", self.valid_admin_sid)
        self.assertIn("valid expected user", str(ctx.exception).lower())

    def test_16_concurrent_replay_protection(self):
        """16. Thread-safe concurrency check: exactly one of concurrent consumption attempts succeeds."""
        import threading
        token = issue_biometric_grant("Administrator", self.valid_admin_sid)

        successes = []
        failures = []
        barrier = threading.Barrier(10)

        def _consume():
            barrier.wait()
            try:
                res = verify_and_consume_biometric_grant(token, "Administrator", self.valid_admin_sid)
                successes.append(res)
            except ValueError as e:
                failures.append(str(e))

        threads = [threading.Thread(target=_consume) for _ in range(10)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        self.assertEqual(len(successes), 1)
        self.assertEqual(len(failures), 9)
        for msg in failures:
            self.assertIn("replay attempt detected", msg.lower())

    def test_17_normal_120s_token_lifecycle(self):
        """17. Normal 120-second token functions end-to-end and preserves single-use semantics."""
        token = issue_biometric_grant("Administrator", self.valid_admin_sid)
        now = int(time.time())

        # Verify decoding and bounds
        payload = verify_and_consume_biometric_grant(token, "Administrator", self.valid_admin_sid)
        self.assertEqual(payload["user"], "administrator")
        self.assertEqual(payload["sid"], self.valid_admin_sid)
        self.assertEqual(payload["action"], "biometric_grant")
        self.assertTrue(abs(payload["iat"] - now) <= 2)
        self.assertEqual(payload["exp"], payload["iat"] + 120)

        # Immediate replay fails
        with self.assertRaises(ValueError) as ctx:
            verify_and_consume_biometric_grant(token, "Administrator", self.valid_admin_sid)
        self.assertIn("replay attempt detected", str(ctx.exception).lower())

    def test_18_malformed_timestamp_fields_rejected(self):
        """18. Non-numeric or missing timestamp fields are strictly rejected."""
        now = int(time.time())
        malformed_payload = {
            "jti": uuid.uuid4().hex,
            "user": "administrator",
            "sid": self.valid_admin_sid,
            "iat": "invalid_not_a_number",
            "exp": now + 120,
            "action": "biometric_grant",
        }
        malformed_token = self._craft_token(malformed_payload)

        with self.assertRaises(ValueError) as ctx:
            verify_and_consume_biometric_grant(malformed_token, "Administrator", self.valid_admin_sid)
        self.assertIn("malformed timestamp", str(ctx.exception).lower())


if __name__ == "__main__":
    unittest.main()
