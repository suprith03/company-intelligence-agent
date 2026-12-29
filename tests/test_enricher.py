from unittest.mock import AsyncMock

from app.services import enricher


async def test_enrichment_isolates_browser_failure(monkeypatch):
    monkeypatch.setattr(enricher, "browser_signal", AsyncMock(side_effect=TimeoutError("timeout")))
    monkeypatch.setattr(enricher, "validate_public_url", AsyncMock())

    class Client:
        def __init__(self, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            pass

    async def fake_get(client, url):
        return 200, {"server": "nginx"}, '<script src="/_next/static/js.js"></script>', url

    monkeypatch.setattr(enricher.httpx, "AsyncClient", Client)
    monkeypatch.setattr(enricher, "safe_get", fake_get)
    signals = await enricher.enrich("https://example.com")
    assert [s["status"] for s in signals] == ["FAILED", "SUCCESS", "SUCCESS", "FAILED"]
    assert "Next.js" in signals[2]["payload_json"]["matches"]
    assert signals[0]["error"] == "timeout"


def test_github_login_only_uses_explicit_public_profile_links():
    links = ["https://evil.example/github.com/acme", "https://github.com/features"]
    assert enricher.github_login(links) is None
    assert enricher.github_login(links + ["https://github.com/acme/project"]) == "acme"
    assert enricher.github_login(["https://github.com/orgs/acme/repositories"]) == "acme"


async def test_github_signal_fetches_independent_profile(monkeypatch):
    import json

    class Client:
        def __init__(self, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            pass

    async def fake_get(client, url):
        assert url == "https://api.github.com/users/acme"
        return (
            200,
            {},
            json.dumps({"login": "acme", "type": "Organization", "public_repos": 8}),
            url,
        )

    monkeypatch.setattr(enricher.httpx, "AsyncClient", Client)
    monkeypatch.setattr(enricher, "safe_get", fake_get)
    browser = {
        "source_url": "https://acme.example",
        "payload_json": {"github_links": ["https://github.com/acme"]},
    }
    result = await enricher.github_signal(browser, "https://acme.example", 2)
    assert result["status"] == "SUCCESS"
    assert result["source_url"] == "https://api.github.com/users/acme"
    assert result["payload_json"]["linked_from"] == "https://acme.example"


async def test_github_signal_records_rate_limit_as_failure(monkeypatch):
    class Client:
        def __init__(self, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            pass

    async def fake_get(client, url):
        return 403, {}, "rate limit", url

    monkeypatch.setattr(enricher.httpx, "AsyncClient", Client)
    monkeypatch.setattr(enricher, "safe_get", fake_get)
    browser = {
        "source_url": "https://acme.example",
        "payload_json": {"github_links": ["https://github.com/acme"]},
    }
    result = await enricher.github_signal(browser, "https://acme.example", 2)
    assert result["status"] == "FAILED"
    assert "403" in result["error"]
