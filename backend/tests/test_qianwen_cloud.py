from pathlib import Path

from app.qianwen_cloud import QIANWEN_CLOUD_API_BASE_URL, normalize_qianwen_cloud_api_base_url
from app.qianwen_cloud import QIANWEN_CLOUD_BEIJING_API_BASE_URL
from app.store import SCHEMA_VERSION, Store


def test_native_endpoint_and_compatible_endpoint_normalize_paths_without_changing_region_host():
    unprefixed_aliases = (
        "https://maas.qianwenaiapi.com",
        "https://maas.qianwenaiapi.com/",
        "https://maas.qianwenaiapi.com/compatible-mode/v1",
        "https://maas.qianwenaiapi.com/v1",
    )
    beijing_aliases = (
        "https://cn-beijing.maas.qianwenaiapi.com",
        "https://cn-beijing.maas.qianwenaiapi.com/compatible-mode/v1/",
        "https://cn-beijing.maas.qianwenaiapi.com/api/v1",
    )

    assert {normalize_qianwen_cloud_api_base_url(alias) for alias in unprefixed_aliases} == {
        QIANWEN_CLOUD_API_BASE_URL,
    }
    assert {normalize_qianwen_cloud_api_base_url(alias) for alias in beijing_aliases} == {
        QIANWEN_CLOUD_BEIJING_API_BASE_URL,
    }


def test_beijing_host_is_preserved_as_a_distinct_configured_endpoint():
    endpoint = "https://cn-beijing.maas.qianwenaiapi.com"

    assert normalize_qianwen_cloud_api_base_url(endpoint) == f"{endpoint}/api/v1"


def test_native_request_urls_are_reduced_to_the_qianwen_cloud_api_base():
    image_endpoint = "https://maas.qianwenaiapi.com/api/v1/services/aigc/multimodal-generation/generation"
    video_endpoint = "https://cn-beijing.maas.qianwenaiapi.com/api/v1/services/aigc/video-generation/video-synthesis"

    assert normalize_qianwen_cloud_api_base_url(image_endpoint) == QIANWEN_CLOUD_API_BASE_URL
    assert normalize_qianwen_cloud_api_base_url(video_endpoint) == QIANWEN_CLOUD_BEIJING_API_BASE_URL


def test_other_regions_and_providers_keep_their_host():
    singapore = "https://ap-southeast-1.maas.qianwenaiapi.com"
    custom_provider = "https://gateway.example.com/compatible-mode/v1"

    assert normalize_qianwen_cloud_api_base_url(singapore) == f"{singapore}/api/v1"
    assert normalize_qianwen_cloud_api_base_url(custom_provider) == custom_provider


def test_qianwen_endpoints_are_normalized_during_store_migration(tmp_path: Path):
    database = tmp_path / "state" / "foundation.sqlite3"
    store = Store(database)
    store.ensure_default_audio_transcription_profiles()
    assert [profile["id"] for profile in store.audio_transcription_profiles()] == ["audio-qianwen"]
    store.save_audio_transcription_profile({
        "id": "audio-siliconflow",
        "name": "SiliconFlow",
        "base_url": "https://api.siliconflow.cn/v1",
        "model": "FunAudioLLM/SenseVoiceSmall",
        "api_key_env": "HYPERAGENT_SILICONFLOW_ASR_API_KEY",
        "language": "zh",
        "protocol": "openai_compatible",
        "is_active": True,
    })
    store.ensure_default_image_generation_profile()
    store.ensure_default_video_generation_profiles()
    store.conn.execute(
        "UPDATE audio_transcription_profiles SET base_url = ? WHERE id = ?",
        ("https://maas.qianwenaiapi.com/compatible-mode/v1", "audio-qianwen"),
    )
    store.conn.execute(
        "UPDATE image_generation_profiles SET base_url = ? WHERE id = ?",
        ("https://cn-beijing.maas.qianwenaiapi.com/compatible-mode/v1", "image-qianwen-cloud"),
    )
    store.conn.execute(
        "UPDATE video_generation_profiles SET base_url = ? WHERE id = ?",
        ("https://cn-beijing.maas.qianwenaiapi.com", "video-qianwen-cloud"),
    )
    store.conn.execute("PRAGMA user_version = 54")
    store.conn.commit()
    store.close()

    migrated = Store(database)
    assert [profile["id"] for profile in migrated.audio_transcription_profiles()] == ["audio-qianwen"]
    assert migrated.active_audio_transcription_profile()["id"] == "audio-qianwen"
    assert migrated.audio_transcription_profile("audio-qianwen")["base_url"] == "https://maas.qianwenaiapi.com/api/v1"
    assert migrated.image_generation_profile("image-qianwen-cloud")["base_url"] == "https://cn-beijing.maas.qianwenaiapi.com/api/v1"
    assert migrated.video_generation_profile("video-qianwen-cloud")["base_url"] == "https://cn-beijing.maas.qianwenaiapi.com/api/v1"
    assert migrated.conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
    migrated.close()


def test_profile_selection_migration_chooses_one_default_and_enables_realtime_speech(tmp_path: Path):
    database = tmp_path / "state" / "selection.sqlite3"
    store = Store(database)
    store.ensure_default_audio_transcription_profiles()
    store.ensure_default_video_understanding_profiles()
    store.ensure_default_ocr_profiles()
    store.ensure_default_image_generation_profile()
    store.ensure_default_video_generation_profiles()
    store.ensure_default_podcast_generation_profile()
    store.save_realtime_speech_profile({"is_active": False})
    for table in (
        "audio_transcription_profiles", "video_understanding_profiles", "ocr_profiles",
        "image_generation_profiles", "video_generation_profiles", "podcast_generation_profiles",
    ):
        store.conn.execute(f"UPDATE {table} SET is_active = 0")
    store.conn.execute("UPDATE image_generation_profiles SET is_active = 1 WHERE id = 'image-qianwen-cloud'")
    store.conn.execute("UPDATE video_generation_profiles SET is_active = 1 WHERE id = 'video-bytedance'")
    store.conn.execute("UPDATE realtime_speech_profiles SET is_active = 0")
    store.conn.execute("PRAGMA user_version = 56")
    store.conn.commit()
    store.close()

    migrated = Store(database)
    expected_defaults = {
        "audio_transcription_profiles": "audio-qianwen",
        "video_understanding_profiles": "video-qianwen-omni",
        "ocr_profiles": "ocr-qwen-35",
        "image_generation_profiles": "image-qianwen-cloud",
        "video_generation_profiles": "video-bytedance",
        "podcast_generation_profiles": "podcast-volcengine",
    }
    for table, expected_id in expected_defaults.items():
        rows = migrated.conn.execute(f"SELECT id FROM {table} WHERE is_active = 1").fetchall()
        assert [row["id"] for row in rows] == [expected_id]
    assert migrated.realtime_speech_profile()["is_active"] == 1
    migrated.close()
