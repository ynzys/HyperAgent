from app.config_migration import migrate_desktop_configuration
from app.store import Store


def test_config_migration_accepts_desktop_database_without_realtime_speech_table(tmp_path):
    source_root = tmp_path / "desktop"
    destination_root = tmp_path / "web"
    source = Store(source_root / "foundation.sqlite3")
    destination = Store(destination_root / "foundation.sqlite3")
    try:
        source.ensure_default_audio_transcription_profiles()
        source.save_audio_transcription_profile({
            "id": "audio-siliconflow",
            "name": "SiliconFlow",
            "base_url": "https://api.siliconflow.cn/v1",
            "model": "FunAudioLLM/SenseVoiceSmall",
            "api_key_env": "HYPERAGENT_SILICONFLOW_ASR_API_KEY",
            "language": "zh",
            "protocol": "openai_compatible",
        })
        source.conn.execute("DROP TABLE realtime_speech_profiles")
        source.conn.commit()
        report = migrate_desktop_configuration(source_root, destination_root, dry_run=True)
        assert report.table_rows["realtime_speech_profiles"] == 0
    finally:
        source.conn.close()
        destination.conn.close()

    migrate_desktop_configuration(source_root, destination_root)
    migrated = Store(destination_root / "foundation.sqlite3")
    assert [profile["id"] for profile in migrated.audio_transcription_profiles()] == ["audio-qianwen"]
    migrated.close()
