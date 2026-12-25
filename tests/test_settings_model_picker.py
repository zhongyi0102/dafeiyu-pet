# -*- coding: utf-8 -*-
"""Wave 16：模型选择器纯逻辑 + 弹窗离屏测试。

覆盖：
  1. infer_model_tags / filter_and_sort_models（筛选、搜索、置顶、去上限）
  2. ModelPickerDialog 离屏：实时搜索、胶囊切换、双击确认、set_models 动态更新
"""
import os
import sys

import pytest

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE not in sys.path:
    sys.path.insert(0, BASE)

from petcore.settings import model_picker_logic as MPL

# ---------- 纯逻辑 ----------

def test_infer_tags_keyword_and_caps():
    """按名推导 + caps["vision"] 覆盖名字判断。"""
    assert MPL.infer_model_tags("gpt-4o") == ["看图"]
    assert MPL.infer_model_tags("gemini-2.5-pro") == ["看图"]
    assert MPL.infer_model_tags("claude-sonnet-4") == ["看图"]
    assert MPL.infer_model_tags("glm-4-flash") == ["免费"]
    assert MPL.infer_model_tags("deepseek-r1") == ["推理"]
    # caps 优先于名字：名字不像视觉但元数据说能看图
    assert MPL.infer_model_tags("some-text-model",
                                caps={"vision": True}) == ["看图"]


def test_infer_tags_verified_and_order():
    """verified=True 加「已验证」，且标签按统一展示序排列。"""
    tags = MPL.infer_model_tags("gpt-4o", verified=True)
    assert tags == ["已验证", "看图"]
    # 已验证 + 免费 + 推理：展示顺序 固定
    tags = MPL.infer_model_tags("glm-4v-flash-reasoner", verified=True)
    assert tags == ["已验证", "看图", "免费", "推理"]


def test_filter_mode_vision_only():
    """mode=vision 只留带「看图」标签的。"""
    models = ["gpt-4o", "glm-4-flash", "deepseek-r1", "text-embed"]
    out = MPL.filter_and_sort_models(models, mode="vision")
    assert [it["id"] for it in out] == ["gpt-4o"]


def test_filter_mode_free_and_verified():
    """mode=free / verified 的筛选。"""
    models = ["gpt-4o", "glm-4-flash", "deepseek-r1"]
    assert [it["id"] for it in MPL.filter_and_sort_models(
        models, mode="free")] == ["glm-4-flash"]
    out = MPL.filter_and_sort_models(
        models, mode="verified", verified_set={"deepseek-r1"})
    assert [it["id"] for it in out] == ["deepseek-r1"]


def test_filter_query_matches_id_and_tag():
    """query 匹配模型 ID（不区分大小写）或标签。"""
    models = ["gpt-4o", "glm-4-flash", "deepseek-r1"]
    assert [it["id"] for it in MPL.filter_and_sort_models(
        models, query="GPT")] == ["gpt-4o"]
    assert [it["id"] for it in MPL.filter_and_sort_models(
        models, query="免费")] == ["glm-4-flash"]
    assert MPL.filter_and_sort_models(models, query="不存在") == []


def test_filter_current_on_top_and_dedup():
    """当前选中置顶；重复模型只留一个；数量不截断。"""
    models = ["b-model", "a-model", "a-model", "cur-model"]
    out = MPL.filter_and_sort_models(models, current="cur-model")
    assert [it["id"] for it in out] == ["cur-model", "a-model", "b-model"]
    assert all(it["selected"] is (it["id"] == "cur-model") for it in out)


def test_filter_no_truncation_over_eight():
    """超过 8 个模型全部保留（解除旧展示上限）。"""
    models = ["m%02d" % i for i in range(20)]
    out = MPL.filter_and_sort_models(models)
    assert len(out) == 20


# ---------- 弹窗（离屏） ----------

@pytest.fixture()
def qapp():
    from conftest import get_qapp
    return get_qapp()


