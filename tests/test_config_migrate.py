# -*- coding: utf-8 -*-
"""test_config_migrate.py — 配置迁移与校验测试。

这是**数据安全的关键路径**：config.json 是用户唯一的手工配置，
迁移逻辑错了会导致设置丢失、字段被清空、启动失败。

实际踩过的坑（都在这里补上断言）：
  - gpt_path / emotion_dir / ref_text 三个字段在迁移时被丢弃，
    导致换 lisY 音色后服务端仍读旧路径 → 合成 500。
  - 未知字段被 schema 过滤（防脏数据），但也会误伤新字段。

被测：petcore.consts.migrate_and_validate / load_config_safe
"""

import pytest

import petcore.consts as C


def _voice_of(cfg):
    v = cfg.get("voice")
    return v if isinstance(v, dict) else {}


class TestVoiceFieldsPreserved:
    """语音配置的字段必须穿过迁移不丢。

    这组断言来自实际 bug：配置层三处（DEFAULT / normalize /
    migrate）漏了字段，导致 save_cfg 后字段变空、语音服务读不到。
    """

    @pytest.mark.parametrize("field,value", [
        ("sovits_path", r"voice-server\refs\models\lisy_v2\s2\lisy_v2_e80_s4800.pth"),
        ("gpt_path", r"voice-server\refs\models\lisy_v2\s1\lisy_v2_s1-e25.ckpt"),
        ("emotion_dir", r"voice-server\refs\emotion-refs-lisy"),
        ("ref_text", "测试参考文本"),
    ])
    def test_字段穿过迁移不丢(self, field, value):
        raw = {"voice": {field: value}}
        out, _changed, _issues = C.migrate_and_validate(raw)
        assert _voice_of(out).get(field) == value, (
            "字段 %s 在迁移后丢了（原值 %r，现 %r）"
            % (field, value, _voice_of(out).get(field)))

    def test_四字段一起保留(self):
        raw = {"voice": {
            "sovits_path": "a.pth",
            "gpt_path": "b.ckpt",
            "emotion_dir": "c",
            "ref_text": "d",
        }}
        v = _voice_of(C.migrate_and_validate(raw)[0])
        assert v["sovits_path"] == "a.pth"
        assert v["gpt_path"] == "b.ckpt"
        assert v["emotion_dir"] == "c"
        assert v["ref_text"] == "d"

    def test_默认配置含这四字段(self):
        v = C.default_config()["voice"]
        for f in ("sovits_path", "gpt_path", "emotion_dir", "ref_text"):
            assert f in v, "default_config 的 voice 段缺 %s" % f


class TestVoiceValueSanitize:
    """语音字段的边界值处理。"""

    def test_volume_越界被夹(self):
        for raw_v, expect in ((200, 100), (-10, 0), (50, 50)):
            out = _voice_of(C.migrate_and_validate(
                {"voice": {"volume": raw_v}})[0])
            assert out["volume"] == expect

    def test_timeout_越界被夹(self):
        for raw_v, expect in ((1, 5), (999, 120), (30, 30)):
            out = _voice_of(C.migrate_and_validate(
                {"voice": {"timeout": raw_v}})[0])
            assert out["timeout"] == expect

    def test_engine_非法值回落(self):
        out = _voice_of(C.migrate_and_validate(
            {"voice": {"engine": "不存在的引擎"}})[0])
        assert out["engine"] in ("edge", "voxcpm", "yin1")

    @pytest.mark.parametrize("bad", ["不是字典", 123, None, []])
    def test_voice_非字典不崩(self, bad):
        out, _c, _i = C.migrate_and_validate({"voice": bad})
        assert isinstance(_voice_of(out), dict)


