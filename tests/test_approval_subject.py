"""An approval is matched by its id. Its subject is text for people (rehearsal 13: an approved refund was never paid)."""

import inspect

from delivery_harness.builder import BuilderStage
from delivery_harness.examiner import ExaminerStage
from delivery_harness.models import CONTRACT_EVENT_SCHEMAS
from tests.mock_pantry import PantryWorld


def test_the_contract_note_says_the_subject_is_not_compared():
    assert "never compare" in CONTRACT_EVENT_SCHEMAS["approval.decided"]["subject"]


def test_builder_and_examiner_are_both_told():
    assert "by `approval_id` alone" in inspect.getsource(BuilderStage)
    assert "whose `subject` is worded differently" in inspect.getsource(ExaminerStage)


def test_the_practice_client_echoes_the_request_as_the_real_service_does():
    source = inspect.getsource(PantryWorld)
    assert '"subject": args["text"]' in source
