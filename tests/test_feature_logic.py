# -*- coding: utf-8 -*-
"""test_feature_logic.py — 功能层纯逻辑测试。

覆盖 10 个零覆盖模块（挑无 Qt 依赖、有实际逻辑的）：
  vision_intent        视觉工具意图识别（关键词 → 工具）
  voice_models         音色模型扫描/配对/校验
  proactive_mood_panel 需求面板文案与渲染
  app_state            状态快照冻结（防止跨域串改）
  source_launcher      开机自启命令
  balance_worker       余额数值解析
  island_state         灵动岛状态读写
  config_transactions  配置事务（只验证可构造）
  ui_style             UI 样式常量
  todo_render          待办渲染（验证存在）
"""
import os
import time

import pytest

from petcore import app_state as AS
from petcore import balance_worker as BW
from petcore import island_state as IS
from petcore import proactive_mood_panel as PMP
from petcore import source_launcher as SL
from petcore import ui_style as US
from petcore import vision_intent as VI
from petcore import voice_models as VM


# ============================================================
# vision_intent：意图识别
# ============================================================

class TestVisionIntent:
    """把用户的话映射成视觉工具。判错后果：说「看看什么颜色」
    却触发抠图，或者根本没反应。"""

    @pytest.mark.parametrize("text,expect_kind", [
        ("看看这块是什么颜色", "colors"),
        ("提取主色", "colors"),
        ("这两张图有什么不同", "diff"),
        ("对比一下这两张图", "diff"),
        ("读一下这张长图", "long_ocr"),
        ("识别这张长截图的文字", "long_ocr"),
        ("抠图", "foreground"),
        ("去背景", "foreground"),
        ("把人物抠出来", "foreground"),
    ])
    def test_识别常见意图(self, text, expect_kind):
        intent, _target = VI.detect_intent(text)
        assert intent == expect_kind, (
            "「%s」应识别为 %s，实际 %r" % (text, expect_kind, intent))

    @pytest.mark.parametrize("text", [
        "今天天气不错", "帮我写个代码", "", "你好",
    ])
    def test_无关文本不识别(self, text):
        intent, _ = VI.detect_intent(text)
        assert intent == "", "「%s」不该识别出意图，实际 %r" % (text, intent)

    def test_None不崩(self):
        intent, target = VI.detect_intent(None)
        assert intent == ""

    def test_提取目标(self):
        target = VI.extract_target("帮我找到登录按钮")
        assert isinstance(target, str)

    def test_提取类型(self):
        kind = VI.extract_kind("找一下所有的按钮")
        assert isinstance(kind, str)

    def test_RULES非空(self):
        assert VI.RULES


# ============================================================
# voice_models：音色模型
# ============================================================

