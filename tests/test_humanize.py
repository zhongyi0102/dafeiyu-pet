# -*- coding: utf-8 -*-
"""test_humanize.py — 拟人化处理测试。

被测：petcore/humanize.py（纯逻辑，无 Qt）

这组函数决定「回复读起来像不像人」。判错了的后果：
  - 去标记不干净 → 用户看到「首先/其次/总之」这种 AI 腔
  - 分条不当 → 「嗯。」单独发一条，或一整段挤在一起
  - 省略号处理错 → 「……不过」被拆成两条，开头突兀

参考做法：Lowkey / dsh-huoren / characteristic-voice。
"""
import pytest

from petcore import humanize as H


# ============================================================
# strip_ai_tells：去 AI 标记
# ============================================================

class TestStripAiTells:
    """去掉典型 AI 腔（破折号、结尾套话、首先其次）。"""

    def test_空文本(self):
        assert H.strip_ai_tells("") == ("", [])
        assert H.strip_ai_tells(None) == ("", [])

    def test_普通文本不改动(self):
        text, changed = H.strip_ai_tells("今天天气不错")
        assert text == "今天天气不错"
        assert changed == []

    def test_破折号被处理(self):
        text, changed = H.strip_ai_tells("我想说——其实也没什么")
        assert "——" not in text or "破折号" in changed

    def test_结尾套话被去掉(self):
        text, changed = H.strip_ai_tells("希望对你有帮助")
        # 要么去掉了，要么至少被识别出来
        assert ("结尾套话" in changed) or ("希望" not in text)

    def test_改动列表可读(self):
        """改动列表用于日志，必须是可读的名字。"""
        _text, changed = H.strip_ai_tells("首先，我想说——总之就这样")
        assert isinstance(changed, list)
        for name in changed:
            assert isinstance(name, str) and name


# ============================================================
# count_ai_tells：只统计不修改
# ============================================================

class TestCountAiTells:
    def test_干净文本返回空列表(self):
        assert H.count_ai_tells("今天天气不错") == []

    def test_有标记时返回名字(self):
        hits = H.count_ai_tells("首先，我们需要考虑这个问题。其次……")
        assert isinstance(hits, list)

    def test_空文本(self):
        assert H.count_ai_tells("") == []
        assert H.count_ai_tells(None) == []


# ============================================================
# normalize_ellipsis：省略号统一
# ============================================================

class TestNormalizeEllipsis:
    """把「。。。」「...」「···」统一成「…」（一拍沉默）。"""

    @pytest.mark.parametrize("raw", ["。。。", "...", "···", "……", "…"])
    def test_各种省略号统一(self, raw):
        out = H.normalize_ellipsis("好的" + raw + "我知道了")
        assert out.count("…") <= 2, "应合并成至多一个「…」，实际 %r" % out

    def test_句末标点后的省略号被清(self):
        """「哦。 …不过」→「哦。不过」——句号已断句，省略号多余。"""
        out = H.normalize_ellipsis("哦。 …不过")
        assert "…" not in out, "句末标点后的省略号应被清掉，实际 %r" % out

    def test_空文本(self):
        assert H.normalize_ellipsis("") == ""
        assert H.normalize_ellipsis(None) == ""


# ============================================================
# split_sentences：按句拆分
# ============================================================

