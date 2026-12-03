import asyncio
import importlib
import json

import httpx
import pytest

from errors import AnalysisError


VALID = {
    "profile": {
        "desiredPosition": "ML-инженер",
        "experienceYears": None,
        "skills": ["Python"],
        "workExperience": [],
        "education": [],
        "languages": [],
        "location": None,
        "employmentType": None,
    },
    "recommendations": ["Проекты: уточните вашу роль в разработке модели."],
}


def run_case(responses, *, structured=False):
    module = importlib.import_module("gigachat_client")
    calls = []

    def respond(request):
        calls.append(request)
        if request.url.path.endswith("/oauth"):
            return httpx.Response(200, json={"access_token": "short-lived-token"})
        if not responses:
            raise AssertionError("too many GigaChat calls")
        status, content, finish = responses.pop(0)
        return httpx.Response(status, json={"choices": [{"finish_reason": finish, "message": {"content": content}}]})

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
            model = module.GigaChatClient(http, credentials="test-key", structured_output=structured)
            return await model.analyze("Желаемая должность: ML-инженер\nНавыки: Python")

    return asyncio.run(run()), calls


def test_sends_utf8_resume_to_ultra_and_validates_result():
    result, calls = run_case([(200, json.dumps(VALID, ensure_ascii=False), "stop")])
    assert result.profile.desiredPosition == "ML-инженер"
    body = json.loads(calls[1].content)
    assert body["model"] == "GigaChat-3-Ultra"
    assert "Желаемая должность: ML-инженер" in body["messages"][1]["content"]
    assert "response_format" not in body
    assert calls[0].headers["Authorization"] == "Basic test-key"


def test_prompt_treats_concurrent_roles_as_valid_and_checks_existing_content():
    _, calls = run_case([(200, json.dumps(VALID, ensure_ascii=False), "stop")])
    system = json.loads(calls[1].content)["messages"][0]["content"]
    assert "Параллельная работа допустима" in system
    assert "Не предлагай добавить то, что уже есть" in system
    assert "Строка с датами перед работодателем относится к следующему месту работы" in system


def test_schema_mode_sends_json_schema():
    _, calls = run_case([(200, json.dumps(VALID, ensure_ascii=False), "stop")], structured=True)
    body = json.loads(calls[1].content)
    assert body["response_format"]["type"] == "json_schema"
    assert body["response_format"]["strict"] is True


def test_bad_json_gets_one_repair_attempt():
    result, calls = run_case([
        (200, "not-json", "stop"),
        (200, json.dumps(VALID, ensure_ascii=False), "stop"),
    ])
    assert result.recommendations == VALID["recommendations"]
    assert len(calls) == 3  # OAuth + initial call + one repair


def test_invalid_after_repair_is_bounded():
    with pytest.raises(AnalysisError) as error:
        run_case([(200, "not-json", "stop"), (200, "still not json", "stop")])
    assert error.value.code == "INVALID_MODEL_OUTPUT"


@pytest.mark.parametrize("status,code,retryable", [
    (401, "MODEL_UNAVAILABLE", False),
    (429, "RATE_LIMITED", True),
    (503, "MODEL_UNAVAILABLE", True),
])
def test_http_errors_are_classified(status, code, retryable):
    with pytest.raises(AnalysisError) as error:
        run_case([(status, "untrusted provider response", "stop")])
    assert (error.value.code, error.value.retryable) == (code, retryable)
    assert "untrusted provider response" not in str(error.value)


def test_truncated_result_is_not_repaired():
    with pytest.raises(AnalysisError) as error:
        run_case([(200, "partial", "length")])
    assert error.value.code == "INVALID_MODEL_OUTPUT"


def test_empty_professional_profile_is_rejected():
    empty = {**VALID, "profile": {**VALID["profile"], "desiredPosition": None, "skills": []}}
    with pytest.raises(AnalysisError) as error:
        run_case([(200, json.dumps(empty), "stop")])
    assert error.value.code == "INSUFFICIENT_RESUME_DATA"
