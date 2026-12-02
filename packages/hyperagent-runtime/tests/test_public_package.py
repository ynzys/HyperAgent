from dataclasses import asdict
from datetime import UTC, datetime

import hyperagent_runtime as runtime


def test_public_contracts_are_importable_without_desktop_modules() -> None:
    assert runtime.__version__ == "0.3.0a0"
    assert not any(name.startswith(("app.", "tauri", "frontend")) for name in __import__("sys").modules)


def test_config_requires_an_explicit_data_root(tmp_path) -> None:
    config = runtime.RuntimeConfig(data_dir=tmp_path / "runtime")
    assert config.data_dir == tmp_path / "runtime"


def test_run_event_contract_has_replay_sequence_and_safe_fields() -> None:
    event = runtime.RunEvent(
        run_id="run-1",
        sequence=4,
        event_type="message.delta",
        created_at=datetime.now(UTC),
        data={"text": "hello"},
    )
    assert asdict(event)["sequence"] == 4
    assert "thread_id" not in asdict(event)
