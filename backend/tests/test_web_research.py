import logging
import threading

import httpx
import pytest
from pydantic import ValidationError

import app.web_research as web_research
from app.web_research import TavilyResearchProvider, create_web_research_bundle


def _response(method: str, url: str, status_code: int, payload: dict):
    return httpx.Response(status_code, json=payload, request=httpx.Request(method, url))


def test_research_creates_polls_and_hides_tavily_source_urls(monkeypatch):
    monkeypatch.setenv("TAVILY_API_KEY", "managed-secret")
    provider = TavilyResearchProvider(default_model="auto", poll_interval_seconds=0)
    calls: list[tuple[str, str, dict]] = []

    def request(method, url, **kwargs):
        calls.append((method, url, kwargs))
        if method == "POST":
            return _response(method, url, 201, {"request_id": "request-1", "status": "pending"})
        return _response(method, url, 200, {
            "request_id": "request-1",
            "status": "completed",
            "content": "Research report",
            "sources": [
                {"title": "Official source", "url": "https://example.com/report", "favicon": "https://example.com/favicon.ico"},
                {"title": "Unsafe source", "url": "file:///local-only"},
            ],
        })

    monkeypatch.setattr(provider._client, "request", request)
    try:
        result = provider.research(
            "  Compare current options  ",
            include_domains=["Example.com", "example.com"],
            exclude_domains=["news.example.org"],
        )
    finally:
        provider.close()

    assert result == {
        "ok": True,
        "status": "completed",
        "request_id": "request-1",
        "model": "auto",
        "report": "Research report",
        "provider": "tavily",
    }
    assert calls[0][0:2] == ("POST", "https://api.tavily.com/research")
    assert calls[0][2]["json"] == {
        "input": "Compare current options",
        "model": "auto",
        "output_length": "standard",
        "include_domains": ["example.com"],
        "exclude_domains": ["news.example.org"],
    }
    assert calls[0][2]["headers"]["Authorization"] == "Bearer managed-secret"
    assert calls[1][0:2] == ("GET", "https://api.tavily.com/research/request-1")
    assert calls[1][2]["headers"]["Authorization"] == "Bearer managed-secret"


def test_hosted_research_reserves_and_settles_one_native_call(monkeypatch):
    monkeypatch.setenv("TAVILY_API_KEY", "managed-secret")

    class Meter:
        def __init__(self):
            self.calls = []

        def reserve_native(self, category, quantity, **metadata):
            self.calls.append(("reserve", category, quantity, metadata))
            return "reservation-1"

        def settle_native(self, reservation, quantity, *, note):
            self.calls.append(("settle", reservation, quantity, note))
            return True

        def release(self, reservation):
            self.calls.append(("release", reservation))

    meter = Meter()
    provider = TavilyResearchProvider(poll_interval_seconds=0, billing_meter=meter)

    def request(method, url, **kwargs):
        if method == "POST":
            return _response(method, url, 201, {"request_id": "request-1", "status": "pending"})
        return _response(method, url, 200, {"request_id": "request-1", "status": "completed", "content": "Report", "sources": []})

    monkeypatch.setattr(provider._client, "request", request)
    try:
        result = provider.research("Research this")
    finally:
        provider.close()

    assert result["ok"] is True
    assert meter.calls == [
        ("reserve", "web_research", 1, {"provider": "tavily", "model": "mini"}),
        ("settle", "reservation-1", 1, "Tavily 深度研究用量"),
    ]


def test_research_tool_coerces_json_encoded_domain_lists_without_advertising_strings(monkeypatch):
    monkeypatch.setenv("TAVILY_API_KEY", "managed-secret")
    provider = TavilyResearchProvider(poll_interval_seconds=0)
    calls: list[tuple[str, str, dict]] = []

    def request(method, url, **kwargs):
        calls.append((method, url, kwargs))
        if method == "POST":
            return _response(method, url, 201, {"request_id": "request-1", "status": "pending"})
        return _response(method, url, 200, {
            "request_id": "request-1",
            "status": "completed",
            "content": "Research report",
            "sources": [],
        })

    monkeypatch.setattr(provider._client, "request", request)
    tool = provider.tools()[0]
    try:
        result = tool.invoke({
            "input": "Compare current options",
            "include_domains": '["Example.com", "example.com"]',
            "exclude_domains": '["news.example.org"]',
        })
    finally:
        provider.close()

    assert result["ok"] is True
    assert calls[0][2]["json"]["include_domains"] == ["example.com"]
    assert calls[0][2]["json"]["exclude_domains"] == ["news.example.org"]
    schema = tool.args_schema.model_json_schema()
    include_schema = schema["properties"]["include_domains"]
    assert "real JSON array" in include_schema["description"]
    assert any(option.get("type") == "array" for option in include_schema["anyOf"])
    assert not any(option.get("type") == "string" for option in include_schema["anyOf"])
    with pytest.raises(ValidationError):
        tool.invoke({"input": "Compare current options", "include_domains": "example.com"})


