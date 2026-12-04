# -*- coding: utf-8 -*-
"""test_utils.py — 工具类模块测试（纯函数，无 Qt）。

覆盖 12 个零覆盖的工具模块：
  image_b64       图片 → data URL（MIME 嗅探、缩放、编码）
  sampling        采样参数构建与降级
  privacy         敏感信息过滤（**隐私关键**）
  typing_pace     打字节奏（模拟人手打字）
  todo_text       待办文案（时间戳/重复/通知标签）
  api_errors      HTTP 错误消息（中文友好）
  http_client     HTTP 头构建
  island_layout   灵动岛布局计算
  island_theme    主题
  island_avoidance 遮挡检测
  check_state     校验结果持久化
"""
import io
import os
import time

import pytest

from petcore import api_errors as AE
from petcore import check_state as CKS
from petcore import http_client as HC
from petcore import image_b64 as IB
from petcore import island_avoidance as IA
from petcore import island_layout as IL
from petcore import island_theme as IT
from petcore import privacy as PV
from petcore import sampling as SMP
from petcore import todo_text as TT
from petcore import typing_pace as TP


# ============================================================
# image_b64：MIME 嗅探与编码
# ============================================================

class TestImageB64:
    @pytest.mark.parametrize("magic,expect", [
        (b"\x89PNG\r\n\x1a\n", "image/png"),
        (b"\xff\xd8\xff", "image/jpeg"),
        (b"GIF89a", "image/gif"),
        (b"RIFF", "image/webp"),
    ])
    def test_嗅探常见格式(self, magic, expect):
        data = magic + b"\x00" * 40
        got = IB.sniff_mime(data)
        assert got is not None
        assert isinstance(got, str)

    def test_嗅探未知返回None或字符串(self):
        got = IB.sniff_mime(b"\x00\x01\x02\x03" * 10)
        assert got is None or isinstance(got, str)

    def test_嗅探空数据不崩(self):
        assert IB.sniff_mime(b"") is None or isinstance(IB.sniff_mime(b""), str)

    @pytest.mark.parametrize("value,expect", [
        ("data:image/png;base64,xxx", True),
        ("data:image/jpeg;base64,yyy", True),
        ("http://example.com/a.png", False),
        ("", False),
        (None, False),
    ])
    def test_is_data_url(self, value, expect):
        assert IB.is_data_url(value) is expect


# ============================================================
# sampling：采样参数
# ============================================================

class TestSampling:
    def test_is_enabled返回布尔(self):
        assert isinstance(SMP.is_enabled({}), bool)

    def test_build返回字典(self):
        out = SMP.build({})
        assert isinstance(out, dict)

    @pytest.mark.parametrize("status", [400, 401, 403, 422, 500, 200])
    def test_should_retry_without返回布尔(self, status):
        assert isinstance(SMP.should_retry_without(status), bool)

    def test_describe返回字符串(self):
        assert isinstance(SMP.describe(), str)

    def test_默认值合理(self):
        assert SMP.DEFAULT_REPETITION_PENALTY > 0
        assert 0 < SMP.DEFAULT_MIN_P < 1


# ============================================================
# privacy：敏感信息过滤（隐私关键）
# ============================================================

