# -*- coding: utf-8 -*-
"""test_pure_logic.py — 纯逻辑函数测试（无 Qt、无副作用）。

覆盖「判定类」函数——它们决定了一轮对话走哪条分支，
判错了会导致：该唱歌的走了文字、该静音的走了语音、
情绪标签漏进气泡。都是实际修过 bug 的地方。

被测：
  pet_voice.is_sing_request / is_cover_request   语音意图判定
  petcore.consts.split_emotion_tag               情绪标签剥离
  petcore.humanize.*                             拟人化（去标记/分条）
"""
import pytest

from petcore.voice import tts as V


# ============================================================
# is_sing_request：这轮是不是要求「唱/念出来」
# ============================================================

class TestIsSingRequest:
    """判定「要不要走语音」的第一道门。

    错了的后果：用户说「唱首歌」却只出文字气泡，或用户随口
    提一句「语音」就莫名其妙出声。
    """

    @pytest.mark.parametrize("text", [
        "唱首歌给我听",
        "唱一首指纹",
        "来一首歌",
        "哼一段",
        "念一下这句话",
        "用语音说晚安",
        "语言说晚上好",
    ])
    def test_明确要求语音_应返回True(self, text):
        assert V.is_sing_request(text) is True

    @pytest.mark.parametrize("text", [
        "今天天气不错",          # 完全无关
        "帮我看看这个代码",      # 无关
        "",                      # 空
        None,                    # None
    ])
    def test_无关内容_应返回False(self, text):
        assert V.is_sing_request(text) is False

    @pytest.mark.parametrize("text", [
        "语音呢",                # 问功能在哪
        "怎么没声音",            # 问故障
        "语音怎么用",            # 问用法
        "在哪里设置语音",        # 问设置
        "为什么没有语音",
        "语音功能在哪",
    ])
    def test_疑问句_不应误判为点歌(self, text):
        """用户是在问「语音功能怎么用」，不是点歌。

        这是实际踩过的坑：早期版本一看到「语音」就出声，
        用户问「语音怎么开」也会被念出来。
        """
        assert V.is_sing_request(text) is False

    @pytest.mark.parametrize("text", [
        "能唱一首指纹吗",        # 疑问句式，但明确点歌
        "可以来一首吗",
        "能不能唱个歌",
    ])
    def test_明确点歌的疑问句_应放行(self, text):
        """带「唱一首/来一首」的问句是在点歌，不是问功能。"""
        assert V.is_sing_request(text) is True

    def test_多段文本拼接(self):
        """is_sing_request(*texts) 支持多段拼接。"""
        assert V.is_sing_request("你好", "唱首歌") is True
        assert V.is_sing_request("你好", "今天不错") is False


# ============================================================
# is_cover_request：是不是要求「唱歌」（走翻唱流水线）
# ============================================================

class TestIsCoverRequest:
    """区分「唱歌」和「说话」。

    错了的后果：用户说「念一下这首诗」却触发翻唱流水线（慢且怪），
    或说「唱首歌」却只走普通 TTS（没有旋律）。
    """

    @pytest.mark.parametrize("text", [
        "唱首歌",
        "唱一首指纹",
        "来一首",
        "翻唱一首",
        "哼一段",
    ])
    def test_唱歌请求_应返回True(self, text):
        assert V.is_cover_request(text) is True

    @pytest.mark.parametrize("text", [
        "念一下这句话",          # 是说话，不是唱歌
        "用语音说晚安",          # 同上
        "语言说晚上好",
        "今天天气不错",
    ])
    def test_说话请求_不应判为唱歌(self, text):
        assert V.is_cover_request(text) is False

    def test_唱歌与说话是包含关系(self):
        """唱歌请求一定也是语音请求（is_sing_request 包含 sing+speak）。"""
        assert V.is_sing_request("唱首歌") is True
        assert V.is_cover_request("唱首歌") is True
        # 反过来不成立
        assert V.is_sing_request("念一下") is True
        assert V.is_cover_request("念一下") is False


# ============================================================
# split_emotion_tag：情绪标签剥离
# ============================================================

class TestSplitEmotionTag:
    """把 [emo:happy] 这类标记从正文剥离。

    错了的后果：情绪标签漏进气泡、历史、记忆，用户看到
    一堆「[emo:happy]」乱码，且模型下一轮会学着输出它。
    """

    def test_行尾标签(self):
        from petcore.consts import split_emotion_tag
        text, emo = split_emotion_tag("今天好开心[emo:happy]")
        assert text == "今天好开心"
        assert emo == "happy"

    def test_行首标签(self):
        from petcore.consts import split_emotion_tag
        text, emo = split_emotion_tag("[emo:sad]有点难过")
        assert text == "有点难过"
        assert emo == "sad"

    def test_无标签(self):
        from petcore.consts import split_emotion_tag
        text, emo = split_emotion_tag("普通的一句话")
        assert text == "普通的一句话"
        assert emo == ""

    def test_空文本(self):
        from petcore.consts import split_emotion_tag
        assert split_emotion_tag("") == ("", "")
        assert split_emotion_tag(None) == ("", "")

    def test_多个标签取最后一个(self):
        """模型偶尔会输出多个标签，取最后一个（最靠近结尾的意图）。"""
        from petcore.consts import split_emotion_tag
        text, emo = split_emotion_tag("[emo:happy]好的[emo:gentle]")
        assert text == "好的"
        assert emo == "gentle"

    def test_未知情绪名被忽略(self):
        """不在白名单里的情绪名不认，但仍要从正文剥掉标签。"""
        from petcore.consts import split_emotion_tag
        text, emo = split_emotion_tag("你好[emo:不存在的情绪]")
        assert "emo:" not in text
        assert emo == ""

    def test_标签独占一行时不留空行(self):
        from petcore.consts import split_emotion_tag
        text, emo = split_emotion_tag("第一行\n[emo:happy]\n")
        assert text == "第一行"
        assert emo == "happy"
