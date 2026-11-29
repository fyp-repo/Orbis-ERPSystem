"""
Unit Tests for Deterministic Fallback Logic (Batch F3)
======================================================
Tests:
1. Identity LLM success (personalized explanation returned).
2. Identity LLM failure with deterministic fallback (verified ERPNext profile returned).
3. Missing or unverified authenticated user information (no identity claims generated).
4. General conversation LLM success.
5. General conversation LLM failure with safe, honest fallback.
6. Ensure no ERPNext tool/action is executed merely because fallback was returned.
"""

import sys
from pathlib import Path

# Ensure ai-backend root is in python path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import unittest
from unittest.mock import MagicMock, patch
from app.ai.reasoning_engine import ReasoningEngine
from app.ai.model_router import ReasoningServiceUnavailableError


class TestReasoningFallbacks(unittest.TestCase):
    """Verifies safe deterministic fallbacks for identity and general conversation."""

    def setUp(self):
        self.engine = ReasoningEngine()

    @patch("app.ai.reasoning_engine.check_erpnext_user_exists")
    @patch("app.ai.reasoning_engine.get_user_roles")
    @patch("app.ai.reasoning_engine.get_user_department_summary")
    def test_01_identity_llm_success(self, mock_dept, mock_roles, mock_exists):
        """When LLM succeeds, personalized response is returned with matching provider."""
        mock_exists.return_value = {"exists": True, "is_enabled": True, "full_name": "Administrator"}
        mock_roles.return_value = ["System Manager", "Stock Manager"]
        mock_dept.return_value = {
            "department": "System Administration",
            "authorized_modules": ["Stock", "Purchase"],
            "available_operations": ["Inspect stock balances"],
        }

        mock_result = MagicMock()
        mock_result.response = "Hello Administrator, your account has full administrative access."

        with patch.object(self.engine.router, "execute_with_fallback", return_value=(mock_result, "groq/llama-3.3-70b-versatile")):
            res = self.engine._process_query_core("who am i", "Administrator")

        self.assertEqual(res["intent"], "who_am_i")
        self.assertTrue(res["is_authenticated"])
        self.assertEqual(res["response_text"], "Hello Administrator, your account has full administrative access.")
        self.assertEqual(res["provider_used"], "groq/llama-3.3-70b-versatile")
        self.assertEqual(res["data"]["user_id"], "Administrator")

    @patch("app.ai.reasoning_engine.check_erpnext_user_exists")
    @patch("app.ai.reasoning_engine.get_user_roles")
    @patch("app.ai.reasoning_engine.get_user_department_summary")
    def test_02_identity_llm_failure_deterministic_fallback(self, mock_dept, mock_roles, mock_exists):
        """When LLM fails/refuses, deterministic identity template is returned with verified data."""
        mock_exists.return_value = {"exists": True, "is_enabled": True, "full_name": "Administrator"}
        mock_roles.return_value = ["System Manager", "Stock Manager"]
        mock_dept.return_value = {
            "department": "System Administration",
            "authorized_modules": ["Stock", "Purchase"],
            "available_operations": ["Inspect stock balances"],
        }

        # Simulate LLM refusal or DSPy JSONAdapter parsing error
        with patch.object(
            self.engine.router,
            "execute_with_fallback",
            side_effect=ReasoningServiceUnavailableError("Adapter JSONAdapter failed to parse: I can't help you with this request.")
        ):
            res = self.engine._process_query_core("who am i", "Administrator")

        self.assertEqual(res["intent"], "who_am_i")
        self.assertTrue(res["is_authenticated"])
        self.assertEqual(res["provider_used"], "deterministic_identity_fallback")
        self.assertIn("I recognize your enrolled voice.", res["response_text"])
        self.assertIn("Administrator", res["response_text"])
        self.assertIn("System Manager", res["response_text"])
        self.assertEqual(res["data"]["user_id"], "Administrator")
        self.assertEqual(res["data"]["full_name"], "Administrator")

    @patch("app.ai.reasoning_engine.check_erpnext_user_exists")
    def test_03_missing_authenticated_user_information(self, mock_exists):
        """Unauthenticated or unverified users must never receive identity claims or elevated status."""
        # Case A: Guest / unauthenticated
        res_guest = self.engine._process_query_core("who am i", "Guest")
        self.assertFalse(res_guest["is_authenticated"])
        self.assertEqual(res_guest["provider_used"], "security_guardrail")
        self.assertIn("I do not recognize your voice identity", res_guest["response_text"])

        # Case B: User does not exist or disabled in ERPNext
        mock_exists.return_value = {"exists": False, "is_enabled": False, "full_name": None}
        res_unverified = self.engine._process_query_core("who am i", "unknown_user@example.com")
        self.assertFalse(res_unverified["is_authenticated"])
        self.assertEqual(res_unverified["provider_used"], "security_guardrail")
        self.assertIn("could not be verified in ERPNext", res_unverified["response_text"])

    @patch("app.ai.reasoning_engine.check_erpnext_user_exists")
    @patch("app.ai.reasoning_engine.get_user_roles")
    def test_04_general_conversation_llm_success(self, mock_roles, mock_exists):
        """When general conversation LLM succeeds, response is returned directly."""
        mock_exists.return_value = {"exists": True, "is_enabled": True, "full_name": "Administrator"}
        mock_roles.return_value = ["System Manager"]

        mock_chat_res = MagicMock()
        mock_chat_res.response = "Orbis ERP provides end-to-end management for car manufacturing and inventory."

        with patch.object(self.engine.router, "execute_with_fallback", return_value=(mock_chat_res, "ollama/llama3.2:1b")):
            res = self.engine._process_query_core("can you explain how this system works", "Administrator")

        self.assertEqual(res["intent"], "general_conversation")
        self.assertIsNone(res["data"])
        self.assertEqual(res["response_text"], "Orbis ERP provides end-to-end management for car manufacturing and inventory.")
        self.assertEqual(res["provider_used"], "ollama/llama3.2:1b")

    @patch("app.ai.reasoning_engine.check_erpnext_user_exists")
    @patch("app.ai.reasoning_engine.get_user_roles")
    def test_05_general_conversation_llm_failure_safe_fallback(self, mock_roles, mock_exists):
        """When general conversation LLM fails, an honest fallback response is returned without fabrication."""
        mock_exists.return_value = {"exists": True, "is_enabled": True, "full_name": "Administrator"}
        mock_roles.return_value = ["System Manager"]

        with patch.object(
            self.engine.router,
            "execute_with_fallback",
            side_effect=ReasoningServiceUnavailableError("Local Ollama refused request.")
        ):
            res = self.engine._process_query_core("can you explain how this system works", "Administrator")

        self.assertEqual(res["intent"], "general_conversation")
        self.assertIsNone(res["data"])
        self.assertEqual(res["provider_used"], "conversational_fallback")
        self.assertIn("The reasoning engine is currently unavailable to answer general inquiries", res["response_text"])
        self.assertIn("you can still query your authorized ERP records", res["response_text"])

    @patch("app.ai.reasoning_engine.execute_tool")
    @patch("app.ai.reasoning_engine.check_erpnext_user_exists")
    @patch("app.ai.reasoning_engine.get_user_roles")
    @patch("app.ai.reasoning_engine.get_user_department_summary")
    def test_06_ensure_no_erpnext_action_on_fallback(self, mock_dept, mock_roles, mock_exists, mock_exec_tool):
        """Verify that fallback responses never invoke ERP tools or execute ERPNext actions."""
        mock_exists.return_value = {"exists": True, "is_enabled": True, "full_name": "Administrator"}
        mock_roles.return_value = ["System Manager"]
        mock_dept.return_value = {"department": "General", "authorized_modules": [], "available_operations": []}

        with patch.object(
            self.engine.router,
            "execute_with_fallback",
            side_effect=ReasoningServiceUnavailableError("Providers offline")
        ):
            # Identity fallback
            res_id = self.engine._process_query_core("who am i", "Administrator")
            self.assertEqual(res_id["intent"], "who_am_i")

            # General conversation fallback
            res_gen = self.engine._process_query_core("can you explain this", "Administrator")
            self.assertEqual(res_gen["intent"], "general_conversation")

        # Crucial check: execute_tool MUST NOT have been called
        mock_exec_tool.assert_not_called()


if __name__ == "__main__":
    unittest.main()
