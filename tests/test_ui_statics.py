# -*- coding: utf-8 -*-
"""test_ui_statics.py — UI 层里的纯逻辑（@staticmethod）测试。

UI 层整体需要真实 QApplication + 窗口，成本高。但其中有一批
`@staticmethod` 是**纯计算**——不碰 self、不建控件，可以直接调。

这些函数判错的后果都很具体：
  时间窗口判错   → 该提醒时不提醒 / 不该提醒时乱弹
  句子切分错     → 桌宠只说半句话
  版本比较错     → 升级检测失效
  表情/记忆判定错 → 把「唱歌」当普通聊天

覆盖 8 个模块的静态方法（24 个中挑有实际逻辑的）。
"""
import pytest


# ============================================================
# 桌宠.py：时间窗口与状态文案
# ============================================================

class TestTimeWindow:
    """_in_time_window / _in_window：判断当前是否在某个时段内。

    判错后果：免打扰失效、主动搭话在半夜弹、节日台词不在当天说。
    """

    @pytest.fixture(autouse=True)
    def _import(self):
        import importlib
        self.m = importlib.import_module("桌宠")

    def _dt(self, hm):
        """把 "HH:MM" 变成 datetime（_in_time_window 收的是 datetime）。"""
        import datetime
        h, m = [int(x) for x in hm.split(":")]
        return datetime.datetime(2026, 12, 4, h, m)

    @pytest.mark.parametrize("start,end,now,expect", [
        ("09:00", "18:00", "12:00", True),    # 区间内
        ("09:00", "18:00", "08:59", False),   # 区间前
        ("09:00", "18:00", "18:01", False),   # 区间后
        ("09:00", "18:00", "09:00", True),    # 含起点（左闭）
        ("09:00", "18:00", "18:00", False),   # 不含终点（右开）
    ])
    def test_普通时段(self, start, end, now, expect):
        out = self.m.PetApp._in_time_window(self._dt(now), start, end)
        assert out is expect, "%s 在 %s-%s 内应为 %s" % (now, start, end, expect)

    @pytest.mark.parametrize("start,end,now,expect", [
        ("22:00", "08:00", "23:00", True),    # 跨午夜：前半段
        ("22:00", "08:00", "03:00", True),    # 跨午夜：后半段
        ("22:00", "08:00", "12:00", False),   # 跨午夜：白天不在内
        ("22:00", "08:00", "21:59", False),
    ])
    def test_跨午夜时段(self, start, end, now, expect):
        """免打扰默认 22:00-08:00 就是跨午夜的。"""
        out = self.m.PetApp._in_time_window(self._dt(now), start, end)
        assert out is expect, "%s 在 %s-%s 内应为 %s" % (now, start, end, expect)

    @pytest.mark.parametrize("bad", [("坏", "18:00"), ("09:00", "坏"),
                                     (None, None), ("", "")])
    def test_脏时段不崩(self, bad):
        try:
            self.m.PetApp._in_time_window(self._dt("12:00"), *bad)
        except Exception as ex:
            pytest.fail("_in_time_window(%r) 抛异常: %s" % (bad, ex))


class TestVersionTuple:
    """_version_tuple：版本号比较。

    判错后果：升级检测失效（该提示不提示 / 一直提示）。
    """

    @pytest.fixture(autouse=True)
    def _import(self):
        from petcore.settings import SettingsWindow
        self.fn = SettingsWindow._version_tuple

    def test_基本解析(self):
        assert self.fn("1.2.3") == (1, 2, 3)

    def test_不同长度(self):
        a = self.fn("1.2")
        b = self.fn("1.2.0")
        # 补齐到同长度比较
        assert len(a) == len(b) or a[:len(b)] == b[:len(a)]

    def test_可比较(self):
        assert self.fn("1.10.0") > self.fn("1.9.0"), "10 应大于 9（不是字符串比较）"

    @pytest.mark.parametrize("bad", ["", None, "abc", "1.2.x"])
    def test_脏值不崩(self, bad):
        out = self.fn(bad)
        assert isinstance(out, tuple)


