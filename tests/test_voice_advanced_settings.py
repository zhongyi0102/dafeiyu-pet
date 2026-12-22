# -*- coding: utf-8 -*-
"""Stage 18A: Voiceprint Lock (13A) & Offline Wake Word (13B) config & settings tests."""

from __future__ import annotations

import os
import struct

import pytest

os.environ["DFY_TEST_MODE"] = "1"


def _make_pcm16(seconds: float = 2.0, sample_rate: int = 16000, value: int = 1200) -> bytes:
    n = int(seconds * sample_rate)
    return struct.pack("<" + "h" * n, *([value] * n))


def test_defaults_include_voice_security_flags():
    from petcore.config.defaults import default_config

    voice_cfg = default_config()["voice"]
    assert voice_cfg["wake_word_enabled"] is False
    assert voice_cfg["speaker_lock_enabled"] is False


@pytest.mark.parametrize(
    ("wake_in", "lock_in", "wake_exp", "lock_exp"),
    [
        (True, True, True, True),
        (True, False, True, False),
        (False, True, False, True),
        (False, False, False, False),
        ("true", 1, False, False),
        (None, "yes", False, False),
    ],
)
def test_validate_pet_preserves_voice_security_flags(wake_in, lock_in, wake_exp, lock_exp):
    from petcore.config.defaults import _default_voice_cfg
    from petcore.config.validate_pet import _migrate_voice_cfg

    migrated = _migrate_voice_cfg(
        {"wake_word_enabled": wake_in, "speaker_lock_enabled": lock_in},
        _default_voice_cfg(),
    )
    assert migrated["wake_word_enabled"] is wake_exp
    assert migrated["speaker_lock_enabled"] is lock_exp


def test_format_voice_security_status_enrolled_and_unenrolled(tmp_path, monkeypatch):
    monkeypatch.setenv("DFY_TEST_MODE", "1")
    monkeypatch.setenv("DFY_APP_DIR", str(tmp_path))

    from petcore.settings.voice_advanced import format_voice_security_status
    from petcore.voice.speaker_verify import SpeakerVoiceprintLock
    from petcore.voice import wake_word

    kws_dir = tmp_path / "kws-zh"
    monkeypatch.setattr(wake_word, "default_kws_model_dir", lambda: str(kws_dir))

    # 1. Unenrolled + KWS dir missing
    st0 = format_voice_security_status(str(tmp_path))
    assert st0["enrolled"] is False
    assert st0["kws_ready"] is False
    assert "未录入" in st0["status_text"]
    assert "未安装" in st0["status_text"]

    # 2. Enroll voiceprint + create KWS dir
    kws_dir.mkdir(parents=True, exist_ok=True)
    lock = SpeakerVoiceprintLock(
        app_dir=str(tmp_path),
        extractor=lambda samples, sr: [0.6, 0.8, 0.0, 0.0],
    )
    lock.enroll_pcm16(_make_pcm16(2.0), sample_rate=16000)

    st1 = format_voice_security_status(str(tmp_path))
    assert st1["enrolled"] is True
    assert st1["kws_ready"] is True
    assert "已录入" in st1["status_text"]
    assert "已就绪" in st1["status_text"]

    # 3. Clear voiceprint -> back to unenrolled
    assert lock.clear_voiceprint() is True
    st2 = format_voice_security_status(str(tmp_path))
    assert st2["enrolled"] is False
    assert st2["kws_ready"] is True
    assert "未录入" in st2["status_text"]
