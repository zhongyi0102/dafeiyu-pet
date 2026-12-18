# -*- coding: utf-8 -*-
"""test_chat_turn.py — 聊天轮次的判定与收尾逻辑。

被测：petcore/chat_requests.py 的 ChatRequestDomain（纯 mixin，无 Qt 继承）

重点覆盖**本轮实际修过的时序 bug**：
  _turn_is_sing 原先只在一轮结束时赋值、从不重置，
  导致流式阶段（_on_chunk）读到上一轮的残留值 →
  上轮唱歌、这轮普通聊天时，流式会误判成非语音模式去建文字气泡，
  收尾再删，最终出现「语音条=2 文字气泡=3」的错乱。

做法：不建真 ChatWindow，用最小假 self 直接调 mixin 方法。
"""
import pytest

from petcore.chat.requests import ChatRequestDomain


class FakeSelf(ChatRequestDomain):
    """最小假 self：只放被测方法会用到的属性。"""

    def __init__(self, voice_cfg=None):
        self.pet = _FakePet(voice_cfg or {})
        self._turn_is_sing = False
        self.current_text = ""
        self.current_bubble = None
        self._n_chunk = 0
        self._voice_round_mark = 0
        self.messages = []


class _FakePet:
    def __init__(self, voice_cfg):
        self._voice = dict(voice_cfg)

    def voice_cfg(self):
        return dict(self._voice)


# ============================================================
# _resolve_turn_is_sing：轮次开始时的判定
# ============================================================

class TestResolveTurnIsSing:
    """这是修复「从不重置」bug 时新增的方法，必须和收尾判定同源。"""

    def test_唱歌请求判为True(self):
        s = FakeSelf()
        assert s._resolve_turn_is_sing("唱首歌") is True

    def test_普通聊天判为False(self):
        s = FakeSelf()
        assert s._resolve_turn_is_sing("今天天气不错") is False

    @pytest.mark.parametrize("text", ["", None])
    def test_空输入不崩(self, text):
        s = FakeSelf()
        assert s._resolve_turn_is_sing(text) is False

    def test_与收尾判定同源(self):
        """轮次开始时算的，和 _done_prepare_text 里算的必须一致。

        这是 bug 的核心：两处曾各自独立判断，导致分叉。
        """
        from petcore.voice import tts as V
        s = FakeSelf()
        for text in ("唱首歌", "念一下", "今天不错", "语音呢"):
            begin = s._resolve_turn_is_sing(text)
            end = V.is_sing_request(text)
            assert begin == end, "「%s」判定分叉：开始=%s 收尾=%s" % (
                text, begin, end)


# ============================================================
# _is_voice_reply_mode：流式阶段的分支判定
# ============================================================

class TestIsVoiceReplyMode:
    """流式阶段（_on_chunk）靠它决定要不要建文字气泡。"""

    def test_开关开且非唱歌_走语音模式(self):
        s = FakeSelf({"chat_voice_reply": True})
        s._turn_is_sing = False
        assert s._is_voice_reply_mode() is True

    def test_开关关_走文字模式(self):
        s = FakeSelf({"chat_voice_reply": False})
        s._turn_is_sing = False
        assert s._is_voice_reply_mode() is False

    def test_唱歌时永远不走纯语音模式(self):
        """唱歌要「语音条 + 文字」两者都有，不能只出语音。"""
        s = FakeSelf({"chat_voice_reply": True})
        s._turn_is_sing = True
        assert s._is_voice_reply_mode() is False

    def test_voice_cfg异常时安全回落(self):
        """pet.voice_cfg() 抛异常时不能崩，按文字模式处理。"""

        class _BadPet:
            def voice_cfg(self):
                raise RuntimeError("配置坏了")

        s = FakeSelf()
        s.pet = _BadPet()
        s._turn_is_sing = False
        assert s._is_voice_reply_mode() is False


