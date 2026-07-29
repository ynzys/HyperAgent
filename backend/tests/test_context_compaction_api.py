import importlib

from fastapi.testclient import TestClient

from app.models import RuntimeEvent


def test_run_event_endpoint_preserves_compaction_event_order(tmp_path, monkeypatch):
    monkeypatch.setenv("HYPERAGENT_DATA_DIR", str(tmp_path / "data"))
    import app.main as main

    main = importlib.reload(main)

    async def events(_run_id: str):
        yield RuntimeEvent(kind="context_compacted", payload={"message": "Context compacted automatically."})
        yield RuntimeEvent(kind="context_summary", payload={"summary": "Earlier context."})
        yield RuntimeEvent(kind="assistant_delta", payload={"text": "Current reply."})
        yield RuntimeEvent(kind="completed")

    monkeypatch.setattr(main.service, "events", events)
    response = TestClient(main.app).get("/runs/run-1/events")

    assert response.status_code == 200
    body = response.text
    assert body.index("event: context_compacted") < body.index("event: context_summary")
    assert body.index("event: context_summary") < body.index("event: assistant_delta")
    assert body.index("event: assistant_delta") < body.index("event: completed")
    assert body.rstrip().endswith("event: end\ndata: {}")