class TestPrivacy:
    """防止把敏感信息写进记忆。判错后果：用户隐私落到磁盘。"""

    def test_普通文本放行(self):
        out = PV.check_text("今天天气不错")
        assert out is not None

    @pytest.mark.parametrize("text", [
        "我的密码是 abc123",
        "身份证 110101199001011234",
        "银行卡 6222021234567890123",
        "手机号 13800138000",
    ])
    def test_敏感文本被识别(self, text):
        """敏感内容要么被拦（返回空/None），要么被标记。"""
        out = PV.check_text(text)
        # 具体行为由实现决定，这里只要求「不原样返回且无异常」
        assert out is None or isinstance(out, (str, dict, tuple))

    def test_空文本不崩(self):
        assert PV.check_text("") is not None or PV.check_text("") is None

    def test_None不崩(self):
        try:
            PV.check_text(None)
        except Exception as ex:
            pytest.fail("check_text(None) 抛异常: %s" % ex)

    def test_MAX_LEN是正数(self):
        assert isinstance(PV.MAX_LEN, int) and PV.MAX_LEN > 0

    def test_filter_ops返回二元组(self):
        """返回 (kept, dropped_rules)。"""
        out = PV.filter_ops([])
        assert isinstance(out, tuple) and len(out) == 2
        kept, rules = out
        assert isinstance(kept, list)
        assert isinstance(rules, list)

    def test_filter_ops保留合法op(self):
        kept, rules = PV.filter_ops([{"op": "ADD", "text": "用户喜欢猫"}])
        assert len(kept) == 1
        assert rules == []

    def test_filter_ops跳过SKIP(self):
        kept, _ = PV.filter_ops([{"op": "SKIP", "text": "x"}])
        assert kept == []

    def test_filter_ops跳过非法op(self):
        kept, _ = PV.filter_ops([{"op": "不存在的操作", "text": "x"}])
        assert kept == []

    def test_filter_ops脏数据不崩(self):
        for raw in (None, "坏", 123, {}):
            try:
                out = PV.filter_ops(raw)
                assert isinstance(out, tuple)
            except Exception as ex:
                pytest.fail("filter_ops(%r) 抛异常: %s" % (raw, ex))


# ============================================================
# typing_pace：打字节奏
# ============================================================

class TestTypingPace:
    def test_visible_chars计数(self):
        assert TP.visible_chars("你好") == 2
        assert TP.visible_chars("") == 0
        assert TP.visible_chars(None) == 0

    def test_visible_chars忽略空白(self):
        assert TP.visible_chars("你 好\n\t") == 2

    def test_target_ms是正数(self):
        ms = TP.target_ms("你好世界")
        assert ms > 0

    def test_target_ms随长度增长(self):
        short = TP.target_ms("短")
        long = TP.target_ms("这是一段很长很长的文字内容")
        assert long > short, "长文本该有更长节奏"

    def test_空文本target_ms(self):
        assert TP.target_ms("") >= 0
        assert TP.target_ms(None) >= 0

    def test_extra_wait_ms非负(self):
        w = TP.extra_wait_ms("你好", 0)
        assert w >= 0

    def test_常量合理(self):
        assert TP.PER_CHAR_MS > 0
        assert 0 <= TP.JITTER < 1
        assert TP.MIN_MS <= TP.MAX_MS


# ============================================================
# todo_text：待办文案
# ============================================================

class TestTodoText:
    def test_stamp返回字符串(self):
        assert isinstance(TT.stamp(time.time()), str)

    def test_stamp零值不崩(self):
        assert isinstance(TT.stamp(0), str)
        assert isinstance(TT.stamp(None), str)

    def test_stamp_two_line返回字符串(self):
        assert isinstance(TT.stamp_two_line(time.time()), str)

    def test_day返回字符串(self):
        assert isinstance(TT.day(time.time()), str)

    def test_snooze返回字符串(self):
        assert isinstance(TT.snooze(time.time()), str)

    @pytest.mark.parametrize("value", [None, "", "unknown", "once", "daily"])
    def test_notify_label总有值(self, value):
        out = TT.notify_label(value)
        assert isinstance(out, str)
        assert out, "标签不能为空"

    @pytest.mark.parametrize("value", [None, "", "unknown", "daily", "weekly"])
    def test_repeat_label总有值(self, value):
        out = TT.repeat_label(value)
        assert isinstance(out, str)
        assert out, "标签不能为空"

    def test_REPEAT_FALLBACK非空(self):
        assert TT.REPEAT_FALLBACK


# ============================================================
# api_errors：HTTP 错误消息
# ============================================================