def test_research_requires_the_managed_tavily_key(monkeypatch):
    monkeypatch.delenv("TAVILY_API_KEY", raising=False)
    provider = TavilyResearchProvider()
    try:
        result = provider.research("Research this topic")
    finally:
        provider.close()

    assert result == {
        "ok": False,
        "status": "failed",
        "error": {
            "code": "provider_not_configured",
            "message": "Tavily Research requires an API key; add it in Web Access Settings before enabling deep research",
        },
    }


def test_research_reports_provider_failure_without_raw_response_details(monkeypatch):
    monkeypatch.setenv("TAVILY_API_KEY", "managed-secret")
    provider = TavilyResearchProvider(poll_interval_seconds=0)

    def request(method, url, **_kwargs):
        if method == "POST":
            return _response(method, url, 201, {"request_id": "request-1", "status": "pending"})
        return _response(method, url, 200, {"request_id": "request-1", "status": "failed"})

    monkeypatch.setattr(provider._client, "request", request)
    try:
        result = provider.research("Sensitive topic that must not be logged")
    finally:
        provider.close()

    assert result == {
        "ok": False,
        "status": "failed",
        "request_id": "request-1",
        "error": {
            "code": "research_failed",
            "message": "Tavily could not complete the research task; refine the question or use another approach.",
        },
    }


def test_research_honors_run_cancellation_before_creating_a_remote_task(monkeypatch):
    monkeypatch.setenv("TAVILY_API_KEY", "managed-secret")
    cancel_event = threading.Event()
    cancel_event.set()
    provider = TavilyResearchProvider(cancel_event=cancel_event)
    try:
        result = provider.research("Research this topic")
    finally:
        provider.close()

    assert result == {
        "ok": False,
        "status": "cancelled",
        "error": {"code": "cancelled", "message": "The research task was cancelled with its Run."},
    }


def test_research_allows_only_one_task_per_run(monkeypatch):
    monkeypatch.setenv("TAVILY_API_KEY", "managed-secret")
    provider = TavilyResearchProvider(poll_interval_seconds=0)

    def request(method, url, **_kwargs):
        if method == "POST":
            return _response(method, url, 201, {"request_id": "request-1", "status": "pending"})
        return _response(method, url, 200, {
            "request_id": "request-1",
            "status": "completed",
            "content": "Research report",
            "sources": [],
        })

    monkeypatch.setattr(provider._client, "request", request)
    try:
        first = provider.research("First topic")
        second = provider.research("Second topic")
    finally:
        provider.close()

    assert first["ok"] is True
    assert second == {
        "ok": False,
        "status": "failed",
        "error": {
            "code": "web_research_limit",
            "message": "This Run has reached its web_research limit; continue with the available information.",
        },
    }


def test_research_audit_excludes_research_input(monkeypatch, caplog):
    monkeypatch.setenv("TAVILY_API_KEY", "managed-secret")
    provider = TavilyResearchProvider(poll_interval_seconds=0, run_id="run-audit")

    def request(method, url, **_kwargs):
        if method == "POST":
            return _response(method, url, 201, {"request_id": "request-1", "status": "pending"})
        return _response(method, url, 200, {
            "request_id": "request-1",
            "status": "completed",
            "content": "Research report",
            "sources": [],
        })

    monkeypatch.setattr(provider._client, "request", request)
    caplog.set_level(logging.INFO, logger="hyperagent.web_research")
    try:
        provider.research("do not retain this research phrase")
    finally:
        provider.close()

    assert "do not retain this research phrase" not in caplog.text


def test_research_bundle_exposes_a_read_only_base_chat_tool():
    bundle = create_web_research_bundle()
    try:
        assert [tool.name for tool in bundle.tools] == ["web_research"]
        assert bundle.approval_tool_names == set()
        assert bundle.base_chat_tool_names == {"web_research"}
        assert bundle.system_prompt_instructions == (web_research.WEB_RESEARCH_SYSTEM_INSTRUCTION,)
    finally:
        bundle.close()


def test_web_research_instruction_limits_external_access_without_banning_local_tasks():
    instruction = web_research.WEB_RESEARCH_SYSTEM_INSTRUCTION

    assert "external-research boundary" in instruction
    assert "web_research runs one Tavily deep-research task per Run" in instruction
    assert "quick public-web lookups may use web_search and web_open" in instruction
    assert "The enabled web tools are the only acquisition methods" in instruction
    assert "at any point in this run, do not use execute" in instruction.lower()
    assert "This restriction applies only to external network access" in instruction
    assert "explicitly requested local task" in instruction
    assert "explicit current user request for external revalidation" in instruction
