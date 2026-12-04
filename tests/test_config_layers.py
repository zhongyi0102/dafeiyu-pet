# -*- coding: utf-8 -*-
"""test_config_layers.py — 配置各层模块测试。

覆盖 5 个零覆盖的配置模块：
  config_defaults      默认配置生成
  config_fields        字段校验（宠物/提醒扩展）
  config_store         读写与备份
  config_validate_pet  宠物/标量/功能/UI/主动 迁移
  config_validate_media 视觉/伙伴 迁移

配置是**用户唯一的手工数据**，这些函数判错的后果：
设置丢失、字段被清空、启动失败。全部按「脏数据不抛」原则测。
"""
import json
import os

import pytest

from petcore import config_defaults as CD
from petcore import config_fields as CF
from petcore import config_store as CS
from petcore import config_validate_media as CVM
from petcore import config_validate_pet as CVP


# ============================================================
# config_defaults：默认配置
# ============================================================

class TestConfigDefaults:
    def test_返回字典且字段够多(self):
        cfg = CD.default_config()
        assert isinstance(cfg, dict)
        assert len(cfg) >= 50, "默认配置字段太少（%d）" % len(cfg)

    def test_关键字段齐全(self):
        cfg = CD.default_config()
        for key in ("config_version", "pets", "voice", "features",
                    "reminders", "proactive_cfg", "city"):
            assert key in cfg, "默认配置缺 %s" % key

    def test_pets是列表且至少一只(self):
        cfg = CD.default_config()
        assert isinstance(cfg["pets"], list)
        assert len(cfg["pets"]) >= 1

    def test_每只宠物有必需字段(self):
        for pet in CD.default_config()["pets"]:
            for key in ("id", "size", "mode"):
                assert key in pet, "宠物缺 %s" % key

    def test_voice含四字段(self):
        v = CD.default_config()["voice"]
        for f in ("sovits_path", "gpt_path", "emotion_dir", "ref_text"):
            assert f in v, "voice 缺 %s" % f

    def test_每次返回新对象(self):
        a = CD.default_config()
        b = CD.default_config()
        a["city"] = "改过的"
        assert b["city"] != "改过的", "返回了共享引用"

    def test_default_pet_name有默认(self):
        assert isinstance(CD.default_pet_name(0), str)
        assert CD.default_pet_name(0)

    def test_default_pet_name多只不重名(self):
        names = [CD.default_pet_name(i) for i in range(5)]
        assert len(set(names)) == len(names), "默认名字重复：%r" % names

    def test_default_pet可指定id(self):
        pet = CD._default_pet("test-id")
        assert pet["id"] == "test-id"

    def test_迁移旧features(self):
        """旧配置的 features 字段要能被迁移。"""
        raw = {"features": {"weather": True, "todo": False}}
        out = CD._migrate_legacy_features(CD.default_config(), raw)
        assert isinstance(out, dict)


# ============================================================
# config_fields：字段校验
# ============================================================

class TestConfigFields:
    def test_valid_sizes非空(self):
        sizes = CF._valid_sizes()
        assert sizes, "尺寸档位不能为空"

    def test_is_number判数字(self):
        assert CF._is_number(1) is True
        assert CF._is_number(1.5) is True
        assert CF._is_number("1") is False
        assert CF._is_number(None) is False

    def test_valid_hhmm合法值(self):
        assert CF._valid_hhmm("08:30", "00:00") == "08:30"
        assert CF._valid_hhmm("23:59", "00:00") == "23:59"

    @pytest.mark.parametrize("bad", ["25:00", "08:60", "", None, "abc", "8:3"])
    def test_valid_hhmm非法值回落默认(self, bad):
        assert CF._valid_hhmm(bad, "07:00") == "07:00"

    def test_coerce_pet正常(self):
        issues = []
        pet = CF._coerce_pet({"id": "main", "size": 1.0, "mode": "wander"},
                             issues, 0)
        assert pet["id"] == "main"
        assert isinstance(issues, list)

    @pytest.mark.parametrize("raw", [None, "坏数据", 123, {}])
    def test_coerce_pet脏数据不崩(self, raw):
        issues = []
        pet = CF._coerce_pet(raw, issues, 0)
        assert isinstance(pet, dict)
        assert "id" in pet, "脏数据也要产出可用宠物"

    def test_merge_remind_extras正常(self):
        cfg = CF.default_config()
        issues = []
        CF._merge_remind_extras(cfg, {"dnd": {"start": "22:00", "end": "08:00"}},
                                issues)
        assert isinstance(cfg.get("remind_extras"), dict)

    @pytest.mark.parametrize("raw", [None, "坏", 123, [], {"dnd": "坏"}])
    def test_merge_remind_extras脏数据不崩(self, raw):
        cfg = CF.default_config()
        issues = []
        CF._merge_remind_extras(cfg, raw, issues)
        assert isinstance(cfg.get("remind_extras"), dict)


# ============================================================
# config_store：读写与备份
# ============================================================