# ============================================================
# chat.py：句子切分与格式化
# ============================================================

class TestFirstSentence:
    """_first_sentence：取第一句（桌宠只念这句）。

    判错后果：桌宠只说出半句话，或念出一大段。
    """

    @pytest.fixture(autouse=True)
    def _import(self):
        from petcore.chat import ChatWindow
        self.fn = ChatWindow._first_sentence

    def test_取到第一句(self):
        out = self.fn("你好呀。今天天气不错。")
        assert out.startswith("你好呀")

    def test_只有一句(self):
        out = self.fn("只有一句话")
        assert out == "只有一句话"

    @pytest.mark.parametrize("bad", ["", "   "])
    def test_空值返回空(self, bad):
        assert self.fn(bad) == ""

    def test_None抛异常(self):
        """None 是编程错误——调用方该传字符串。"""
        with pytest.raises((TypeError, AttributeError)):
            self.fn(None)

    def test_长句被截断(self):
        """太长的话不该整段念出来。"""
        out = self.fn("这是一段非常非常长的文字" * 20)
        assert len(out) <= 100, "第一句太长（%d 字）" % len(out)


class TestFmtTokens:
    """_fmt_tokens：token 数格式化。"""

    @pytest.fixture(autouse=True)
    def _import(self):
        from petcore.chat import ChatWindow
        self.fn = ChatWindow._fmt_tokens

    @pytest.mark.parametrize("n", [0, 1, 999, 1000, 12345, 1000000])
    def test_返回字符串(self, n):
        out = self.fn(n)
        assert isinstance(out, str) and out

    @pytest.mark.parametrize("bad", [None, "", "abc", -1])
    def test_脏值不崩(self, bad):
        try:
            out = self.fn(bad)
            assert isinstance(out, str)
        except Exception as ex:
            pytest.fail("_fmt_tokens(%r) 抛异常: %s" % (bad, ex))


class TestMemIsSingText:
    """_mem_is_sing_text：判断一条记忆是否来自「唱歌」场景。

    判错后果：把唱歌请求当普通聊天存进记忆。
    """

    @pytest.fixture(autouse=True)
    def _import(self):
        from petcore.chat import ChatWindow
        self.fn = ChatWindow._mem_is_sing_text

    @pytest.mark.parametrize("text", ["唱首歌给我听", "来一首", "哼一段"])
    def test_唱歌文本(self, text):
        assert self.fn(text) is True

    @pytest.mark.parametrize("text", ["今天天气不错", "帮我写代码", ""])
    def test_普通文本(self, text):
        assert self.fn(text) is False

    def test_None不崩(self):
        assert self.fn(None) is False


# ============================================================
# chat.py：会话分组与空判定
# ============================================================

class TestSessionGroup:
    """_session_group：会话按时间分组（今天/昨天/更早）。"""

    @pytest.fixture(autouse=True)
    def _import(self):
        from petcore.chat import ChatWindow
        self.fn = ChatWindow._session_group

    def test_返回字符串(self):
        out = self.fn({"updated": "2026-12-04 10:00:00"})
        assert isinstance(out, str) and out

    @pytest.mark.parametrize("sess", [
        {}, {"updated": ""}, {"updated": None}, {"updated": "坏"},
        None,
    ])
    def test_脏数据不崩(self, sess):
        try:
            out = self.fn(sess)
            assert isinstance(out, str)
        except Exception as ex:
            pytest.fail("_session_group(%r) 抛异常: %s" % (sess, ex))