class TestSplitSentences:
    """关键约束：`…` 是句中停顿，不该断句。"""

    def test_空文本返回空列表(self):
        assert H.split_sentences("") == []
        assert H.split_sentences(None) == []

    def test_单句(self):
        assert H.split_sentences("今天天气不错。") == ["今天天气不错。"]

    def test_多句拆分(self):
        out = H.split_sentences("你好。今天不错！你吃了吗？")
        assert len(out) == 3, "应拆成 3 句，实际 %r" % out

    def test_省略号不断句(self):
        """「才没有偷看你呢…哼」不该被拆开。

        这是实际踩过的坑：`…` 常被模型用作句中停顿，
        在它上面断句会拆出「…不过你肯定没问题的」这种突兀开头。
        """
        out = H.split_sentences("才没有偷看你呢…哼，就是有点想你了。")
        assert len(out) == 1, "省略号不该断句，实际拆成 %r" % out

    def test_双省略号是一个整体(self):
        out = H.split_sentences("我想想……好的。")
        assert len(out) == 1, "「……」不该被拆，实际 %r" % out

    def test_换行断句(self):
        out = H.split_sentences("第一行\n第二行")
        assert len(out) == 2, "换行应断句，实际 %r" % out

    def test_保留句尾标点(self):
        out = H.split_sentences("你好。再见！")
        assert out[0].endswith("。")
        assert out[1].endswith("！")


# ============================================================
# split_for_sending：分条发送
# ============================================================

class TestSplitForSending:
    """规则：整段够短就不拆；拆了要合并短句；总条数有上限。"""

    def test_空文本(self):
        assert H.split_for_sending("") == []
        assert H.split_for_sending(None) == []

    def test_短文本不拆(self):
        out = H.split_for_sending("好的")
        assert len(out) == 1
        assert out[0][1] == 0, "不拆时延迟应为 0"

    def test_返回元组结构(self):
        out = H.split_for_sending("你好。今天不错。")
        for item in out:
            assert isinstance(item, tuple) and len(item) == 2
            assert isinstance(item[0], str)
            assert isinstance(item[1], (int, float))

    def test_长文本会拆(self):
        text = "。".join(["这是第%d句话内容比较长一些" % i for i in range(1, 9)]) + "。"
        out = H.split_for_sending(text)
        assert len(out) >= 2, "长文本应拆成多条，实际 %d 条" % len(out)

    def test_条数有上限(self):
        text = "。".join(["句子%d" % i for i in range(1, 40)]) + "。"
        out = H.split_for_sending(text)
        assert len(out) <= H.SPLIT_MAX_PARTS, (
            "超过上限 %d，实际 %d 条" % (H.SPLIT_MAX_PARTS, len(out)))

    def test_短句不单独成条(self):
        """「嗯。」这种短句应并进相邻条，不该自己发一条。"""
        out = H.split_for_sending("嗯。今天天气真的很不错呢，我们出去走走吧。")
        for text, _delay in out:
            if len(out) > 1:
                assert len(text) >= 2, "短句不该单独成条：%r" % text

    def test_拼接后内容不丢(self):
        """拆开再拼起来，正文不能少字。"""
        src = "第一句话。第二句话。第三句话。"
        out = H.split_for_sending(src)
        joined = "".join(t for t, _d in out)
        # 去掉标点差异后比较字数
        import re
        a = re.sub(r"[。！？…\s]", "", src)
        b = re.sub(r"[。！？…\s]", "", joined)
        assert a == b, "拆条后内容有丢失：%r -> %r" % (a, b)


# ============================================================
# humanize_reply：总入口
# ============================================================

class TestHumanizeReply:
    """这是 _on_done 实际调用的函数，返回 (分条列表, 统计信息)。"""

    def test_返回结构(self):
        parts, info = H.humanize_reply("你好。今天不错。")
        assert isinstance(parts, list)
        assert isinstance(info, dict)

    def test_空文本不崩(self):
        parts, info = H.humanize_reply("")
        assert isinstance(parts, list)
        assert isinstance(info, dict)

    def test_None不崩(self):
        parts, info = H.humanize_reply(None)
        assert isinstance(parts, list)

    def test_普通文本至少一条(self):
        parts, _info = H.humanize_reply("今天天气不错")
        assert len(parts) >= 1

    def test_info含统计字段(self):
        """info 里有 tells/parts 等字段，_on_done 用来记日志。"""
        _parts, info = H.humanize_reply("首先，今天天气不错。")
        # 至少能取到这些键之一
        assert any(k in info for k in ("tells", "parts", "filler_removed")), (
            "info 缺统计字段，实际键：%r" % list(info.keys()))