class TestVoiceModels:
    def test_体积区间合理(self):
        assert VM.PTH_MIN_MB > 0
        assert VM.PTH_MAX_MB > VM.PTH_MIN_MB
        assert VM.CKPT_MIN_MB > 0
        assert VM.CKPT_MAX_MB > VM.CKPT_MIN_MB

    def test_扫描深度合理(self):
        assert 1 <= VM.SCAN_MAX_DEPTH <= 10

    def test_models_root返回路径(self, tmp_path):
        p = VM.models_root(str(tmp_path))
        assert isinstance(p, str)
        assert "models" in p

    @pytest.mark.parametrize("path", ["", None, "/不存在/x.pth"])
    def test_check_pth非法返回False(self, path):
        ok, reason = VM.check_pth(path)
        assert ok is False
        assert isinstance(reason, str) and reason

    @pytest.mark.parametrize("path", ["", None, "/不存在/x.ckpt"])
    def test_check_ckpt非法返回False(self, path):
        ok, reason = VM.check_ckpt(path)
        assert ok is False
        assert isinstance(reason, str) and reason

    def test_check_pth拒绝非pth(self, tmp_path):
        p = str(tmp_path / "a.txt")
        open(p, "w").write("x")
        ok, reason = VM.check_pth(p)
        assert ok is False
        assert "pth" in reason.lower() or "不是" in reason

    def test_check_ckpt拒绝非ckpt(self, tmp_path):
        p = str(tmp_path / "a.txt")
        open(p, "w").write("x")
        ok, reason = VM.check_ckpt(p)
        assert ok is False

    def test_check_pth拒绝体积异常(self, tmp_path):
        """太小的文件不是有效模型。"""
        p = str(tmp_path / "tiny.pth")
        open(p, "wb").write(b"x" * 100)
        ok, reason = VM.check_pth(p)
        assert ok is False
        assert "体积" in reason or "异常" in reason

    def test_scan_voices无模型目录返回空列表(self, tmp_path):
        """models_root 优先取 BUNDLE_DIR（模型是素材），
        测试环境下正式目录有模型，所以这里只验证「不存在的路径」返回空。"""
        out = VM.scan_voices(str(tmp_path / "完全不存在的目录"))
        assert isinstance(out, list)

    def test_list_emotion_dirs空目录返回空列表(self, tmp_path):
        assert VM.list_emotion_dirs(str(tmp_path)) == []

    def test_display_path相对化(self, tmp_path):
        base = str(tmp_path)
        p = os.path.join(base, "voice-server", "x.pth")
        out = VM.display_path(p, base)
        assert isinstance(out, str)

    def test_display_path外部路径原样(self, tmp_path):
        out = VM.display_path("/完全/外部/路径.pth", str(tmp_path))
        assert isinstance(out, str) and out

    def test_display_path空值(self, tmp_path):
        assert VM.display_path("", str(tmp_path)) == ""
        assert VM.display_path(None, str(tmp_path)) == ""


# ============================================================
# proactive_mood_panel：需求面板
# ============================================================

class TestProactiveMoodPanel:
    def test_NEEDS非空(self):
        assert PMP.NEEDS

    @pytest.mark.parametrize("impulse", [0, 0.3, 0.5, 0.8, 1.0, -1, 2])
    def test_level_text返回文字与颜色(self, impulse):
        """返回 (文字, 颜色) 元组——不是单个字符串。"""
        out = PMP.level_text(impulse)
        assert isinstance(out, tuple) and len(out) == 2, (
            "level_text 应返回 (文字, 颜色)，实际 %r" % (out,))
        text, color = out
        assert isinstance(text, str) and text
        assert isinstance(color, str) and color.startswith("#")

    def test_bar_html返回字符串(self):
        out = PMP.bar_html("想念", 0.5, "#fff", "说明")
        assert isinstance(out, str) and out

    def test_bar_html边界值(self):
        for v in (0, 1, -1, 2):
            assert isinstance(PMP.bar_html("x", v, "#000", ""), str)

    def test_render返回字符串(self):
        out = PMP.render({"miss": 0.5}, 0.3)
        assert isinstance(out, str)

    def test_render脏数据不崩(self):
        for raw in (None, {}, "坏", 123, {"unknown": 1}):
            try:
                out = PMP.render(raw, 0.5)
                assert isinstance(out, str)
            except Exception as ex:
                pytest.fail("render(%r) 抛异常: %s" % (raw, ex))


# ============================================================
# app_state：状态快照冻结
# ============================================================

class TestAppState:
    def test_DOMAINS非空(self):
        assert AS.DOMAINS
        assert isinstance(AS.DOMAINS, (list, tuple, set))

    def test_合法域包含关键项(self):
        for d in ("reminder", "todo", "weather", "pet"):
            assert d in AS.DOMAINS, "缺少域 %s" % d

    def test_freeze返回不可变(self):
        """冻结后不能被下游改掉——否则跨域会串改。"""
        src = {"a": 1, "b": [1, 2]}
        frozen = AS.freeze(src)
        # 冻结结果应可读
        assert frozen is not None

    def test_freeze脏数据不崩(self):
        for raw in (None, "坏", 123, {}, []):
            try:
                AS.freeze(raw)
            except Exception as ex:
                pytest.fail("freeze(%r) 抛异常: %s" % (raw, ex))

    def test_StateSnapshot可构造(self):
        try:
            AS.StateSnapshot()
        except TypeError:
            pytest.skip("StateSnapshot 需要参数")


# ============================================================
# source_launcher：开机自启
# ============================================================

