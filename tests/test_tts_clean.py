# -*- coding: utf-8 -*-
"""test_tts_clean.py — TTS 前置净化与语音分支拟人化。

## 背景（2026-12）

用户配置 `chat_voice_reply=True`（语音回复），但审计发现：

  1. `_done_humanize` 只在**文字分支**被调用，语音分支完全跳过
     —— 开着语音时 AI 腔调原样念出来（"作为一个AI助手…"）
  2. 语音合成前没有任何净化
     —— `*叹气*`、`（微笑）`、`**粗体**`、emoji 被逐字念出

## 借鉴来源

Open-LLM-VTuber（15k stars）的 tts_preprocessor 思路：
**只影响念出来的音频，不影响气泡显示、聊天历史、模型记忆**。

关键设计：括号用深度计数处理嵌套，不用正则
（正则处理不了 `（她笑了（很开心））`）。

## 这组测试锁住

  1. tts_clean 各类标记的净化效果
  2. 嵌套括号正确处理
  3. 净化后为空时回退原文（不能没声音）
  4. 语音分支确实调了 _done_humanize
  5. chat_audio 确实在合成前调了 tts_clean
"""
import io
import os
import re
import sys

import pytest

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE not in sys.path:
    sys.path.insert(0, BASE)

from petcore import humanize as H


# ============================================================
# 星号动作
# ============================================================

class TestAsterisks:
    @pytest.mark.parametrize("src,expect", [
        ("*叹气* 唉，好累", "唉，好累"),
        ("**注意**：很重要", "很重要"),
        ("***强调***内容", "内容"),
        ("她说*笑了笑*然后走了", "她说然后走了"),
    ])
    def test_去星号动作(self, src, expect):
        assert H.tts_clean(src) == expect

    def test_不误伤正常星号(self):
        """单个星号（乘法）不该被当动作删掉内容。"""
        out = H.tts_clean("2*3=6")
        assert "2" in out and "3" in out


# ============================================================
# 括号（含嵌套）
# ============================================================

class TestBrackets:
    @pytest.mark.parametrize("src,expect", [
        ("（微笑）你回来啦", "你回来啦"),
        ("[动作] 他说", "他说"),
        ("<旁白> 继续", "继续"),
        ("【旁白】她转身", "她转身"),
    ])
    def test_去各类括号内容(self, src, expect):
        assert H.tts_clean(src) == expect

    def test_嵌套括号(self):
        """正则处理不了嵌套，必须用深度计数。"""
        out = H.tts_clean("（她笑了（很开心））你好呀")
        assert out == "你好呀", out

    def test_三层嵌套(self):
        out = H.tts_clean("（外（中（内）））剩下")
        assert out == "剩下", out

    def test_括号里的正文不该误删(self):
        """只有成对括号才删；落单的括号保留内容。"""
        out = H.tts_clean("他（我）来了")
        assert "来了" in out


# ============================================================
# Markdown
# ============================================================

class TestMarkdown:
    def test_去代码块(self):
        out = H.tts_clean("```python\nprint(1)\n```\n代码解释")
        assert "print" not in out
        assert "代码解释" in out

    def test_行内代码保留内容(self):
        out = H.tts_clean("用 `print` 输出")
        assert "print" in out

    def test_去标题井号(self):
        out = H.tts_clean("# 标题\n正文")
        assert "#" not in out
        assert "标题" in out

    def test_去引用符号(self):
        out = H.tts_clean("> 引用的话")
        assert ">" not in out
        assert "引用的话" in out

    def test_去列表符号(self):
        out = H.tts_clean("- 第一项\n- 第二项")
        assert "-" not in out
        assert "第一项" in out

    def test_链接留文字(self):
        out = H.tts_clean("[点这里](https://x.com) 看看")
        assert "点这里" in out
        assert "https" not in out


# ============================================================
# emoji
# ============================================================

