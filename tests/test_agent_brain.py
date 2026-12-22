# -*- coding: utf-8 -*-
"""pydantic-ai 意图大脑（petcore.chat.agent_brain）离线回归测试。"""
from types import SimpleNamespace

from petcore.chat import agent_brain, stream_handler


def test_strip_read_instruction_preserves_verbatim_quote():
    src = (
        "是的，亲爱的先生，我知天高任鸟飞，也知话说三遍淡如水。"
        "好吧，我祝你平安，也祝你幸福。读这段话"
    )
    out = agent_brain.strip_read_instruction(src)
    assert out == (
        "是的，亲爱的先生，我知天高任鸟飞，也知话说三遍淡如水。"
        "好吧，我祝你平安，也祝你幸福"
    )
    assert agent_brain.strip_read_instruction("用温柔语气帮我念一下：今天辛苦啦") == "今天辛苦啦"
    assert agent_brain.strip_read_instruction("我最近在读《三体》，好好看") == ""


def test_resolve_read_aloud_text_prefers_verbatim_user_body():
    user_msg = "人生路漫漫，我们应当不会再相见了。读这段话"
    # 即使模型在参数里改了几个字，source=current_user_message 也会优先采用用户原文
    resolved = agent_brain.resolve_read_aloud_text(
        "current_user_message",
        "人生路漫漫，我们应该不会再见面了",
        user_msg,
        [],
    )
    assert resolved == "人生路漫漫，我们应当不会再相见了"

    # source=previous_message 时未传 text 可回退上一条历史
    prev = agent_brain.resolve_read_aloud_text(
        "previous_message", "", "把刚才那句再念一遍", [("assistant", "晚安，早点睡呀")],
    )
    assert prev == "晚安，早点睡呀"


def test_run_agent_turn_triggers_read_aloud_without_leaking_chat_chunks():
    from pydantic_ai.messages import ModelResponse, TextPart, ToolCallPart
    from pydantic_ai.models.function import AgentInfo, DeltaToolCall, FunctionModel

    turn_idx = {"n": 0}

    async def fake_stream(messages, info: AgentInfo):
        turn_idx["n"] += 1
        if turn_idx["n"] == 1:
            yield {0: DeltaToolCall(
                name="read_aloud",
                json_args='{"source": "current_user_message", "text": "", "emotion": "sad"}',
                tool_call_id="call_1",
            )}
        else:
            yield ""

    async def fake_model(messages, info: AgentInfo):
        turn_idx["n"] += 1
        if turn_idx["n"] == 1:
            return ModelResponse(parts=[ToolCallPart(
                tool_name="read_aloud",
                args={"source": "current_user_message", "text": "", "emotion": "sad"},
                tool_call_id="call_1",
            )])
        return ModelResponse(parts=[TextPart(content="")])

    model = FunctionModel(fake_model, stream_function=fake_stream)
    chunks = []
    res = agent_brain.run_agent_turn(
        [
            {"role": "system", "content": "你是大肥鱼"},
            {"role": "user", "content": "从此山高路远，天涯海角。读这段话"},
        ],
        api_key="k",
        base_url="http://example/v1",
        model_name="m",
        on_chunk=chunks.append,
        model_override=model,
    )
    assert res.used_agent is True
    assert len(res.actions) == 1
    assert res.actions[0].kind == "read_aloud"
    assert res.actions[0].text == "从此山高路远，天涯海角"
    assert res.actions[0].emotion == "sad"
    assert chunks == []


def test_run_agent_turn_normal_chat_streams_chunks():
    from pydantic_ai.messages import ModelResponse, TextPart
    from pydantic_ai.models.function import AgentInfo, FunctionModel

    async def fake_stream(messages, info: AgentInfo):
        yield "你好"
        yield "呀！"

    async def fake_model(messages, info: AgentInfo):
        return ModelResponse(parts=[TextPart(content="你好呀！")])

    model = FunctionModel(fake_model, stream_function=fake_stream)
    chunks = []
    res = agent_brain.run_agent_turn(
        [
            {"role": "system", "content": "你是大肥鱼"},
            {"role": "user", "content": "我最近在读《三体》"},
        ],
        api_key="k",
        base_url="http://example/v1",
        model_name="m",
        on_chunk=chunks.append,
        model_override=model,
    )
    assert res.used_agent is True
    assert res.actions == []
    assert res.reply_text == "你好呀！"
    assert "".join(chunks) == "你好呀！"


