# -*- coding: utf-8 -*-
"""test_dialogue_v2_phase1.py — Deep Dialogue Engine V2 Phase 1 隔离单元测试。"""
from __future__ import annotations

from types import SimpleNamespace

from petcore.chat import prompt_builder
from petcore.dialogue.context_builder import (
    V2_STATIC_RULES,
    assemble_messages,
    build_runtime_context,
    build_static_system,
    is_v2_context_enabled,
)
from petcore.dialogue.obs_masker import (
    compute_mask_epoch_boundary,
    fold_tool_observation,
    mask_history_by_epoch,
)
from petcore.dialogue.schema_sort import (
    canonical_json,
    prefix_fingerprint,
    sort_tool_schemas,
)


def test_sort_tool_schemas_and_prefix_fingerprint_deterministic():
    t1 = [
        {"type": "function", "function": {"name": "web_search", "parameters": {"b": 2, "a": 1}}},
        {"type": "function", "function": {"name": "get_weather", "parameters": {"z": 9, "c": 3}}},
    ]
    t2 = [
        {"function": {"parameters": {"c": 3, "z": 9}, "name": "get_weather"}, "type": "function"},
        {"function": {"parameters": {"a": 1, "b": 2}, "name": "web_search"}, "type": "function"},
    ]
    assert canonical_json(sort_tool_schemas(t1)) == canonical_json(sort_tool_schemas(t2))
    assert prefix_fingerprint("SYS_PROMPT", t1) == prefix_fingerprint("SYS_PROMPT", t2)
    assert prefix_fingerprint("SYS_PROMPT_A", t1) != prefix_fingerprint("SYS_PROMPT_B", t1)


def test_epoch_mask_boundary_advances_only_at_epoch():
    assert compute_mask_epoch_boundary(0, keep_recent_turns=2, epoch_size=2) == 0
    assert compute_mask_epoch_boundary(2, keep_recent_turns=2, epoch_size=2) == 0
    assert compute_mask_epoch_boundary(3, keep_recent_turns=2, epoch_size=2) == 0
    assert compute_mask_epoch_boundary(4, keep_recent_turns=2, epoch_size=2) == 2
    assert compute_mask_epoch_boundary(5, keep_recent_turns=2, epoch_size=2) == 2
    assert compute_mask_epoch_boundary(6, keep_recent_turns=2, epoch_size=2) == 4


def test_mask_history_by_epoch_preserves_recent_and_cache_stability():
    long_obs = '{"city": "重庆", "weather": "晴", "temp": "18°C", "detail": "' + ("x" * 200) + '"}'

    def _make_turns(n):
        msgs = []
        for i in range(n):
            msgs.append({"role": "user", "content": f"第{i}轮提问"})
            msgs.append({"role": "tool", "tool_name": "get_weather", "content": long_obs})
            msgs.append({"role": "assistant", "content": f"第{i}轮回答"})
        return msgs

    m4 = mask_history_by_epoch(_make_turns(4), keep_recent_turns=2, epoch_size=2, max_obs_chars=120)
    m5 = mask_history_by_epoch(_make_turns(5), keep_recent_turns=2, epoch_size=2, max_obs_chars=120)

    # 第 0、1 轮的工具输出被折叠为单行锚点
    assert m4[1]["content"].startswith("[tool:get_weather -> ")
    assert "重庆" in m4[1]["content"]
    assert len(m4[1]["content"]) < 120
    # 最近 2 轮（第 2、3 轮）保留原文
    assert m4[7]["content"] == long_obs
    assert m4[10]["content"] == long_obs
    # 第 5 轮时，前 4 轮消息序列与第 4 轮 100% 字节级一致（未击穿缓存）
    assert m5[: len(m4)] == m4


def test_fold_tool_observation_compact_single_line():
    folded = fold_tool_observation("get_weather", "多行\n内容\t很长" * 20)
    assert folded.startswith("[tool:get_weather -> ")
    assert "\n" not in folded


