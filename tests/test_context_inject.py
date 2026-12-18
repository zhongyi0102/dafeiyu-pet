# -*- coding: utf-8 -*-
"""test_context_inject.py — 上下文与感知注入测试。

被测：petcore/context_env.py（纯逻辑，无 Qt）+ build_system_prompt 的
cfg 参数（静态块 / 规则覆盖）。

重点：
  1. 静态块开关与内容（城市 / 生日当天）
  2. 功能规则覆盖（留空回落默认）
  3. 动态块开关与内容（时间 / 天气），以及它**不进** system
"""
import datetime
import time

import pytest

from petcore import context_env as CE
from petcore.consts import PERSONA_FUNC_RULES, build_system_prompt


# ============================================================
# 静态环境块
# ============================================================

class TestStaticEnv:
    def test_开关关闭时空(self):
        cfg = {"context_inject": {"static_env": False}, "city": "重庆"}
        assert CE.static_env_lines(cfg) == []

    def test_有城市时注入(self):
        cfg = {"context_inject": {"static_env": True}, "city": "重庆"}
        lines = CE.static_env_lines(cfg)
        assert len(lines) == 1
        assert "重庆" in lines[0]

    def test_无城市时不注入(self):
        cfg = {"context_inject": {"static_env": True}, "city": ""}
        assert CE.static_env_lines(cfg) == []

    def test_生日当天提示(self):
        today = datetime.date.today()
        bd = "%02d-%02d" % (today.month, today.day)
        cfg = {"context_inject": {"static_env": True}, "city": "重庆",
               "birthday": bd}
        lines = CE.static_env_lines(cfg)
        assert any("生日" in x for x in lines)

    def test_生日非今天不提(self):
        cfg = {"context_inject": {"static_env": True}, "city": "重庆",
               "birthday": "03-12"}
        today = datetime.date.today()
        if (today.month, today.day) == (3, 12):
            pytest.skip("今天恰好是 3 月 12 日")
        assert not any("生日" in x for x in CE.static_env_lines(cfg))

    def test_配置缺失不抛(self):
        assert CE.static_env_lines(None) == []
        assert CE.static_env_lines({}) == []


# ============================================================
# 功能规则覆盖
# ============================================================

class TestFuncRules:
    def test_留空用默认(self):
        cfg = {"context_inject": {"func_rules": ""}}
        assert CE.func_rules_text(cfg, PERSONA_FUNC_RULES) == PERSONA_FUNC_RULES

    def test_覆盖生效(self):
        custom = "自定义规则文本"
        cfg = {"context_inject": {"func_rules": custom}}
        assert CE.func_rules_text(cfg, PERSONA_FUNC_RULES) == custom

    def test_配置缺失用默认(self):
        assert CE.func_rules_text(None, PERSONA_FUNC_RULES) == PERSONA_FUNC_RULES


# ============================================================
# 动态环境块
# ============================================================

class TestDynamicEnv:
    def test_开关关闭时空(self):
        cfg = {"context_inject": {"dynamic_env": False}, "city": "重庆"}
        assert CE.dynamic_env_text(cfg) == ""

    def test_有城市时注入时间城市(self):
        cfg = {"context_inject": {"dynamic_env": True}, "city": "重庆"}
        txt = CE.dynamic_env_text(cfg, now=datetime.datetime(2026, 12, 6, 2, 30))
        assert "当前时间" in txt
        assert "重庆" in txt
        assert "不是对你的提问" in txt      # 声明不覆盖指令

    def test_天气摘要注入(self):
        cfg = {"context_inject": {"dynamic_env": True}, "city": "重庆"}
        weather = {"city": "重庆", "temperature": 12.5,
                   "description": "晴", "fetched_at": time.time()}
        txt = CE.dynamic_env_text(cfg, now=datetime.datetime(2026, 12, 6, 9, 0),
                                  weather=weather)
        assert "12.5°" in txt
        assert "晴" in txt

    def test_过期天气不注入(self):
        """超过 6 小时的缓存视为不可用——注旧数据不如明说没有。"""
        cfg = {"context_inject": {"dynamic_env": True}, "city": "重庆"}
        stale = {"city": "重庆", "temperature": 16.0,
                 "description": "毛毛雨", "fetched_at": time.time() - 86400}
        txt = CE.dynamic_env_text(cfg, now=datetime.datetime(2026, 12, 6, 9, 0),
                                  weather=stale)
        assert "16°" not in txt
        assert "未接入实时天气数据" in txt

    def test_无天气无城市也给时间(self):
        cfg = {"context_inject": {"dynamic_env": True}}
        txt = CE.dynamic_env_text(cfg, now=datetime.datetime(2026, 12, 6, 9, 0))
        assert "当前时间" in txt

    def test_配置缺失不抛(self):
        assert CE.dynamic_env_text(None) == ""