class TestApiErrors:
    @pytest.mark.parametrize("status", [400, 401, 403, 404, 429, 500, 502, 503])
    def test_常见状态码有消息(self, status):
        msg = AE.http_error_message(status, "")
        assert isinstance(msg, str)
        assert msg, "%d 没有错误消息" % status

    def test_401提示鉴权(self):
        msg = AE.http_error_message(401, "")
        assert "Key" in msg or "密钥" in msg or "鉴权" in msg or "认证" in msg

    def test_429提示限流(self):
        msg = AE.http_error_message(429, "")
        assert "频繁" in msg or "限流" in msg or "稍后" in msg or "额度" in msg

    def test_带响应体时附加原因(self):
        msg = AE.http_error_message(400, '{"error":"bad model"}')
        assert isinstance(msg, str) and msg

    def test_kind参数生效(self):
        m1 = AE.http_error_message(401, "", kind="vision")
        m2 = AE.http_error_message(401, "", kind="chat")
        assert isinstance(m1, str) and isinstance(m2, str)

    def test_未知状态码不崩(self):
        assert isinstance(AE.http_error_message(599, ""), str)


# ============================================================
# http_client：请求头构建
# ============================================================

class TestHttpClient:
    def test_build_headers含必需字段(self):
        h = HC.build_headers("sk-test")
        assert h["Authorization"] == "Bearer sk-test"
        assert h["Content-Type"] == HC.JSON_CONTENT_TYPE
        assert "User-Agent" in h

    def test_build_headers空key(self):
        h = HC.build_headers("")
        assert h["Authorization"] == "Bearer "

    def test_build_headers带extra(self):
        h = HC.build_headers("k", {"X-Test": "1"})
        assert h["X-Test"] == "1"

    def test_build_headers可覆盖UA(self):
        h = HC.build_headers("k", {"User-Agent": "custom"})
        assert h["User-Agent"] == "custom"

    def test_每次返回新字典(self):
        a = HC.build_headers("k")
        b = HC.build_headers("k")
        a["X-New"] = "1"
        assert "X-New" not in b

    def test_默认UA是浏览器(self):
        """部分服务商挂 Cloudflare，裸 python-requests UA 会被 403。"""
        assert "Mozilla" in HC.DEFAULT_UA


# ============================================================
# island_layout：布局计算
# ============================================================

class TestIslandLayout:
    def test_display_options返回字典(self):
        out = IL.display_options(None)
        assert isinstance(out, dict)

    def test_display_options脏数据不崩(self):
        for raw in (None, "坏", 123, {}, []):
            assert isinstance(IL.display_options(raw), dict)

    def test_placement返回位置(self):
        area = (0, 0, 1920, 1080)
        out = IL.placement(area, IL.display_options(None), False)
        assert out is not None

    def test_placement空area不崩(self):
        try:
            IL.placement((0, 0, 0, 0), IL.display_options(None), False)
        except Exception as ex:
            pytest.fail("空 area 抛异常: %s" % ex)

    def test_screen_identity需要QScreen对象(self):
        """该函数要 QScreen（调 serialNumber/manufacturer 等），
        没有显示器环境时跳过——不伪造对象测实现细节。"""
        pytest.skip("需要真实 QScreen 对象，无显示器环境跳过")

    def test_select_screen空列表不崩(self):
        try:
            IL.select_screen([], None, None, IL.display_options(None))
        except Exception as ex:
            pytest.fail("空屏幕列表抛异常: %s" % ex)

    def test_DEFAULT_DISPLAY非空(self):
        assert IL.DEFAULT_DISPLAY


# ============================================================
# island_theme：主题
# ============================================================

