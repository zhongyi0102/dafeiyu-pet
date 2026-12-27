# -*- coding: utf-8 -*-
"""test_wave3_mind_state.py — Wave 3 人格情绪单一快照与静态前缀不变性隔离单测。"""
import json
import os
from types import SimpleNamespace

import pytest

from petcore.dialogue import mind_state as ms
from petcore.dialogue.context_builder import build_runtime_context


def _esm(valence, arousal=0.4, affection=0.5, fatigue=0.15):
    return {
        "valence": valence,
        "arousal": arousal,
        "affection": affection,
        "fatigue": fatigue,
    }


def test_reconcile_mood_arbitration(monkeypatch):
    monkeypatch.setenv("DFY_TEST_MODE", "1")
    down = ms.reconcile_mind_state(
        esm_state=_esm(-0.5), life_arc_mood="playful",
    )
    assert down.instant_mood == "down"
    assert down.blended_mood == "down"
    assert "共情" in down.tone_guidance

    steady = ms.reconcile_mind_state(esm_state=_esm(0.0), life_arc_mood="rainy")
    assert steady.instant_mood == "steady"
    assert steady.blended_mood == "rainy"
    assert "听雨" in steady.tone_guidance

    playful = ms.reconcile_mind_state(esm_state=_esm(0.0), life_arc_mood="playful")
    assert playful.blended_mood == "playful"

    warm = ms.reconcile_mind_state(esm_state=_esm(0.6), life_arc_mood="steady")
    assert warm.instant_mood == "warm"
    assert warm.blended_mood == "warm"


def test_reconcile_intimacy_arbitration(monkeypatch):
    monkeypatch.setenv("DFY_TEST_MODE", "1")
    up = ms.reconcile_mind_state(
        esm_state=_esm(0.2),
        relationship_view={"stage_id": "stranger", "stage_title": "初识"},
        tactile_snapshot={"stage": "close", "affinity_score": 60},
    )
    assert up.intimacy_stage == "familiar"
    assert up.intimacy_title == "熟络"
    assert "轻松自然" in up.care_boundary

    hold = ms.reconcile_mind_state(
        esm_state=_esm(0.2),
        relationship_view={"stage_id": "close_partner", "stage_title": "贴心伙伴"},
        tactile_snapshot={"stage": "guarded", "affinity_score": 5},
    )
    assert hold.intimacy_stage == "close_partner"
    assert hold.intimacy_title == "贴心伙伴"
    assert hold.tactile_stage == "guarded"


def test_format_runtime_tag_truncation_safe(monkeypatch):
    monkeypatch.setenv("DFY_TEST_MODE", "1")
    st = ms.reconcile_mind_state(
        esm_state=_esm(-0.5),
        relationship_view={"stage_id": "close_partner", "stage_title": "贴心伙伴",
                          "anniversary_hint": "纪念日" * 80},
        tactile_snapshot={"stage": "close", "affinity_score": 70},
        life_arc_mood="rainy",
        life_arc_title="雨天" * 80,
    )
    tag = st.format_runtime_tag(max_chars=160)
    assert tag.startswith("[mind_state]")
    assert "\n" not in tag
    assert len(tag) <= 160
    assert "心情=低落" in tag
    assert "彩蛋=" not in tag and "近况=" not in tag

    short = st.format_runtime_tag(max_chars=24)
    assert len(short) <= 24
    assert "\n" not in short


def test_read_life_arc_and_build_mind_state_readonly(tmp_path, monkeypatch):
    monkeypatch.setenv("DFY_TEST_MODE", "1")
    monkeypatch.setenv("DFY_APP_DIR", str(tmp_path))
    app_dir = str(tmp_path)
    assert ms.read_life_arc_mood(app_dir) == ("", "")
    arc_dir = tmp_path / "memory"
    arc_dir.mkdir(parents=True, exist_ok=True)
    arc_path = arc_dir / "life_arc.json"
    arc_path.write_text(json.dumps({
        "entries": [
            {"mood": "calm", "title": "旧的一天"},
            {"mood": "rainy", "title": "窗边听雨"},
        ],
    }, ensure_ascii=False), encoding="utf-8")
    before = arc_path.read_bytes()
    assert ms.read_life_arc_mood(app_dir) == ("rainy", "窗边听雨")

    tac_dir = tmp_path / "data" / "memory"
    tac_dir.mkdir(parents=True, exist_ok=True)
    (tac_dir / "tactile_affinity.json").write_text(json.dumps({
        "stage": "close", "affinity_score": 62,
    }), encoding="utf-8")

    st = ms.build_companion_mind_state(
        app_dir,
        esm_state=_esm(0.0),
        relationship_view={"stage_id": "stranger", "stage_title": "初识"},
    )
    assert st.persistent_mood == "rainy"
    assert st.life_arc_title == "窗边听雨"
    assert st.intimacy_stage == "familiar"
    assert arc_path.read_bytes() == before

    missing_dir = tmp_path / "empty_app"
    st2 = ms.build_companion_mind_state(str(missing_dir), esm_state=_esm(0.0))
    assert st2.persistent_mood == "steady"
    assert not (missing_dir / "memory" / "life_arc.json").exists()


def test_build_runtime_context_mind_state_priority(monkeypatch):
    monkeypatch.setenv("DFY_TEST_MODE", "1")
    ctx = build_runtime_context(
        esm_tag="[esm] mood=happy",
        mind_state_tag="[mind_state] 心情=温暖",
        env_text="env-line",
    )
    assert ctx.startswith("<runtime_context>\n[mind_state] 心情=温暖")
    assert "[esm]" not in ctx
    assert "env-line" in ctx

    legacy = build_runtime_context(esm_tag="[esm] mood=happy", env_text="env-line")
    assert "[esm] mood=happy" in legacy
    assert "[mind_state]" not in legacy


