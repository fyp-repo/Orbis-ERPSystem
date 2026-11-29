"""
Unit and regression tests for Batch F14.2.4:
Universal Voice-to-Form Reliability + Form Reopen + Status UI.
"""

import pytest
import datetime
from app.ai.crud_parser import (
    parse_spoken_date,
    extract_field_assignments,
    extract_field_value_for_target,
)
from app.ai.conversation_manager import conversation_manager
from app.ai.reasoning_engine import ReasoningEngine
from app.ai.pending_operations import pending_operation_manager


class TestDateParsingAndNormalization:
    """Tests for natural language and numeric date parsing (ISO format compliance)."""

    def test_natural_language_dates(self):
        # 10 December 2005
        d, clarify = parse_spoken_date("10 December 2005")
        assert d == "2005-12-10"
        assert clarify is None

        # December 10 2005
        d, clarify = parse_spoken_date("December 10 2005")
        assert d == "2005-12-10"
        assert clarify is None

        # 10th of December 2005
        d, clarify = parse_spoken_date("10th of December 2005")
        assert d == "2005-12-10"
        assert clarify is None

        # Word day: tenth of December 2005
        d, clarify = parse_spoken_date("tenth of December 2005")
        assert d == "2005-12-10"
        assert clarify is None

        # Standard ISO: 2005-12-10
        d, clarify = parse_spoken_date("2005-12-10")
        assert d == "2005-12-10"
        assert clarify is None

    def test_ambiguous_numeric_date_prompts_clarification(self):
        # 10 08 2005 (could be 10 August or 8 October)
        d, clarify = parse_spoken_date("10 08 2005")
        assert d is None
        assert clarify is not None
        assert "10 August 2005" in clarify
        assert "8 October 2005" in clarify

        # 08 10 2005
        d, clarify = parse_spoken_date("08 10 2005")
        assert d is None
        assert clarify is not None
        assert "8 October 2005" in clarify
        assert "10 August 2005" in clarify

    def test_unambiguous_numeric_dates(self):
        # 25 08 2005 (25 > 12 -> day must be 25, month 8)
        d, clarify = parse_spoken_date("25 08 2005")
        assert d == "2005-08-25"
        assert clarify is None

        # 08 25 2005 (25 > 12 -> month must be 8, day 25)
        d, clarify = parse_spoken_date("08 25 2005")
        assert d == "2005-08-25"
        assert clarify is None

        # Identical day and month: 05 05 2005
        d, clarify = parse_spoken_date("05 05 2005")
        assert d == "2005-05-05"
        assert clarify is None


class TestSpokenFieldExtraction:
    """Tests for extracting dates from natural conversational utterances."""

    def test_extract_field_assignments_date_of_birth(self):
        res = extract_field_assignments("Date of Birth is 10 December 2005", "Employee")
        assert res.get("date_of_birth") == "2005-12-10"

    def test_extract_field_assignments_multiple_fields_with_date(self):
        res = extract_field_assignments("first name is Ayesha, gender is female, date of birth is 10 December 2005", "Employee")
        assert res.get("first_name") == "Ayesha"
        assert res.get("gender") == "Female"
        assert res.get("date_of_birth") == "2005-12-10"

    def test_extract_field_value_for_target_date(self):
        # Sequential answer where bot asked for date_of_birth
        val = extract_field_value_for_target("10 December 2005", "Employee", "date_of_birth")
        assert val == "2005-12-10"

        # Natural prefix
        val = extract_field_value_for_target("The date of birth is 10 December 2005", "Employee", "date_of_birth")
        assert val == "2005-12-10"

    def test_extract_field_value_for_target_ambiguous_date(self):
        val = extract_field_value_for_target("10 08 2005", "Employee", "date_of_birth")
        assert isinstance(val, tuple)
        assert val[0] == "__CLARIFICATION__"
        assert "Did you mean 10 August 2005 or 8 October 2005?" in val[1]


class TestUniversalFormReopenAndFlow:
    """Tests for active form reopen commands and continuous draft management."""

    def test_active_draft_reopen_command(self):
        engine = ReasoningEngine()
        session_id = "test_f14_2_4_reopen_sess"
        user_email = "Administrator"

        ctx = conversation_manager.get_or_create_session(session_id, user_email)
        ctx.set_active_draft({
            "doctype": "Employee",
            "operation": "create",
            "mode": "field_entry",
            "partial_payload": {"first_name": "Ayesha", "gender": "Female"},
            "target_field": "date_of_birth",
            "target_label": "Date of Birth",
            "timestamp": 123456789.0,
        })

        # User minimized or navigated away and now says "show the form"
        res = engine.process_query(
            "show the form",
            session_id=session_id,
            authenticated_user=user_email,
        )

        assert res.get("form_required") is True
        f_data = res.get("form_data", {})
        assert f_data.get("doctype") == "Employee"
        assert f_data.get("prefilled", {}).get("first_name") == "Ayesha"
        assert "Here is your Employee form" in res.get("response_text", "")

    def test_ambiguous_date_in_active_draft_does_not_corrupt_payload(self):
        engine = ReasoningEngine()
        session_id = "test_f14_2_4_ambig_date_sess"
        user_email = "Administrator"

        ctx = conversation_manager.get_or_create_session(session_id, user_email)
        ctx.set_active_draft({
            "doctype": "Employee",
            "operation": "create",
            "mode": "field_entry",
            "partial_payload": {"first_name": "Ayesha", "gender": "Female"},
            "target_field": "date_of_birth",
            "target_label": "Date of Birth",
            "timestamp": 123456789.0,
        })

        # User speaks ambiguous date "10 08 2005"
        res = engine.process_query(
            "10 08 2005",
            session_id=session_id,
            authenticated_user=user_email,
        )

        assert res.get("status") == "clarification_needed"
        assert "Did you mean 10 August 2005 or 8 October 2005?" in res.get("response_text", "")
        # Verify draft was NOT corrupted
        draft = ctx.get_active_draft()
        assert draft is not None
        assert "date_of_birth" not in draft["partial_payload"]
        assert draft["partial_payload"]["first_name"] == "Ayesha"
