import truststore

from runtime_entry import _configure_platform_ssl


def test_runtime_uses_macos_system_certificate_store(monkeypatch):
    calls = []
    monkeypatch.setattr(truststore, "inject_into_ssl", lambda: calls.append(True))
    monkeypatch.setattr("runtime_entry.sys.platform", "darwin")

    _configure_platform_ssl()

    assert calls == [True]


def test_runtime_keeps_default_ssl_context_on_other_platforms(monkeypatch):
    calls = []
    monkeypatch.setattr(truststore, "inject_into_ssl", lambda: calls.append(True))
    monkeypatch.setattr("runtime_entry.sys.platform", "win32")

    _configure_platform_ssl()

    assert calls == []