def test_context_builder_three_block_and_fallback(monkeypatch):
    static_sys = build_static_system("你是大肥鱼")
    assert V2_STATIC_RULES in static_sys
    assert build_static_system(static_sys) == static_sys

    rt = build_runtime_context(
        env_text="当前时间：2026-12-23 18:00",
        facts_text="city: 重庆",
        esm_tag="[ESM: warm/calm]",
    )
    assert rt.startswith("<runtime_context>") and rt.endswith("</runtime_context>")
    assert "当前时间" in rt and "重庆" in rt and "[ESM: warm/calm]" in rt

    msgs = assemble_messages(
        static_system=static_sys,
        history=[{"role": "user", "content": "你好"}],
        summary="之前聊过天气",
        runtime_context=rt,
    )
    assert msgs[0] == {"role": "system", "content": static_sys}
    assert msgs[1]["role"] == "system" and "之前聊过天气" in msgs[1]["content"]
    assert msgs[2] == {"role": "user", "content": "你好"}
    assert msgs[-1] == {"role": "user", "content": rt}

    monkeypatch.setenv("DIALOGUE_V2_CONTEXT", "0")
    assert is_v2_context_enabled() is False
    monkeypatch.setenv("DIALOGUE_V2_CONTEXT", "1")
    assert is_v2_context_enabled() is True


def test_prompt_builder_v2_keeps_system_prefix_stable(monkeypatch):
    monkeypatch.setenv("DIALOGUE_V2_CONTEXT", "1")
    mem_calls = []

    class _FakeMem:
        def block(self, query="", cfg=None, digest_text=""):
            mem_calls.append(query)
            return f"【可能相关的旧事】\n- 关于{query}的记忆"

        def system_content(self, base, query="", cfg=None, digest_text=""):
            return base + "\n" + self.block(query=query, cfg=cfg, digest_text=digest_text)

    class _FakeWin:
        def __init__(self, q):
            self.pet = SimpleNamespace(
                cfg={"context_inject": {"dynamic_env": True}, "city": "重庆"},
                memory=_FakeMem(),
                state=None,
            )
            self.messages = [{"role": "user", "content": q}]
            self.summary = ""
            self.summarized_upto = 0
            self._chat_runtime = {
                "persona_from_cfg": lambda cfg: "persona",
                "build_system_prompt": lambda *a, **k: "STATIC_SYSTEM_A",
                "APP_DIR": ".",
                "HISTORY_MSG_LIMIT": 20,
                "HISTORY_MSG_MIN": 4,
                "HISTORY_MSG_MAX": 40,
                "log": lambda *a, **k: None,
                "logging": SimpleNamespace(WARNING=30),
            }

        def _partner_cfg(self):
            return {}

        def _try_match_cached_cover(self, *a, **k):
            return None

        def _current_user_query(self):
            return self.messages[-1]["content"]

        def _cfg_with_semantic(self):
            return None

        def _digest_text(self):
            return ""

        def _prepare_system_and_weather(self, sys_text):
            return prompt_builder._prepare_system_and_weather(self, sys_text)

    m1 = prompt_builder._build_request_messages(_FakeWin("今天吃什么"))
    m2 = prompt_builder._build_request_messages(_FakeWin("明天天气如何"))
    # Block A 跨轮 100% 字节级一致，动态记忆进入末尾 <runtime_context>
    assert m1[0] == {"role": "system", "content": "STATIC_SYSTEM_A"}
    assert m2[0] == {"role": "system", "content": "STATIC_SYSTEM_A"}
    assert "<runtime_context>" in m1[-1]["content"]
    assert "今天吃什么" in m1[-1]["content"]
    assert "明天天气如何" in m2[-1]["content"]


def test_normal_voice_bubble_never_renders_music_note_slot():
    """普通对话语音条禁止把正文渲染进 🎵 歌名槽位，仅音乐/翻唱条才显示 🎵。"""
    from petcore.chat.voice_card import VoiceCardMixin

    class _FakeLabel:
        def __init__(self):
            self.text = ""
            self.tooltip = ""
            self.visible = False

        def setText(self, t):
            self.text = t

        def setToolTip(self, t):
            self.tooltip = t

        def show(self):
            self.visible = True

        def hide(self):
            self.visible = False

        def font(self):
            return None

    class _DummyBubble(VoiceCardMixin):
        def __init__(self, plain, song_src, is_music):
            self._plain = plain
            self._song_line_src = song_src
            self._is_music_voice = is_music
            self.voice_song_label = _FakeLabel()
            self._voice_card_max = 340

    # 普通对话语音条：即使 _song_line_src 被传入正文，也不得渲染 🎵 行
    normal = _DummyBubble(plain="", song_src="重庆今天晴，18度", is_music=False)
    normal._refresh_song_label()
    assert normal.voice_song_label.visible is False
    assert normal.voice_song_label.text == ""

    # 真正的音乐/翻唱条：显示 🎵 歌名
    music = _DummyBubble(plain="🎵 稻香 - 周杰伦", song_src="对这个世界如果你有太多的抱怨", is_music=True)
    music._refresh_song_label()
    assert music.voice_song_label.visible is True
    assert music.voice_song_label.text == "🎵 稻香 - 周杰伦"
