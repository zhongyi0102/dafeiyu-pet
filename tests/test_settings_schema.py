# -*- coding: utf-8 -*-
"""test_settings_schema.py — 设置层声明式字段引擎（纯逻辑 + Qt 绑定器）单元测试。"""
from petcore.settings.schema import (
    SchemaField, SchemaPage, compute_dirty_changes, get_path,
    is_field_visible, merge_patch, set_path, validate_field_value,
)


def _sample_page():
    return SchemaPage(
        page_id="demo_proactive",
        title="主动搭话",
        fields=(
            SchemaField("proactive.enabled", "开启主动搭话", "toggle", tier="basic", default=False),
            SchemaField(
                "proactive.cooldown_min", "冷却间隔", "spin", tier="basic",
                default=15, min_val=1, max_val=180, suffix=" 分钟",
                visible_when=lambda st: bool(st.get("proactive.enabled")),
            ),
            SchemaField(
                "proactive.tone", "语气预设", "combo", tier="basic", default="normal",
                choices=(("自然", "normal"), ("温柔", "gentle"), ("简短", "short")),
            ),
            SchemaField(
                "proactive.dedup_threshold", "屏幕去重阈值", "dspin", tier="advanced",
                default=0.12, min_val=0.01, max_val=1.0, step=0.01,
            ),
            SchemaField(
                "proactive.debug_tag", "调试标记", "text", tier="advanced", default="",
                validator=lambda v: (" " not in str(v), "不能含空格"),
            ),
        ),
    )


def test_schema_pure_logic_paths_tiers_and_dirty_diff():
    page = _sample_page()
    assert [f.key for f in page.basic_fields()] == [
        "proactive.enabled", "proactive.cooldown_min", "proactive.tone",
    ]
    assert [f.key for f in page.advanced_fields()] == [
        "proactive.dedup_threshold", "proactive.debug_tag",
    ]

    cfg = {"proactive": {"enabled": False, "cooldown_min": 15, "keep_other": 99}}
    assert get_path(cfg, "proactive.cooldown_min") == 15
    assert get_path(cfg, "proactive.missing", "fallback") == "fallback"

    # 显隐联动
    f_cd = page.field_by_key("proactive.cooldown_min")
    assert is_field_visible(f_cd, {"proactive.enabled": False}) is False
    assert is_field_visible(f_cd, {"proactive.enabled": True}) is True

    # 校验边界与自定义校验器
    assert validate_field_value(f_cd, 0)[0] is False
    assert validate_field_value(f_cd, 30)[0] is True
    f_tag = page.field_by_key("proactive.debug_tag")
    assert validate_field_value(f_tag, "bad tag")[0] is False

    # 脏检查只产出变更项且不破坏同级字段
    patch, errs = compute_dirty_changes(page.fields, cfg, {
        "proactive.enabled": True,
        "proactive.cooldown_min": 15,  # 未变
        "proactive.dedup_threshold": 0.25,
    })
    assert errs == []
    assert patch == {"proactive": {"enabled": True, "dedup_threshold": 0.25}}
    merged = merge_patch(cfg, patch)
    assert merged["proactive"]["keep_other"] == 99
    assert merged["proactive"]["enabled"] is True

    # set_path 嵌套构造
    box = {}
    set_path(box, "a.b.c", 42)
    assert box == {"a": {"b": {"c": 42}}}


def test_schema_form_binder_qt_lifecycle():
    from PySide6.QtWidgets import QVBoxLayout, QWidget
    from conftest import get_qapp
    from petcore.settings.schema_binder import SchemaFormBinder

    app = get_qapp()
    page = _sample_page()
    host = QWidget()
    lay = QVBoxLayout(host)
    events = []
    binder = SchemaFormBinder(page, parent=host, on_change=lambda k, v: events.append((k, v)))
    basic_box, adv_sec = binder.build_into(lay)
    assert basic_box is not None and adv_sec is not None

    binder.load_from_cfg({"proactive": {"enabled": False, "cooldown_min": 20, "tone": "normal"}})
    # enabled=False 时 cooldown_min 行应被隐藏
    assert binder._rows["proactive.cooldown_min"].isHidden() is True
    # 未修改时无脏补丁
    assert binder.dirty_patch() == ({}, [])

    # 打开开关并修改高级参数
    binder._widgets["proactive.enabled"].setChecked(True)
    binder._widgets["proactive.dedup_threshold"].setValue(0.30)
    assert binder._rows["proactive.cooldown_min"].isHidden() is False
    assert any(k == "proactive.enabled" and v is True for k, v in events)

    committed = []
    ok, errs = binder.commit(lambda patch: (committed.append(patch) or True))
    assert ok is True and errs == []
    assert committed == [{"proactive": {"enabled": True, "dedup_threshold": 0.30}}]
    # 提交后基线同步，再次 dirty_patch 为空
    assert binder.dirty_patch() == ({}, [])

    host.close()
    host.deleteLater()
    app.processEvents()


def test_screen_watch_schema_and_packaging_manifest():
    import ast
    import os
    from petcore.settings.proactive_watch import SCREEN_WATCH_SCHEMA

    assert [f.key for f in SCREEN_WATCH_SCHEMA.basic_fields()] == ["enabled", "mode"]
    assert [f.key for f in SCREEN_WATCH_SCHEMA.advanced_fields()] == [
        "cooldown_sec_min", "daily_cap", "dwell_sec", "min_idle_sec",
    ]
    base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    spec_src = open(os.path.join(base, "桌宠.spec"), encoding="utf-8").read()
    ast.parse(spec_src)
    assert 'assets/data' in spec_src
    assert 'collect_submodules("petcore")' in spec_src
    assert 'tools/_separate.py' in spec_src and 'tools/rvc_convert_cli.py' in spec_src