def test_run_agent_turn_falls_back_on_multimodal_or_tool_error():
    # 多模态图片消息自动交回原有链路
    mm = agent_brain.run_agent_turn(
        [{"role": "user", "content": [{"type": "text", "text": "看图"}]}],
        api_key="k", base_url="http://example/v1", model_name="m",
    )
    assert mm.used_agent is False

    # 上游不支持 tools 抛错时无缝降级
    from pydantic_ai.models.function import AgentInfo, FunctionModel

    async def boom_stream(messages, info: AgentInfo):
        raise RuntimeError("tools not supported")
        yield ""

    async def boom(messages, info: AgentInfo):
        raise RuntimeError("tools not supported")

    res = agent_brain.run_agent_turn(
        [{"role": "user", "content": "你好"}],
        api_key="k", base_url="http://example/v1", model_name="m",
        model_override=FunctionModel(boom, stream_function=boom_stream),
    )
    assert res.used_agent is False
    assert "RuntimeError" in res.fallback_reason


def test_stream_handler_on_agent_action_read_aloud_triggers_tts():
    voiced = []
    bubbles = []

    class DummyChat:
        def __init__(self):
            self.busy = True
            self._pace_open = False
            self._pace_deferred = None
            self._turn_user_text = "祝你平安。读这段话"
            self.current_bubble = None
            self.current_text = ""
            self.messages = []
            self.pet = SimpleNamespace(set_work_state=lambda s: None)
            self._chat_runtime = {
                "log": lambda *a, **k: None,
                "time": SimpleNamespace(time=lambda: 123.0),
            }
            self.msg_layout = SimpleNamespace(count=lambda: 2)

        def _hide_typing(self):
            pass

        def _add_bubble(self, role, text):
            bubbles.append((role, text))

        def save_history(self):
            pass

        def _finish_busy(self):
            self.busy = False

        def _gen_voice_bubble(self, text, emotion=""):
            voiced.append((text, emotion))

    c = DummyChat()
    stream_handler._on_agent_action(
        c, "", {"kind": "read_aloud", "text": "祝你平安", "emotion": "sad", "reply_prefix": ""}, {},
    )
    assert voiced == [("祝你平安", "sad")]
    assert bubbles == []
    assert c._pending_voice_text == "祝你平安"
    assert c._pending_voice_is_sing is False
    assert c._turn_voice_mode is True
    assert c.busy is False


def test_agent_brain_registers_all_five_tools_and_dispatches():
    """验证其余 4 个工具（set_reminder/save_memory/sing_song/vision_tool）均可被 Agent 调度并短路返回。"""
    import json
    from pydantic_ai.messages import ModelResponse, TextPart
    from pydantic_ai.models.function import AgentInfo, DeltaToolCall, FunctionModel

    cases = [
        ("set_reminder", {"reminder_text": "提醒我30分钟后喝水", "reply_prefix": "好哒"}, "set_reminder", "提醒我30分钟后喝水", ""),
        ("save_memory", {"fact": "用户对芒果过敏", "reply_prefix": "记下啦"}, "save_memory", "用户对芒果过敏", ""),
        ("sing_song", {"song_name": "《晴天》"}, "sing_song", "晴天", ""),
        ("vision_tool", {"action": "ground", "target": "提交按钮"}, "vision_tool", "ground", "提交按钮"),
    ]
    for tool_name, args, exp_kind, exp_text, exp_target in cases:
        async def fake_stream(messages, info: AgentInfo, _tn=tool_name, _a=args):
            yield {0: DeltaToolCall(name=_tn, json_args=json.dumps(_a, ensure_ascii=False), tool_call_id="c1")}

        async def fake_model(messages, info: AgentInfo):
            return ModelResponse(parts=[TextPart(content="")])

        res = agent_brain.run_agent_turn(
            [{"role": "user", "content": "测试指令"}],
            api_key="k", base_url="http://example/v1", model_name="m",
            model_override=FunctionModel(fake_model, stream_function=fake_stream),
        )
        assert res.used_agent is True
        assert len(res.actions) == 1
        assert res.actions[0].kind == exp_kind
        assert res.actions[0].text == exp_text
        assert res.actions[0].target == exp_target


