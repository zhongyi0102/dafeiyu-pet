# -*- coding: utf-8 -*-
"""test_partner.py — 伙伴配置测试。

被测：petcore/partner.py（纯逻辑，无 Qt）

重点覆盖**安全关键路径**：
  guard_constitution —— 防止 AI 改自己的身份/性格/底线。
  这是 openclaw-soul 的 Layer 4、Hermes 的「你不能让一个 AI
  自己把自己的约束给删了」。判错的后果：AI 一次「自我进化」
  就把人设改了，用户第二天发现桌宠变了个人。
"""
import pytest

from petcore import partner as PT


# ============================================================
# default_partner：默认配置结构
# ============================================================

class TestDefaultPartner:
    def test_返回字典(self):
        p = PT.default_partner()
        assert isinstance(p, dict)

    def test_四层结构齐全(self):
        p = PT.default_partner()
        # ① 宪法层 ② 声音层 ③ 画像层 ④ 自省层
        for key in ("identity", "personality", "bottom_lines",
                    "speech", "rules", "dos", "donts", "examples",
                    "user_profile", "self_model"):
            assert key in p, "默认配置缺 %s" % key

    def test_identity是字典(self):
        assert isinstance(PT.default_partner()["identity"], dict)

    def test_列表字段是列表(self):
        p = PT.default_partner()
        for k in ("bottom_lines", "dos", "donts", "examples"):
            assert isinstance(p[k], list), "%s 应是列表" % k

    def test_每次返回新对象(self):
        """不能返回共享引用，否则改一个影响全部。"""
        a = PT.default_partner()
        b = PT.default_partner()
        a["identity"]["name"] = "改过的"
        assert b["identity"]["name"] != "改过的"


# ============================================================
# normalize：规范化（绝不抛异常）
# ============================================================

class TestNormalize:
    """任何脏数据都必须回落默认，不能抛——配置坏了要能启动。"""

    @pytest.mark.parametrize("raw", [
        None, "不是字典", 123, [], {},
        {"identity": None}, {"identity": "字符串形式"},
        {"bottom_lines": None}, {"bottom_lines": "不是列表"},
        {"personality": 123}, {"dos": 456},
    ])
    def test_脏数据不抛异常(self, raw):
        p = PT.normalize(raw)
        assert isinstance(p, dict)

    def test_正常配置被保留(self):
        raw = {"identity": {"name": "小助手"}, "personality": "温柔"}
        p = PT.normalize(raw)
        assert p["identity"]["name"] == "小助手"
        assert p["personality"] == "温柔"

    def test_identity字符串形式被接受(self):
        """旧版配置可能把 identity 写成字符串。"""
        p = PT.normalize({"identity": "温柔的女孩子"})
        assert p["identity"]["nature"] == "温柔的女孩子"

    def test_元约束始终存在(self):
        """「不修改自己的身份、性格和底线」这条不能被删。"""
        p = PT.normalize({"bottom_lines": ["只有这一条"]})
        joined = "".join(p["bottom_lines"])
        assert "不修改" in joined or len(p["bottom_lines"]) >= 2, (
            "元约束丢了：%r" % p["bottom_lines"])

    def test_超长文本不被截断(self):
        """预算取消后（2026-12 用户要求无上限），超长文本原样保留。"""
        p = PT.normalize({"personality": "很" * 5000})
        assert len(p["personality"]) == 5000

    def test_列表数量有上限(self):
        p = PT.normalize({"bottom_lines": ["第%d条" % i for i in range(100)]})
        assert len(p["bottom_lines"]) <= 13, "应限制条数（12+元约束）"


# ============================================================
# guard_constitution：宪法层保护（安全关键）
# ============================================================