def _make_dialog(models, **kw):
    from petcore.settings.model_picker_dialog import ModelPickerDialog
    return ModelPickerDialog(None, models=models, **kw)


def test_dialog_search_realtime_filter(qapp):
    """输入搜索词实时过滤列表。"""
    dlg = _make_dialog(["gpt-4o", "glm-4-flash", "deepseek-r1"])
    dlg._search.setText("flash")
    assert dlg._list.count() == 1
    assert dlg._list.item(0).data(0x100) == "glm-4-flash"  # Qt.UserRole
    dlg._search.setText("")
    assert dlg._list.count() == 3


def test_dialog_capsule_switch(qapp):
    """切换胶囊筛选：看图只剩视觉模型。"""
    dlg = _make_dialog(["gpt-4o", "glm-4-flash", "deepseek-r1"])
    dlg._select_mode("vision")
    assert dlg._list.count() == 1
    assert dlg._list.item(0).data(0x100) == "gpt-4o"
    dlg._select_mode("free")
    assert dlg._list.count() == 1
    assert dlg._list.item(0).data(0x100) == "glm-4-flash"


def test_dialog_double_click_confirms(qapp):
    """双击行 → accept，selected_model() 返回该模型。"""
    from PySide6.QtWidgets import QDialog
    dlg = _make_dialog(["gpt-4o", "glm-4-flash"], current="glm-4-flash")
    item = dlg._list.item(1)          # gpt-4o
    dlg._list.setCurrentItem(item)
    dlg._on_double_click(item)
    assert dlg.result() == QDialog.DialogCode.Accepted
    assert dlg.selected_model() == "gpt-4o"


def test_dialog_set_models_dynamic_update(qapp):
    """set_models 动态换源并保留搜索/模式上下文。"""
    dlg = _make_dialog(["gpt-4o"], mode="vision", current="gpt-4o")
    dlg._search.setText("zzz")
    assert dlg._list.count() == 0
    # text-only 无看图标签被 vision 模式滤掉；glm-4v 靠 caps 判为看图
    dlg.set_models(["gpt-4o", "glm-4v", "text-only"],
                   caps_map={"glm-4v": {"vision": True}})
    assert dlg._list.count() == 0  # 搜索词 "zzz" 仍生效
    dlg._search.clear()
    assert dlg._list.count() == 2
    assert dlg._list.item(0).data(0x100) == "gpt-4o"  # 当前选中仍置顶


def test_dialog_refresh_callback(qapp):
    """刷新按钮置灰 + 文案，回调拿到自身；异常时自动复原。"""
    calls = []
    dlg = _make_dialog(["gpt-4o"], on_refresh=lambda d: calls.append(d))
    dlg._on_refresh_clicked()
    assert calls == [dlg]
    assert dlg._refresh_btn.text() == "刷新中..."
    assert not dlg._refresh_btn.isEnabled()
    dlg._reset_refresh_btn()
    assert dlg._refresh_btn.text() == "刷新列表"
    assert dlg._refresh_btn.isEnabled()


def test_dialog_count_label(qapp):
    """计数行文案。"""
    dlg = _make_dialog(["a", "b", "c"])
    assert "共 3 个模型" in dlg._count_label.text()
    dlg._select_mode("vision")
    assert "当前筛选 0 个" in dlg._count_label.text()


def test_string_caps_map_does_not_crash():
    """回归：_vision_caps 值为字符串（如 'vision'/'text'）时不崩溃，正确识别看图标签。"""
    out = MPL.filter_and_sort_models(
        ["doubao-1.5-vision-pro", "step-3.7-flash", "plain-text"],
        mode="vision",
        caps_map={"step-3.7-flash": "vision", "plain-text": "text"},
    )
    ids = [it["id"] for it in out]
    assert "doubao-1.5-vision-pro" in ids
    assert "step-3.7-flash" in ids
    assert "plain-text" not in ids