def test_stream_handler_dispatches_reminder_memory_sing_vision():
    reminded, memorized, noticed, bubbles, covers, visions = [], [], [], [], [], []

    class DummyChat:
        def __init__(self):
            self.busy = True
            self._pace_open = False
            self._pace_deferred = None
            self._turn_user_text = ""
            self.current_bubble = None
            self.current_text = ""
            self.messages = []
            self.pet = SimpleNamespace(
                cfg={},
                set_work_state=lambda s: None,
                handle_remind_chat=lambda expr: (reminded.append(expr) or True),
                memory=SimpleNamespace(add=lambda fact, cfg=None: memorized.append(fact)),
            )
            self._chat_runtime = {
                "log": lambda *a, **k: None,
                "logging": SimpleNamespace(WARNING=30),
                "time": SimpleNamespace(time=lambda: 123.0),
            }

        def _hide_typing(self):
            pass

        def _add_notice(self, text):
            noticed.append(text)

        def _add_bubble(self, role, text):
            bubbles.append((role, text))

        def save_history(self):
            pass

        def _finish_busy(self):
            self.busy = False

        def _try_match_cached_cover(self, u, q):
            return None

        def _gen_voice_bubble(self, text, sing_query="", emotion=""):
            covers.append((text, sing_query))

        def _run_vision_tool_async(self, act, target=""):
            visions.append((act, target))

    c = DummyChat()
    stream_handler._on_agent_action(c, "", {"kind": "set_reminder", "text": "30分钟后喝水", "reply_prefix": "到点叫你"}, {})
    assert reminded == ["30分钟后喝水"]
    assert "⏰ 已设置提醒" in noticed

    c.busy = True
    stream_handler._on_agent_action(c, "", {"kind": "save_memory", "text": "用户住重庆", "reply_prefix": "记住啦"}, {})
    assert memorized == ["用户住重庆"]
    assert "✅ 已记住：用户住重庆" in noticed

    c.busy = True
    stream_handler._on_agent_action(c, "", {"kind": "sing_song", "text": "晴天"}, {})
    assert covers == [("晴天", "晴天")]

    c.busy = True
    stream_handler._on_agent_action(c, "", {"kind": "vision_tool", "text": "ground", "target": "提交按钮"}, {})
    assert visions == [("ground", "提交按钮")]


def test_direct_read_aloud_short_circuits_without_network_or_token_limit():
    """回归：明确「正文。读这段话」必须 0ms 确定性直通 read_aloud，永不因思考模型 max_tokens=500 或 503 回退闲聊。"""
    msg = "是的，亲爱的先生，我知天高任鸟飞。好吧，我祝你平安，也祝你幸福。读这段话"
    res = agent_brain.run_agent_turn(
        [{"role": "user", "content": msg}],
        api_key="invalid", base_url="http://127.0.0.1:1/v1", model_name="thinking-model",
        max_tokens=500,
    )
    assert res.used_agent is True
    assert len(res.actions) == 1
    assert res.actions[0].kind == "read_aloud"
    assert res.actions[0].text == "是的，亲爱的先生，我知天高任鸟飞。好吧，我祝你平安，也祝你幸福"
    assert res.reply_text == ""

    # 普通聊天绝不能误触发直通朗读
    assert agent_brain.try_direct_read_aloud("我今天在读一本很有意思的书") is None
    assert agent_brain.try_direct_read_aloud("读啊") is None


def test_read_aloud_does_not_repeat_previous_on_creative_request():
    """回归：用户说「读一篇散文」时，不得因 source=previous_message 复读上一条历史消息。"""
    history = [("user", "是的，亲爱的先生，我知天高任鸟飞。读这段话")]
    assert agent_brain.resolve_read_aloud_text(
        "previous_message", "", "读一篇散文", history
    ) == ""
    # 明确指代上一条时仍正常复读
    assert "亲爱的先生" in agent_brain.resolve_read_aloud_text(
        "previous_message", "", "把刚才那段再读一遍", history
    )
    # 明确 custom 新创作时直接采用新正文
    assert agent_brain.resolve_read_aloud_text(
        "custom", "春风吹过江南岸。", "读一篇散文", history
    ) == "春风吹过江南岸。"