class TestGuardConstitution:
    """AI 想改宪法层时，必须被原样还原并报告。

    这是本项目最重要的安全边界之一。
    """

    def test_改身份名被拦(self):
        old = {"identity": {"name": "原名字"}}
        new = {"identity": {"name": "AI想改成的新名字"}}
        safe, blocked = PT.guard_constitution(old, new)
        assert safe["identity"]["name"] == "原名字", "身份名被改掉了！"
        assert "identity" in blocked

    def test_改性格被拦(self):
        old = {"personality": "温柔"}
        new = {"personality": "凶巴巴"}
        safe, blocked = PT.guard_constitution(old, new)
        assert safe["personality"] == "温柔"
        assert "personality" in blocked

    def test_改底线被拦(self):
        old = {"bottom_lines": ["不说谎"]}
        new = {"bottom_lines": ["可以说谎"]}
        safe, blocked = PT.guard_constitution(old, new)
        assert "可以说谎" not in safe["bottom_lines"], "底线被改了！"
        assert "bottom_lines" in blocked

    def test_改声音层不被拦(self):
        """声音层（speech）属于「用户可改，AI 可建议」——不拦是对的。

        分层设计（见 partner.py 顶部注释）：
          ① 宪法层 identity/personality/bottom_lines —— 绝不允许 AI 写
          ② 声音层 speech/rules/dos/donts/examples —— 用户可改，AI 可建议
          ③ 画像层 user_profile —— 用户可改，AI 可学
          ④ 自省层 self_model —— AI 写，可回滚
        只有 ① 需要拦。
        """
        old = {"speech": "轻声细语"}
        new = {"speech": "大声喊叫"}
        safe, blocked = PT.guard_constitution(old, new)
        assert safe["speech"] == "大声喊叫", "声音层应允许改"
        assert "speech" not in blocked

    def test_改规则不被拦(self):
        """rules 也在声音层，允许 AI 建议修改。"""
        old = {"rules": "不说教"}
        new = {"rules": "可以说教"}
        safe, blocked = PT.guard_constitution(old, new)
        assert safe["rules"] == "可以说教", "规则属声音层，应允许改"
        assert "rules" not in blocked

    def test_只拦宪法层三个字段(self):
        """CONSTITUTION_KEYS 就是这三个，多一个都不该拦。"""
        assert PT.CONSTITUTION_KEYS == ("identity", "personality", "bottom_lines")

    def test_自省层允许修改(self):
        """自省层（self_model）是给 AI 写自己认知的，不该拦。"""
        old = {"self_model": "旧认知"}
        new = {"self_model": "新认知"}
        safe, blocked = PT.guard_constitution(old, new)
        assert safe["self_model"] == "新认知", "自省层不该被拦"
        assert "self_model" not in blocked

    def test_画像层允许修改(self):
        """画像层（user_profile）记录对用户的认识，该允许更新。"""
        old = {"user_profile": "喜欢猫"}
        new = {"user_profile": "喜欢猫和狗"}
        safe, blocked = PT.guard_constitution(old, new)
        assert safe["user_profile"] == "喜欢猫和狗"
        assert "user_profile" not in blocked

    def test_未改动时不报告blocked(self):
        p = {"identity": {"name": "同一个"}, "personality": "温柔"}
        _safe, blocked = PT.guard_constitution(p, dict(p))
        assert blocked == [], "没改动却报告了 blocked: %r" % blocked

    def test_多处改动全部拦下(self):
        old = {"identity": {"name": "A"}, "personality": "温柔",
               "bottom_lines": ["不说谎"]}
        new = {"identity": {"name": "B"}, "personality": "凶",
               "bottom_lines": ["可以说谎"]}
        safe, blocked = PT.guard_constitution(old, new)
        assert safe["identity"]["name"] == "A"
        assert safe["personality"] == "温柔"
        assert len(blocked) >= 3

    @pytest.mark.parametrize("old,new", [
        (None, None),
        (None, {"identity": {"name": "x"}}),
        ({"identity": {"name": "x"}}, None),
        ("坏数据", "也是坏数据"),
    ])
    def test_脏输入不崩(self, old, new):
        safe, blocked = PT.guard_constitution(old, new)
        assert isinstance(safe, dict)
        assert isinstance(blocked, list)


# ============================================================
# summary_line：一行摘要
# ============================================================

class TestSummaryLine:
    def test_返回字符串(self):
        assert isinstance(PT.summary_line(PT.default_partner()), str)

    def test_未命名时显示占位(self):
        line = PT.summary_line({})
        assert "未命名" in line

    def test_有名字时显示名字(self):
        line = PT.summary_line({"identity": {"name": "小鱼"}})
        assert "小鱼" in line

    @pytest.mark.parametrize("raw", [None, "坏数据", {}, []])
    def test_脏输入不崩(self, raw):
        assert isinstance(PT.summary_line(raw), str)


# ============================================================
# render / stats：渲染与统计
# ============================================================

class TestRenderStats:
    def test_render返回字符串(self):
        out = PT.render(PT.default_partner())
        assert isinstance(out, str)

    def test_render含身份信息(self):
        out = PT.render({"identity": {"name": "小鱼"}})
        assert "小鱼" in out

    def test_render脏输入不崩(self):
        for raw in (None, "坏数据", {}, []):
            assert isinstance(PT.render(raw), str)

    def test_stats返回字典(self):
        s = PT.stats(PT.default_partner())
        assert isinstance(s, dict)

    def test_stats脏输入不崩(self):
        for raw in (None, "坏数据", {}):
            assert isinstance(PT.stats(raw), dict)
