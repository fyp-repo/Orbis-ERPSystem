import os
import sys
import unittest
from unittest.mock import patch, AsyncMock

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from fastapi.testclient import TestClient
from app.main import app
from app.ai.conversation_manager import conversation_manager
from app.ai.pending_operations import pending_operation_manager


class TestF14_2_3_1_VoiceFieldEntry(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)
        self.session_id = "test_f14_2_3_1_sid_001"
        self.user = "Administrator"

    def tearDown(self):
        conversation_manager.get_or_create_session(self.session_id, self.user).clear_active_draft()
        pending_operation_manager.cancel_active_operation(self.user, self.session_id)

    def test_01_unauthorized_missing_session_rejected(self):
        """Ensure requests without session cookie or session_id are strictly rejected with 401."""
        res = self.client.post("/api/voice/text-query", json={"query": "first name is Ayesha"})
        self.assertEqual(res.status_code, 401)
        self.assertIn("Please sign in to your ERP account before using voice commands.", res.json().get("detail", ""))

    def test_02_unauthorized_invalid_session_rejected(self):
        """Ensure requests with invalid or expired session are rejected with 401."""
        with patch("app.api.routes.voice.verify_erpnext_session") as mock_verify:
            mock_verify.return_value = {"is_authenticated": False, "user": "Guest", "roles": ["Guest"]}
            res = self.client.post(
                "/api/voice/text-query",
                json={"query": "first name is Ayesha", "session_id": "invalid_session_token_xyz"}
            )
            self.assertEqual(res.status_code, 401)
            self.assertIn("expired or is invalid", res.json().get("detail", ""))

    def test_03_unauthorized_cross_account_mismatch_rejected(self):
        """Ensure cookie user mismatch with supplied session user is rejected with 401."""
        def fake_verify(sid):
            if sid == "cookie_sid_1":
                return {"is_authenticated": True, "user": "user_a@example.com", "roles": ["HR User"]}
            elif sid == "supplied_sid_2":
                return {"is_authenticated": True, "user": "user_b@example.com", "roles": ["HR User"]}
            return {"is_authenticated": False, "user": "Guest", "roles": ["Guest"]}

        with patch("app.api.routes.voice.verify_erpnext_session", side_effect=fake_verify), \
             patch("app.api.routes.voice.check_erpnext_user_exists", return_value={"exists": True, "is_enabled": True}):
            self.client.cookies.set("sid", "cookie_sid_1")
            try:
                res = self.client.post(
                    "/api/voice/text-query",
                    json={"query": "first name is Ayesha", "session_id": "supplied_sid_2"}
                )
                self.assertEqual(res.status_code, 401)
                self.assertIn("The voice session does not match", res.json().get("detail", ""))
            finally:
                self.client.cookies.clear()

    def test_04_active_draft_voice_field_entry_first_name_ayesha(self):
        """
        Regression test for user utterance 'first name is Ayesha':
        When Employee form/draft is active, routes recognized speech to that draft's field collector
        before normal ERP query/search. Parses 'first name is Ayesha', populates first_name,
        and advances target_field to 'gender'.
        """
        session_ctx = conversation_manager.get_or_create_session(self.session_id, self.user)
        session_ctx.clear_active_draft()
        pending_operation_manager.cancel_active_operation(self.user, self.session_id)

        # Setup active Employee create draft in field_entry mode
        session_ctx.set_active_draft({
            "doctype": "Employee",
            "operation": "create",
            "mode": "field_entry",
            "target_field": "first_name",
            "target_label": "First Name",
            "partial_payload": {},
        })

        with patch("app.api.routes.voice.verify_erpnext_session") as mock_verify, \
             patch("app.api.routes.voice.check_erpnext_user_exists") as mock_user, \
             patch("app.api.routes.voice.get_user_department_summary") as mock_dept, \
             patch("app.api.routes.voice.tts_engine.synthesize", new_callable=AsyncMock) as mock_tts:
            mock_verify.return_value = {"is_authenticated": True, "user": self.user, "roles": ["HR Manager", "System Manager"]}
            mock_user.return_value = {"exists": True, "is_enabled": True, "canonical_user_id": self.user}
            mock_dept.return_value = {
                "user_id": self.user, "username": self.user, "full_name": "Administrator",
                "department": "Management", "roles": ["System Manager"],
                "authorized_modules": ["HR"], "available_operations": ["read", "create", "update", "delete"]
            }
            mock_tts.return_value = {"audio_base64": "UklGRg==", "audio_format": "audio/wav", "engine": "local"}

            res = self.client.post(
                "/api/voice/text-query",
                json={"query": "first name is Ayesha", "session_id": self.session_id}
            )

            self.assertEqual(res.status_code, 200, f"Expected 200, got {res.status_code}: {res.text}")
            data = res.json()

            self.assertEqual(data.get("intent"), "create_employee")
            self.assertTrue(data.get("form_required"))

            form_data = data.get("form_data") or {}
            prefilled = form_data.get("prefilled") or {}
            self.assertEqual(prefilled.get("first_name"), "Ayesha")

            # Check response_text directs user to next required field (Gender)
            resp_text = data.get("response_text", "")
            self.assertIn("Ayesha", resp_text)
            self.assertIn("Gender", resp_text)

            # Verify active draft updated with first_name and target_field advanced to gender
            active_draft = session_ctx.get_active_draft()
            self.assertIsNotNone(active_draft)
            self.assertEqual(active_draft.get("partial_payload", {}).get("first_name"), "Ayesha")
            self.assertEqual(active_draft.get("target_field"), "gender")

    def test_05_active_draft_cancel_discards_draft(self):
        """Ensure saying 'cancel' while in active draft discards it cleanly without mutation."""
        session_ctx = conversation_manager.get_or_create_session(self.session_id, self.user)
        session_ctx.set_active_draft({
            "doctype": "Employee",
            "operation": "create",
            "mode": "field_entry",
            "target_field": "first_name",
            "target_label": "First Name",
            "partial_payload": {"first_name": "Ayesha"},
        })

        with patch("app.api.routes.voice.verify_erpnext_session") as mock_verify, \
             patch("app.api.routes.voice.check_erpnext_user_exists") as mock_user, \
             patch("app.api.routes.voice.get_user_department_summary") as mock_dept, \
             patch("app.api.routes.voice.tts_engine.synthesize", new_callable=AsyncMock) as mock_tts:
            mock_verify.return_value = {"is_authenticated": True, "user": self.user, "roles": ["HR Manager"]}
            mock_user.return_value = {"exists": True, "is_enabled": True, "canonical_user_id": self.user}
            mock_dept.return_value = {
                "user_id": self.user, "username": self.user, "full_name": "Administrator",
                "department": "Management", "roles": ["System Manager"],
                "authorized_modules": ["HR"], "available_operations": ["read", "create"]
            }
            mock_tts.return_value = {"audio_base64": "UklGRg==", "audio_format": "audio/wav", "engine": "local"}

            res = self.client.post(
                "/api/voice/text-query",
                json={"query": "cancel", "session_id": self.session_id}
            )

            self.assertEqual(res.status_code, 200)
            data = res.json()
            self.assertEqual(data.get("intent"), "cancel_draft")
            self.assertIn("cancelled", data.get("response_text", "").lower())
            self.assertIsNone(session_ctx.get_active_draft())


if __name__ == "__main__":
    unittest.main()