class TestEmoji:
    def test_去emoji(self):
        out = H.tts_clean("🎵 唱给你听 🎵")
        assert "🎵" not in out
        assert "唱给你听" in out

    def test_去多种emoji(self):
        out = H.tts_clean("开心😊😊 又难过😢")
        assert "😊" not in out and "😢" not in out
        assert "开心" in out and "难过" in out


# ============================================================
# 边界
# ============================================================

class TestEdgeCases:
    def test_正常文本原样返回(self):
        src = "正常的回复，没有任何标记。"
        assert H.tts_clean(src) == src

    def test_空文本返回空(self):
        assert H.tts_clean("") == ""
        assert H.tts_clean(None) == ""

    def test_全被清空时回退原文(self):
        """不能让 TTS 收到空串——会出现「没声音」的怪现象。"""
        src = "（微笑）"
        assert H.tts_clean(src) == ""
        assert H.tts_clean_or_raw(src) == src

    def test_清理后不留连标点(self):
        out = H.tts_clean("你好，，世界")
        assert "，，" not in out

    def test_不误伤正文标点(self):
        out = H.tts_clean("你好，世界。")
        assert "，" in out and "。" in out

    def test_嵌套星号加括号(self):
        out = H.tts_clean("*（叹气）* 嵌套")
        assert out == "嵌套", out


# ============================================================
# 接线检查
# ============================================================

class TestWiring:
    def _src(self, rel):
        return io.open(os.path.join(BASE, rel), encoding="utf-8").read()

    def test_语音分支调了done_humanize(self):
        """语音模式（chat_voice_reply=True）下 AI 腔调不能被跳过。"""
        src = self._src("petcore/chat/stream_handler.py")
        # 在 is_sing or voice_reply_mode 分支里应有 _done_humanize
        idx = src.find("if is_sing or voice_reply_mode:")
        assert idx > 0, "找不到语音分支"
        seg = src[idx:idx + 900]
        assert "_done_humanize" in seg, (
            "语音分支没有调 _done_humanize，AI 腔调会被原样念出来")

    def test_合成前调了净化(self):
        """chat_audio 合成前必须过 _tts_speak_text。

        注意：净化逻辑被抽成了独立方法（`_gen_voice_bubble` 有 100 行预算），
        所以不能按行号找 tts_clean——要验证的是**调用关系**：
        work() 里先取 _tts_speak_text，再拿它去 make_voice_file。
        """
        src = self._src("petcore/chat/audio.py")
        # 1) 有净化方法
        assert "def _tts_speak_text" in src, "没有 _tts_speak_text 方法"
        # 2) work() 里先取净化结果
        i = src.find("def work():")
        assert i > 0, "找不到 work()"
        seg = src[i:i + 700]
        assert "_tts_speak_text(text)" in seg, (
            "work() 里没调 _tts_speak_text")
        # 3) 拿净化结果去合成，不是拿原文
        assert "make_voice_file(speak_text" in seg, (
            "合成用的是原文而不是净化结果，净化没生效")

    def test_净化方法内部用tts_clean(self):
        src = self._src("petcore/chat/audio.py")
        i = src.find("def _tts_speak_text")
        assert i > 0
        seg = src[i:i + 900]
        assert "tts_clean_or_raw" in seg, (
            "_tts_speak_text 没调 humanize.tts_clean_or_raw")

    def test_净化失败有兜底(self):
        src = self._src("petcore/chat/audio.py")
        assert "TTS 净化失败" in src, "净化失败没有兜底日志"

    def test_不影响气泡文本(self):
        """净化只给 TTS 用，emit 回去的仍是原文。"""
        src = self._src("petcore/chat/audio.py")
        # emit 的最后一个参数应是 text（原文）而不是 speak_text
        m = re.search(r"_voice_ready\.emit\([^)]*\)", src)
        assert m, "找不到 _voice_ready.emit"
        assert "speak_text" not in m.group(0), (
            "emit 回传了净化后的文本，气泡/历史会被改掉")