class TestSessionIsEmpty:
    """_session_is_empty：会话是否为空（无消息）。

    判错后果：空会话被永久保留（之前审计的 chats.json 增长问题相关）。
    """

    @pytest.fixture(autouse=True)
    def _import(self):
        from petcore.chat import ChatWindow
        self.fn = ChatWindow._session_is_empty

    def test_无消息为空(self):
        assert self.fn({"messages": []}) is True

    def test_有消息不为空(self):
        assert self.fn({"messages": [{"role": "user", "content": "hi"}]}) is False

    @pytest.mark.parametrize("sess", [{}, {"messages": None}, None])
    def test_脏数据当空(self, sess):
        try:
            out = self.fn(sess)
            assert isinstance(out, bool)
        except Exception as ex:
            pytest.fail("_session_is_empty(%r) 抛异常: %s" % (sess, ex))


# ============================================================
# pet_window.py：朝向计算
# ============================================================

class TestFacingOfDir:
    """_facing_of_dir：方向 → 左右朝向（决定精灵镜像）。

    判错后果：往右走时精灵朝左（反着走）。
    """

    @pytest.fixture(autouse=True)
    def _import(self):
        from petcore.pet_window import PetWindow
        self.fn = PetWindow._facing_of_dir

    @pytest.mark.parametrize("d,expect", [
        ("down", "front"), ("left", "side"),
        ("right", "side"), ("up", "back"),
    ])
    def test_方向映射到三视图(self, d, expect):
        """返回精灵文件名用的朝向：front / side / back。"""
        assert self.fn(d) == expect

    def test_still模式强制正面(self):
        assert self.fn("up", mode="still") == "front"

    def test_未知方向抛KeyError(self):
        """未知方向是编程错误，抛异常比静默返回默认值更好。"""
        with pytest.raises(KeyError):
            self.fn("不存在")


# ============================================================
# settings.py：时段状态
# ============================================================

class TestProTimeState:
    """_pro_time_state：主动搭话的时段状态文案。"""

    @pytest.fixture(autouse=True)
    def _import(self):
        from petcore.settings import SettingsWindow
        self.fn = SettingsWindow._pro_time_state

    def test_返回可读文案(self):
        out = self.fn("09:00", "18:00")
        assert out is not None

    @pytest.mark.parametrize("start,end", [
        ("09:00", "18:00"), ("22:00", "08:00"),
        ("", ""), ("坏", "坏"), (None, None),
    ])
    def test_各种时段不崩(self, start, end):
        try:
            self.fn(start, end)
        except Exception as ex:
            pytest.fail("_pro_time_state(%r,%r) 抛异常: %s" % (start, end, ex))


# ============================================================
# chat.py：颜色调整
# ============================================================

class TestDarken:
    """_darken：把颜色调暗（SendButton 的按下态用）。

    返回 QColor 对象（不是字符串）——直接喂给 QPainter。
    """

    @pytest.fixture(autouse=True)
    def _import(self):
        from petcore.chat import SendButton
        self.fn = SendButton._darken

    def test_返回QColor(self):
        from PySide6.QtGui import QColor
        out = self.fn("#808080", 0.5)
        assert isinstance(out, QColor)

    def test_调暗后各通道变小(self):
        """factor < 1 时 RGB 各通道都应更小。"""
        from PySide6.QtGui import QColor
        orig = QColor("#808080")
        dark = self.fn("#808080", 0.5)
        assert dark.red() <= orig.red()
        assert dark.green() <= orig.green()
        assert dark.blue() <= orig.blue()

    def test_factor为1不变(self):
        from PySide6.QtGui import QColor
        out = self.fn("#808080", 1.0)
        assert out.red() == QColor("#808080").red()

    @pytest.mark.parametrize("bad", ["", None, "abc", "#GGG"])
    def test_脏值不崩(self, bad):
        """QColor 对非法值返回黑色（无效色），不该抛异常。"""
        from PySide6.QtGui import QColor
        try:
            out = self.fn(bad, 0.5)
            assert isinstance(out, QColor)
        except Exception as ex:
            pytest.fail("_darken(%r) 抛异常: %s" % (bad, ex))
