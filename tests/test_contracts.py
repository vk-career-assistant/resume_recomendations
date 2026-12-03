import json
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

import pytest
from pydantic import ValidationError

import contracts


EXAMPLE = json.loads((Path(__file__).parents[1] / "examples" / "analysis.json").read_text(encoding="utf-8"))


def event_payload(status="COMPLETED"):
    value = {
        "schemaVersion": 2,
        "eventId": str(uuid4()),
        "taskId": str(uuid4()),
        "runId": str(uuid4()),
        "resumeId": str(uuid4()),
        "taskType": "RESUME_ANALYSIS",
        "attempt": 1,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "status": status,
    }
    if status == "COMPLETED":
        value["payload"] = EXAMPLE
    elif status in ("FAILED", "RETRYING"):
        value["error"] = {"code": "MODEL_TIMEOUT", "message": "Timeout", "retryable": status == "RETRYING"}
    return value


def test_profile_has_exact_matching_fields_and_nulls():
    profile = contracts.Analysis.model_validate(EXAMPLE).profile
    assert set(profile.model_dump()) == {
        "desiredPosition", "experienceYears", "skills", "workExperience",
        "education", "languages", "location", "employmentType",
    }
    assert profile.experienceYears is None
    assert profile.workExperience == []


@pytest.mark.parametrize("change", [
    {"unexpected": "x"},
    {"experienceYears": float("nan")},
    {"experienceYears": -1},
])
def test_profile_rejects_bad_fields(change):
    value = {**EXAMPLE["profile"], **change}
    with pytest.raises(ValidationError):
        contracts.Profile.model_validate(value)


def test_required_fields_cannot_be_omitted():
    value = EXAMPLE["profile"].copy()
    del value["skills"]
    with pytest.raises(ValidationError):
        contracts.Profile.model_validate(value)


@pytest.mark.parametrize("recommendations", [[], [" "]] + [["x" * 301]])
def test_recommendations_have_one_to_five_short_nonempty_strings(recommendations):
    with pytest.raises(ValidationError):
        contracts.Analysis.model_validate({**EXAMPLE, "recommendations": recommendations})


def test_completed_event_roundtrips_without_null_error():
    assert hasattr(contracts, "TaskEvent"), "v2 TaskEvent is missing"
    value = contracts.TaskEvent.model_validate_json(json.dumps(event_payload()).encode())
    encoded = value.to_wire()
    assert encoded["payload"]["profile"] == EXAMPLE["profile"]
    assert "error" not in encoded
    assert contracts.Profile.model_validate(encoded["payload"]["profile"]) == value.payload.profile


def test_processing_event_has_no_payload_or_error():
    assert hasattr(contracts, "TaskEvent"), "v2 TaskEvent is missing"
    value = contracts.TaskEvent.model_validate_json(json.dumps(event_payload("PROCESSING")))
    encoded = value.to_wire()
    assert "payload" not in encoded and "error" not in encoded
    with pytest.raises(ValidationError):
        contracts.TaskEvent.model_validate_json(json.dumps({**event_payload("PROCESSING"), "payload": EXAMPLE}))


def test_retrying_requires_retryable_and_attempt_below_three():
    assert hasattr(contracts, "TaskEvent"), "v2 TaskEvent is missing"
    value = event_payload("RETRYING")
    value["attempt"] = 3
    with pytest.raises(ValidationError):
        contracts.TaskEvent.model_validate_json(json.dumps(value))
    value["attempt"] = 1
    value["error"]["retryable"] = False
    with pytest.raises(ValidationError):
        contracts.TaskEvent.model_validate_json(json.dumps(value))


def test_event_rejects_extra_fields_and_wrong_schema_version():
    assert hasattr(contracts, "TaskEvent"), "v2 TaskEvent is missing"
    with pytest.raises(ValidationError):
        contracts.TaskEvent.model_validate_json(json.dumps({**event_payload(), "schemaVersion": 1}))
    with pytest.raises(ValidationError):
        contracts.TaskEvent.model_validate_json(json.dumps({**event_payload(), "unknown": 1}))


def test_published_fixture_matches_event_contract():
    fixture = Path(__file__).parents[1] / "contracts" / "examples" / "resume-analysis-completed.json"
    event = contracts.TaskEvent.model_validate_json(fixture.read_bytes())
    assert event.to_wire()["payload"]["profile"] == event_payload()["payload"]["profile"]