class TestConfigRoundTrip:
    """配置写盘再读回，关键字段必须一致。

    这是「数据不丢」的最小保证。
    """

    def test_真实字段往返(self, tmp_path, monkeypatch):
        """用隔离目录验证 save -> load 往返。"""
        from petcore import json_store
        p = str(tmp_path / "config.json")
        cfg = C.default_config()
        cfg["voice"]["sovits_path"] = "test.pth"
        cfg["voice"]["gpt_path"] = "test.ckpt"
        cfg["voice"]["volume"] = 66
        cfg["city"] = "测试城市"

        assert json_store.save(p, cfg)
        back = json_store.load(p)

        assert back["voice"]["sovits_path"] == "test.pth"
        assert back["voice"]["gpt_path"] == "test.ckpt"
        assert back["voice"]["volume"] == 66
        assert back["city"] == "测试城市"

    def test_落盘无BOM(self, tmp_path):
        """json_store 必须写 UTF-8 无 BOM。

        BOM 会让部分解析器读失败（本项目踩过：BOM 导致
        ast.parse 失败、架构红线静默失效）。
        """
        from petcore import json_store
        p = str(tmp_path / "c.json")
        json_store.save(p, {"a": 1})
        raw = open(p, "rb").read()
        assert not raw.startswith(b"\xef\xbb\xbf"), "写了 BOM"

    def test_配置文件缩进4(self, tmp_path):
        """config.json 必须 indent=4（历史可读性约定）。

        json_store.save 默认 indent=2（给状态文件用）；
        配置文件要显式传 4，否则 diff 会整文件重排。
        """
        from petcore import json_store
        p = str(tmp_path / "c.json")
        json_store.save(p, {"a": 1}, indent=4)
        raw = open(p, "rb").read()
        assert b'\n    "' in raw, "不是 indent=4"


class TestMigrateIdempotent:
    """迁移必须幂等：同一份配置迁移两次，结果相同。

    否则每次启动都改配置，会不断触发「配置已变更」。
    """

    def test_迁移两次结果一致(self):
        raw = {
            "voice": {"sovits_path": "a.pth", "volume": 50},
            "pets": [{"id": "main", "size": 1.0}],
            "city": "北京",
        }
        once = C.migrate_and_validate(raw)[0]
        twice = C.migrate_and_validate(once)[0]
        # 关键字段稳定
        assert _voice_of(once)["sovits_path"] == _voice_of(twice)["sovits_path"]
        assert _voice_of(once)["volume"] == _voice_of(twice)["volume"]
        assert once.get("city") == twice.get("city")

    def test_第二次不再报告变更(self):
        raw = {"voice": {"volume": 50}}
        once, _c1, _i1 = C.migrate_and_validate(raw)
        _twice, changed2, _i2 = C.migrate_and_validate(once)
        assert changed2 is False, "第二次迁移不该再报 changed"


class TestMigrateRobustness:
    """迁移对脏数据的容忍度——绝不能抛异常（否则启动失败）。"""

    @pytest.mark.parametrize("raw", [
        {},
        {"voice": None},
        {"pets": None},
        {"pets": []},
        {"pets": "不是列表"},
        {"window_geometry": "不是字典"},
        {"未知字段": 123},
    ])
    def test_脏数据不抛异常(self, raw):
        out, _c, _i = C.migrate_and_validate(raw)
        assert isinstance(out, dict)
        # 必须产出可用的关键结构
        assert isinstance(out.get("pets"), list)
        assert isinstance(_voice_of(out), dict)

    def test_缺省配置能补齐(self):
        out = C.migrate_and_validate({})[0]
        # 核心字段必须被补齐
        for key in ("pets", "voice", "city"):
            assert key in out, "迁移后缺 %s" % key


class TestPersonaToPartnerMigration:
    """旧 persona 字段向 partner 声音层的单一数据源迁移与幂等性。"""

    def test_旧persona自动迁入partner且幂等(self):
        raw = {
            "pet_name": "小蓝",
            "persona": "性格：九分撒娇一分傲娇\n说话：短句为主，口语化",
        }
        out, changed, issues = C.migrate_and_validate(raw)
        assert changed is True
        assert "partner.migrated" in issues
        assert not out.get("persona"), "旧 persona 文本应被清空，不再回写"
        pt = out.get("partner") or {}
        assert isinstance(pt, dict)
        voice_txt = C.persona_from_cfg(out)
        assert "撒娇" in voice_txt or "短句" in voice_txt

        # 二次迁移幂等，不再重复触发 partner.migrated
        out2, _c2, issues2 = C.migrate_and_validate(out)
        assert "partner.migrated" not in issues2
        assert C.persona_from_cfg(out2) == voice_txt

    def test_废弃persona参数不影响单一数据源(self):
        out = C.migrate_and_validate({
            "partner": {"identity": {"name": "大肥鱼"}, "personality": "爱吃小鱼干"},
        })[0]
        # 即使注入脏 persona 字段，persona_from_cfg 与 build_system_prompt 仍只认 partner
        out_dirty = dict(out, persona="绝不该出现的旧人设文本")
        assert "绝不该出现" not in C.persona_from_cfg(out_dirty)
        sys_prompt = C.build_system_prompt(
            persona="绝不该出现的旧人设文本", partner=out["partner"],
        )
        assert "绝不该出现" not in sys_prompt
        assert "爱吃小鱼干" in sys_prompt