# ============================================================
# _done_prepare_text：收尾文本预处理
# ============================================================

class TestDonePrepareText:
    """剥情绪标签、空文本兜底、判唱歌、读开关。"""

    def test_剥情绪标签(self):
        s = FakeSelf()
        r = s._done_prepare_text("你好[emo:happy]", "普通提问")
        assert r["full"] == "你好"
        assert r["emotion"] == "happy"

    def test_空文本兜底(self):
        s = FakeSelf()
        r = s._done_prepare_text("", "提问")
        assert r["full"] == "（这轮没有返回内容）"

    def test_None文本兜底(self):
        s = FakeSelf()
        r = s._done_prepare_text(None, "提问")
        assert r["full"] == "（这轮没有返回内容）"

    def test_纯空白文本兜底(self):
        s = FakeSelf()
        r = s._done_prepare_text("   \n\t  ", "提问")
        assert r["full"] == "（这轮没有返回内容）"

    def test_唱歌判定并同步到实例(self):
        s = FakeSelf()
        r = s._done_prepare_text("好的", "唱首歌")
        assert r["is_sing"] is True
        assert s._turn_is_sing is True, "必须同步到 _turn_is_sing"

    def test_读语音回复开关(self):
        s = FakeSelf({"chat_voice_reply": True})
        r = s._done_prepare_text("回复", "提问")
        assert r["voice_reply_mode"] is True

    def test_开关关闭(self):
        s = FakeSelf({"chat_voice_reply": False})
        r = s._done_prepare_text("回复", "提问")
        assert r["voice_reply_mode"] is False

    def test_返回结构完整(self):
        s = FakeSelf()
        r = s._done_prepare_text("x", "y")
        for key in ("full", "emotion", "is_sing", "voice_reply_mode"):
            assert key in r, "返回值缺 %s" % key


# ============================================================
# _done_humanize：拟人化处理
# ============================================================

class TestDoneHumanize:
    """去 AI 标记 + 填充音规整 + 分条。"""

    def test_至少返回一条(self):
        s = FakeSelf()
        parts = s._done_humanize("这是一句回复")
        assert len(parts) >= 1

    def test_返回元组结构(self):
        s = FakeSelf()
        parts = s._done_humanize("测试")
        for p in parts:
            assert isinstance(p, tuple) and len(p) == 2, "每项应是 (文本, 延迟)"

    def test_空文本不崩(self):
        s = FakeSelf()
        parts = s._done_humanize("")
        assert len(parts) >= 1

    def test_None不崩(self):
        s = FakeSelf()
        parts = s._done_humanize(None)
        assert len(parts) >= 1


# ============================================================
# 回归：本轮修的时序 bug
# ============================================================

class TestTurnIsSingResetRegression:
    """回归测试：_turn_is_sing 必须每轮重置。

    bug 场景：上一轮唱歌（_turn_is_sing=True），
    这一轮普通聊天，如果没重置，流式阶段会误判成唱歌 →
    走文字气泡路径 → 收尾再删 → 气泡数量错乱。
    """

    def test_上一轮唱歌不影响下一轮判定(self):
        s = FakeSelf({"chat_voice_reply": True})
        # 模拟上一轮唱歌结束
        s._turn_is_sing = True
        # 新一轮：轮次开始时应重置
        s._turn_is_sing = s._resolve_turn_is_sing("今天天气不错")
        assert s._turn_is_sing is False, "上一轮的唱歌状态残留了"
        # 因此这轮应走纯语音模式
        assert s._is_voice_reply_mode() is True

    def test_普通轮次后再唱歌能正确识别(self):
        s = FakeSelf({"chat_voice_reply": True})
        s._turn_is_sing = s._resolve_turn_is_sing("今天不错")
        assert s._turn_is_sing is False
        s._turn_is_sing = s._resolve_turn_is_sing("唱首歌")
        assert s._turn_is_sing is True