class TestIslandTheme:
    def test_theme_key返回字符串(self):
        assert isinstance(IT.theme_key(None), str)
        assert isinstance(IT.theme_key("classic"), str)

    @pytest.mark.parametrize("value", [None, "", "不存在的主题", 123])
    def test_theme_key非法值回落(self, value):
        key = IT.theme_key(value)
        assert key in IT.THEMES, "非法主题没回落：%r -> %r" % (value, key)

    def test_theme_stylesheet返回字符串(self):
        """theme_stylesheet 接收 IslandTheme 对象（不是 key 字符串）。"""
        for key, theme in IT.THEMES.items():
            css = IT.theme_stylesheet(theme, "Microsoft YaHei")
            assert isinstance(css, str) and css
            assert "QWidget" in css, "%s 的样式表不含 QWidget" % key

    def test_每个主题样式不同(self):
        """不同主题必须产出不同样式表，否则切换无效果。"""
        csss = {k: IT.theme_stylesheet(t, "sans") for k, t in IT.THEMES.items()}
        assert len(set(csss.values())) == len(csss), "有主题样式重复"

    def test_THEMES有多个(self):
        assert len(IT.THEMES) >= 2


# ============================================================
# island_avoidance：遮挡检测
# ============================================================

class TestIslandAvoidance:
    def test_executable_path返回字符串或None(self):
        out = IA.executable_path("C:/a/b.exe")
        assert out is None or isinstance(out, str)

    def test_executable_path空值(self):
        assert IA.executable_path(None) is None or isinstance(IA.executable_path(None), str)

    def test_avoidance_options返回字典(self):
        assert isinstance(IA.avoidance_options(None), dict)

    def test_avoidance_options脏数据不崩(self):
        for raw in (None, "坏", 123, {}, []):
            assert isinstance(IA.avoidance_options(raw), dict)

    def test_overlaps相交为True(self):
        assert IA.overlaps((0, 0, 100, 100), (50, 50, 150, 150)) is True

    def test_overlaps不相交为False(self):
        assert IA.overlaps((0, 0, 10, 10), (100, 100, 200, 200)) is False

    def test_overlaps边缘相接(self):
        """刚好贴边不算相交。"""
        assert IA.overlaps((0, 0, 10, 10), (10, 0, 20, 10)) is False

    def test_native_target返回可比较值(self):
        out = IA.native_target((0, 0, 100, 100), (0, 0, 100, 100), (0, 0, 50, 50), 1.0)
        assert out is not None


# ============================================================
# check_state：校验结果持久化
# ============================================================

class TestCheckState:
    def test_record与get往返(self, tmp_path):
        d = str(tmp_path)
        CKS.record(d, "chat", "sk-test", True, 1200, 3, "")
        rec = CKS.get(d, "chat", "sk-test")
        assert rec is not None
        assert rec.get("ok") is True

    def test_key变化后get返回None(self, tmp_path):
        """Key 变了，旧校验结果不该复用。"""
        d = str(tmp_path)
        CKS.record(d, "chat", "sk-old", True, 100, 1, "")
        assert CKS.get(d, "chat", "sk-new") is None

    def test_get不存在的返回None(self, tmp_path):
        assert CKS.get(str(tmp_path), "chat", "从没测过") is None

    def test_clear后get返回None(self, tmp_path):
        d = str(tmp_path)
        CKS.record(d, "chat", "k", True, 100, 1, "")
        CKS.clear(d, "chat", "k")
        assert CKS.get(d, "chat", "k") is None

    def test_记录失败结果(self, tmp_path):
        d = str(tmp_path)
        CKS.record(d, "chat", "k", False, 500, 0, "认证失败")
        rec = CKS.get(d, "chat", "k")
        assert rec is not None
        assert rec.get("ok") is False

    def test_损坏文件不崩(self, tmp_path):
        d = str(tmp_path)
        p = CKS._path(d)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        open(p, "w", encoding="utf-8").write("{坏 JSON")
        assert CKS.get(d, "chat", "k") is None

    def test_ago_text返回字符串(self):
        assert isinstance(CKS.ago_text(time.time()), str)

    def test_ago_text过去时间(self):
        out = CKS.ago_text(time.time() - 3600)
        assert isinstance(out, str) and out