def test_runtime_hooks_mind_state_and_fallback(tmp_path, monkeypatch):
    from petcore.dialogue import runtime_hooks as rh
    monkeypatch.setenv("DFY_TEST_MODE", "1")
    app_dir = str(tmp_path / "app")
    os.makedirs(app_dir, exist_ok=True)
    monkeypatch.setenv("DFY_APP_DIR", app_dir)
    rh.reset_runtime_hooks(app_dir)
    try:
        out = rh.build_turn_runtime_context(app_dir, "sess-1", "今天有点累")
        assert out["mind_state_tag"].startswith("[mind_state]")
        assert isinstance(out["mind_state"], dict)
        assert out["mind_state"].get("blended_mood")
        assert "esm_tag" in out and "partner_stage_tag" in out
        assert "[mind_state]" in out["runtime_context"]
        snap = rh.get_runtime_mind_state(app_dir)
        assert isinstance(snap, ms.CompanionMindState)

        monkeypatch.setenv("DFY_MIND_STATE_HOOK", "0")
        off = rh.build_turn_runtime_context(app_dir, "sess-1", "今天有点累")
        assert off["mind_state_tag"] == ""
        assert off["mind_state"] == {}
    finally:
        rh.reset_runtime_hooks(app_dir)


def test_current_arc_fallback_and_to_dict(tmp_path, monkeypatch):
    monkeypatch.setenv("DFY_TEST_MODE", "1")
    arc_dir = tmp_path / "memory"
    arc_dir.mkdir(parents=True, exist_ok=True)
    (arc_dir / "life_arc.json").write_text(json.dumps({
        "entries": [],
        "current_arc": {"mood": "playful", "title": "周末逛市集"},
    }, ensure_ascii=False), encoding="utf-8")
    assert ms.read_life_arc_mood(str(tmp_path)) == ("playful", "周末逛市集")

    st = ms.reconcile_mind_state(
        esm_state=SimpleNamespace(state=_esm(0.6)),
        life_arc_mood="playful",
        life_arc_title="周末逛市集",
        tactile_snapshot={"affinity_score": 20},
    )
    assert st.blended_mood == "warm_playful"
    assert st.tactile_stage == "warming"
    tag = st.format_runtime_tag(max_chars=160)
    assert "近况=周末逛市集" in tag
    assert len(tag) <= 160
    data = st.to_dict()
    assert data["blended_mood"] == "warm_playful"
    assert data["life_arc_title"] == "周末逛市集"


def _make_prompt_stub(tmp_path):
    rt = {
        "APP_DIR": str(tmp_path),
        "persona_from_cfg": lambda cfg: "大肥鱼",
        "build_system_prompt": lambda persona, partner, app_dir="", cfg=None: (
            "静态人设系统提示：" + persona
        ),
        "build_sing_hint": lambda q: "",
        "log": lambda *a, **k: None,
        "logging": SimpleNamespace(WARNING=30),
        "HISTORY_MSG_LIMIT": 20,
        "HISTORY_MSG_MIN": 4,
        "HISTORY_MSG_MAX": 40,
    }
    stub = SimpleNamespace(
        _chat_runtime=rt,
        pet=SimpleNamespace(cfg={}, memory=SimpleNamespace(block=lambda **kw: "")),
        messages=[{"role": "user", "content": "你好"}],
        summary="",
        summarized_upto=0,
        sessions=[],
        current_id="",
        _pending_voice_emotion_hint="",
        _pending_call_screen_images=[],
    )
    stub._partner_cfg = lambda: None
    stub._current_user_query = lambda: "你好"
    stub._cfg_with_semantic = lambda: None
    stub._digest_text = lambda: ""
    stub._try_match_cached_cover = lambda user_text, sing_query="": None
    return stub


def test_static_system_prefix_invariant_across_moods(tmp_path, monkeypatch):
    import petcore.chat.prompt_builder as pb
    from petcore.dialogue import runtime_hooks as rh

    monkeypatch.setenv("DFY_TEST_MODE", "1")
    monkeypatch.setenv("DFY_APP_DIR", str(tmp_path))
    monkeypatch.setenv("DIALOGUE_V2_CONTEXT", "1")

    tags = iter([
        "[mind_state] 心情=低落(即时=down/常态=steady) | 活力=quiet",
        "[mind_state] 心情=温暖俏皮(即时=warm/常态=playful) | 活力=lively",
    ])

    def fake_runtime_context(app_dir, session_id, user_query, extra_context="", **kw):
        return {
            "facts_text": "",
            "esm_tag": "[esm] mood=happy",
            "mind_state_tag": next(tags),
            "style_hint": "",
            "intent_hint": "",
            "topic_spine": "",
        }

    monkeypatch.setattr(rh, "build_turn_runtime_context", fake_runtime_context)
    stub = _make_prompt_stub(tmp_path)

    first = pb._build_request_messages(stub)
    second = pb._build_request_messages(stub)

    assert first[0]["role"] == "system"
    assert second[0]["role"] == "system"
    assert first[0]["content"] == second[0]["content"]
    assert first[0]["content"].encode("utf-8") == second[0]["content"].encode("utf-8")
    assert "[mind_state]" not in first[0]["content"]
    for msgs, expect in (
        (first, "心情=低落"),
        (second, "心情=温暖俏皮"),
    ):
        last = msgs[-1]
        assert last["role"] == "user"
        assert "<runtime_context>" in last["content"]
        assert "[mind_state]" in last["content"]
        assert expect in last["content"]
        assert "[esm]" not in last["content"]


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
