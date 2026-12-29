from types import SimpleNamespace

import httpx
import pytest

from app.config import Settings
from app.services import judge


async def test_judge_rejects_fabricated_citation(monkeypatch):
    class Client:
        def __init__(self, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            pass

        async def post(self, *args, **kwargs):
            return httpx.Response(
                200,
                request=httpx.Request("POST", "https://example.com"),
                json={
                    "choices": [
                        {
                            "message": {
                                "content": '{"fit_verdict":"STRONG_FIT","confidence":0.9,"reasoning":"Claim","evidence":[{"claim":"Claim","signal_id":1,"signal_source":"https://example.com","excerpt":"invented"}],"follow_up_question":"Why?"}'
                            }
                        }
                    ]
                },
            )

    monkeypatch.setattr(judge.httpx, "AsyncClient", Client)
    signal = SimpleNamespace(
        id=1,
        signal_type="browser",
        source_url="https://example.com",
        status="SUCCESS",
        error=None,
        payload_json={"text": "actual evidence"},
    )
    with pytest.raises(ValueError, match="unverifiable"):
        await judge.judge("Example", "", [signal], Settings(llm_api_key="test"))


async def test_judge_compacts_signals_and_retries_bad_citations(monkeypatch):
    import json

    calls = []

    class Client:
        def __init__(self, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            pass

        async def post(self, url, headers, json):
            calls.append(json)
            excerpt = "invented" if len(calls) == 1 else "B2B software"
            result = {
                "fit_verdict": "MODERATE_FIT",
                "confidence": 0.8,
                "reasoning": "The company sells B2B software.",
                "evidence": [
                    {
                        "claim": "B2B software",
                        "signal_id": 1,
                        "signal_source": "https://example.com",
                        "excerpt": excerpt,
                    }
                ],
                "follow_up_question": "Which workflows?",
            }
            return httpx.Response(
                200,
                request=httpx.Request("POST", url),
                json={"choices": [{"message": {"content": __import__("json").dumps(result)}}]},
            )

    monkeypatch.setattr(judge.httpx, "AsyncClient", Client)
    signal = SimpleNamespace(
        id=1,
        signal_type="browser",
        source_url="https://example.com",
        status="SUCCESS",
        error=None,
        payload_json={"visible_text": "B2B software " + "x" * 30000},
    )
    result, _ = await judge.judge("Example", "", [signal], Settings(llm_api_key="test"))
    assert len(calls) == 2
    assert len(json.dumps(calls[0])) < 9000
    assert "previous response failed validation" in calls[1]["messages"][0]["content"]
    assert result.fit_verdict == "UNKNOWN"
    assert result.confidence == 0.35