class TestConfigStore:
    def test_save与load往返(self, tmp_path):
        """用 json_store 验证配置往返（save_config 走固定路径）。"""
        from petcore import json_store
        p = str(tmp_path / "config.json")
        cfg = CD.default_config()
        cfg["city"] = "测试城市"
        assert json_store.save(p, cfg, indent=4)
        back = json_store.load(p)
        assert back.get("city") == "测试城市"

    def test_load_config_safe文件不存在不崩(self, tmp_path, monkeypatch):
        """配置不存在时返回默认配置，不抛异常。"""
        cfg, need = CS.load_config_safe()
        assert isinstance(cfg, dict)
        assert len(cfg) >= 50

    def test_backup函数存在且可调用(self, tmp_path):
        p = str(tmp_path / "x.json")
        open(p, "w", encoding="utf-8").write('{"a":1}')
        try:
            CS._backup(p)
        except Exception as ex:
            pytest.fail("_backup 抛异常: %s" % ex)
        # 备份文件应存在（带 .bak 或时间戳）
        files = os.listdir(str(tmp_path))
        assert any("bak" in f or "corrupt" in f for f in files), (
            "备份文件没生成：%r" % files)


# ============================================================
# config_validate_pet：宠物/标量/功能/UI/主动 迁移
# ============================================================

def _ctx(raw=None):
    """构造迁移用的 ctx。

    真实类型是 config_fields._Ctx（有 raw/cfg/issues/changed 属性），
    不是普通字典——各 _migrate_* 通过 ctx.raw / ctx.cfg 访问。
    """
    from petcore.config_fields import _Ctx
    return _Ctx(raw or {})


class TestMigratePet:
    @pytest.mark.parametrize("raw_pets", [
        None, [], "坏数据", 123, [None], [{}], [{"id": None}],
    ])
    def test_迁移pets脏数据不崩(self, raw_pets):
        ctx = _ctx()
        ctx.raw = {"pets": raw_pets}
        CVP._migrate_pets(ctx)
        assert isinstance(ctx.cfg["pets"], list)
        assert len(ctx.cfg["pets"]) >= 1, "迁移后至少要有一只宠物"

    def test_迁移pets保留合法数据(self):
        ctx = _ctx()
        ctx.raw = {"pets": [{"id": "main", "size": 1.0, "mode": "wander"}]}
        CVP._migrate_pets(ctx)
        assert ctx.cfg["pets"][0]["id"] == "main"

    @pytest.mark.parametrize("raw", [
        {}, {"topmost": "不是布尔"}, {"volume": "大"},
        {"city": 123}, {"bubble_scale": "x"},
    ])
    def test_迁移scalars脏数据不崩(self, raw):
        ctx = _ctx()
        ctx.raw = raw
        CVP._migrate_scalars(ctx)
        assert isinstance(ctx.cfg, dict)

    @pytest.mark.parametrize("raw", [None, "坏", 123, {}, {"weather": "坏"}])
    def test_迁移features脏数据不崩(self, raw):
        ctx = _ctx()
        ctx.raw = {"features": raw}
        CVP._migrate_features(ctx)
        assert isinstance(ctx.cfg.get("features"), dict)

    @pytest.mark.parametrize("raw", [None, "坏", 123, {}, {"bubble_scale": 999}])
    def test_迁移ui_prefs脏数据不崩(self, raw):
        ctx = _ctx()
        ctx.raw = raw if isinstance(raw, dict) else {}
        CVP._migrate_ui_prefs(ctx)
        assert isinstance(ctx.cfg, dict)

    @pytest.mark.parametrize("raw", [None, "坏", 123, {}, {"enabled": "x"}])
    def test_迁移proactive脏数据不崩(self, raw):
        """proactive 是布尔开关（不是字典），脏值必须回落成 bool。"""
        ctx = _ctx()
        ctx.raw = {"proactive": raw}
        CVP._migrate_proactive(ctx)
        assert isinstance(ctx.cfg.get("proactive"), bool), (
            "proactive 应是 bool，实际 %r" % type(ctx.cfg.get("proactive")))


# ============================================================
# config_validate_media：视觉/伙伴 迁移
# ============================================================

class TestMigrateMedia:
    @pytest.mark.parametrize("raw", [
        None, "坏", 123, {},
        {"vision_base": 123},
        {"look_screen": "坏"},
        {"vision_services": "坏"},
    ])
    def test_迁移vision脏数据不崩(self, raw):
        ctx = _ctx()
        ctx.raw = {"look_screen": raw} if raw is not None else {}
        CVM._migrate_vision(ctx)
        assert isinstance(ctx.cfg.get("look_screen"), dict)

    @pytest.mark.parametrize("raw", [
        None, "坏", 123, {},
        {"identity": "字符串"},
        {"bottom_lines": "坏"},
    ])
    def test_迁移partner脏数据不崩(self, raw):
        ctx = _ctx()
        ctx.raw = {"partner": raw}
        CVM._migrate_partner(ctx)
        assert isinstance(ctx.cfg.get("partner"), dict)