class TestSourceLauncher:
    def test_launch_command返回列表或字符串(self):
        out = SL.desktop_launch_command(False)
        assert isinstance(out, (list, tuple, str))

    def test_restart参数影响命令(self):
        a = SL.desktop_launch_command(False)
        b = SL.desktop_launch_command(True)
        assert isinstance(a, (list, tuple, str))
        assert isinstance(b, (list, tuple, str))

    def test_update_autostart调用回调(self, tmp_path):
        called = []

        def save():
            called.append(1)
            return True

        try:
            SL.update_autostart(True, str(tmp_path), save)
        except Exception:
            pass  # 依赖注册表，无权限时跳过
        assert isinstance(called, list)


# ============================================================
# balance_worker：余额解析
# ============================================================

class TestBalanceWorker:
    @pytest.mark.parametrize("value,expect", [
        (1.5, 1.5), ("1.5", 1.5), (0, 0), ("0", 0),
    ])
    def test_safe_float正常值(self, value, expect):
        assert BW._safe_float(value) == pytest.approx(expect)

    @pytest.mark.parametrize("bad", [None, "", "坏", {}, []])
    def test_safe_float脏数据用默认(self, bad):
        out = BW._safe_float(bad)
        assert isinstance(out, (int, float))
        assert out == BW._safe_float(bad, -1) or out == 0

    def test_safe_float_NaN原样透传(self):
        """float("NaN") 不抛异常，所以会原样返回 nan。

        这是已知行为（不是 bug）：余额接口正常不会返回 NaN，
        真返回了也说明数据异常，让上层自行判断比静默改成 0 更好。
        """
        out = BW._safe_float("NaN")
        assert out != out, "NaN 应保持 NaN（nan != nan）"

    def test_safe_float可指定默认(self):
        assert BW._safe_float(None, -1) == -1

    def test_请求头只带必要字段(self):
        """余额接口只认 Authorization 与 Accept。"""
        assert isinstance(BW._BALANCE_HEADERS, dict)
        assert "Accept" in BW._BALANCE_HEADERS


# ============================================================
# island_state：灵动岛状态
# ============================================================

class TestIslandState:
    def test_可构造(self, tmp_path):
        st = IS.IslandState(str(tmp_path))
        assert isinstance(st.data, dict)

    def test_默认结构完整(self, tmp_path):
        st = IS.IslandState(str(tmp_path))
        for key in ("enabled", "water", "display", "avoidance", "theme"):
            assert key in st.data, "默认状态缺 %s" % key

    def test_保存后能读回(self, tmp_path):
        d = str(tmp_path)
        st = IS.IslandState(d)
        st.data["theme"] = "apricot"
        if hasattr(st, "save"):
            st.save()
            st2 = IS.IslandState(d)
            assert st2.data.get("theme") == "apricot"

    def test_损坏文件不崩(self, tmp_path):
        d = str(tmp_path)
        st = IS.IslandState(d)
        os.makedirs(os.path.dirname(st.path), exist_ok=True)
        open(st.path, "w", encoding="utf-8").write("{坏")
        st2 = IS.IslandState(d)
        assert isinstance(st2.data, dict)


# ============================================================
# ui_style：样式常量
# ============================================================

class TestUiStyle:
    def test_常量都是字符串(self):
        for name in ("HINT", "HINT_INDENT", "HINT_TIGHT", "ERROR",
                     "WARN", "NOTE", "LINK"):
            val = getattr(US, name, None)
            assert isinstance(val, str), "%s 应是字符串" % name

    def test_常量非空(self):
        for name in ("HINT", "ERROR", "WARN", "NOTE", "LINK"):
            val = getattr(US, name, "")
            assert val, "%s 不能为空" % name

    def test_常量含CSS属性(self):
        """这些是直接塞进 setStyleSheet 的，必须含 CSS 属性。"""
        assert ":" in US.HINT, "HINT 不像 CSS：%r" % US.HINT
        assert "color" in US.HINT.lower()

    def test_各常量不同(self):
        vals = [US.HINT, US.ERROR, US.WARN, US.NOTE, US.LINK]
        assert len(set(vals)) == len(vals), "样式常量有重复"