# ============================================================
# 聊天前自动刷新（refresh_blocking）
# ============================================================

class TestRefreshBlocking:
    def _svc(self, tmp_path, test_mode=False):
        from petcore.weather_service import WeatherService
        return WeatherService(str(tmp_path), test_mode=test_mode)

    def test_测试模式不联网(self, tmp_path):
        svc = self._svc(tmp_path, test_mode=True)
        assert svc.refresh_blocking("重庆") is None

    def test_失败后30分钟冷却(self, tmp_path, monkeypatch):
        """网络失败后不每轮都干等：30 分钟内不再重试。"""
        svc = self._svc(tmp_path)
        calls = []

        def _boom(*a, **k):
            calls.append(1)
            raise RuntimeError("network down")

        monkeypatch.setattr("petcore.weather_service.requests.get", _boom)
        assert svc.refresh_blocking("重庆") is None
        assert len(calls) == 1
        # 冷却期内第二次调用不再碰网络
        assert svc.refresh_blocking("重庆") is None
        assert len(calls) == 1, "冷却期内不应再次请求网络"

    def test_成功也记录冷却起点(self, tmp_path, monkeypatch):
        """成功后 _last_block 更新（下次过期判断从新的算）。"""
        svc = self._svc(tmp_path)
        svc._last_block["重庆"] = -1e9    # 很久以前（兼容刚开机 monotonic < 300s 的 CI VM）
        monkeypatch.setattr(
            "petcore.weather_service.requests.get",
            lambda *a, **k: (_ for _ in ()).throw(RuntimeError("down")))
        svc.refresh_blocking("重庆")
        assert svc._last_block["重庆"] > 0


# ============================================================
# build_system_prompt 集成
# ============================================================

class TestBuildSystemPromptCfg:
    def test_静态块进_system(self):
        cfg = {"context_inject": {"static_env": True}, "city": "重庆"}
        out = build_system_prompt(None, None, cfg=cfg)
        assert "【环境信息】" in out
        assert "重庆" in out

    def test_动态块不进_system(self):
        """动态信息每轮都变，绝不能进 system（前缀缓存）。"""
        cfg = {"context_inject": {"dynamic_env": True}, "city": "重庆"}
        out = build_system_prompt(None, None, cfg=cfg)
        assert "【环境背景" not in out
        assert "当前时间" not in out

    def test_规则覆盖生效(self):
        custom = "自定义功能规则。"
        cfg = {"context_inject": {"func_rules": custom}}
        out = build_system_prompt(None, None, cfg=cfg)
        assert custom in out
        assert PERSONA_FUNC_RULES not in out

    def test_默认规则不再自称程序(self):
        """中性化：不再出现「你是运行在用户电脑上的桌面宠物程序」。"""
        assert "桌面宠物程序" not in PERSONA_FUNC_RULES
        assert "不要编造" in PERSONA_FUNC_RULES

    def test_cfg缺省保持旧行为(self):
        out = build_system_prompt(None, None)
        assert "【环境信息】" not in out
        assert PERSONA_FUNC_RULES in out
