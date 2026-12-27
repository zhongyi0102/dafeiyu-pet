# -*- coding: utf-8 -*-
"""Track P3 交互卡状态持久化 / 安全公式引擎 / Calc & Chart 控件测试（隔离临时目录）。"""
from __future__ import annotations

import math
import os
import re
import shutil
import sys
import tempfile

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["DFY_TEST_MODE"] = "1"

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE not in sys.path:
    sys.path.insert(0, BASE)
TESTDIR = os.path.join(tempfile.gettempdir(), "dfy-cards-advanced")
shutil.rmtree(TESTDIR, ignore_errors=True)
os.makedirs(TESTDIR, exist_ok=True)
os.environ["DFY_APP_DIR"] = TESTDIR
os.environ["DFY_BUNDLE_DIR"] = BASE

import pytest  # noqa: E402
from PySide6.QtWidgets import QApplication, QDoubleSpinBox, QSlider  # noqa: E402

from petcore.cards import formula as fm  # noqa: E402
from petcore.cards import state_store as ss  # noqa: E402
from petcore.cards.schema import LiveCardSpec  # noqa: E402
from petcore.cards.widgets_advanced import CalcCardWidget, ChartCardWidget  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


# ---------------- state_store ----------------

def test_make_card_key_stable_and_short():
    k1 = ss.make_card_key("calc", "房贷", '{"a":1}')
    k2 = ss.make_card_key("calc", "房贷", '{"a":1}')
    k3 = ss.make_card_key("calc", "房贷", '{"a":2}')
    assert k1 == k2
    assert k1 != k3
    assert re.fullmatch(r"[0-9a-f]{16}", k1)


def test_state_store_persist_lru_and_delete():
    d = os.path.join(TESTDIR, "store_lru")
    store = ss.CardStateStore(d, max_entries=3)
    assert store.path.endswith(os.path.join("data", "chat", "card_states.json"))
    for i in range(1, 5):
        store.save(f"k{i}", {"value": i})
    assert len(store) == 3
    assert store.get("k1") == {}
    assert store.get("k4") == {"value": 4}
    store.save("k2", {"value": 20})
    store.save("k5", {"value": 5})
    assert len(store) == 3
    assert store.get("k3") == {}
    assert store.get("k2") == {"value": 20}

    reloaded = ss.CardStateStore(d, max_entries=3)
    assert reloaded.get("k2") == {"value": 20}
    assert reloaded.get("k5") == {"value": 5}
    reloaded.delete("k2")
    assert reloaded.get("k2") == {}
    reloaded.clear()
    assert len(reloaded) == 0
    assert len(ss.CardStateStore(d)) == 0


def test_state_store_corrupt_file_fallback():
    d = os.path.join(TESTDIR, "store_corrupt")
    path = os.path.join(d, "data", "chat", "card_states.json")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("{not valid json!!")
    store = ss.CardStateStore(d)
    assert len(store) == 0
    assert store.get("any") == {}
    store.save("k", {"ok": True})
    assert ss.CardStateStore(d).get("k") == {"ok": True}
    with open(path, "w", encoding="utf-8") as fh:
        fh.write('{"cards": [1, 2, 3]}')
    assert len(ss.CardStateStore(d)) == 0


def test_pure_modules_no_qt_and_no_eval():
    for mod in (ss, fm):
        src = open(mod.__file__, "r", encoding="utf-8").read()
        assert "PySide6" not in src
        assert "petcore.chat" not in src and "petcore.app" not in src and "petcore.settings" not in src
        assert not re.search(r"(?<![\w.])eval\s*\(", src)
        assert not re.search(r"(?<![\w.])(exec|compile)\s*\(", src)


# ---------------- formula ----------------

@pytest.mark.parametrize(
    "expr,env,expected",
    [
        ("1 + 2 * 3", {}, 7.0),
        ("(10 - 4) / 2", {}, 3.0),
        ("7 % 3", {}, 1.0),
        ("2 ^ 3", {}, 8.0),
        ("2 ** 10", {}, 1024.0),
        ("-x + 1", {"x": 2}, -1.0),
        ("x * 2 + y", {"x": 3, "y": 4}, 10.0),
        ("pi", {}, math.pi),
        ("e", {}, math.e),
        ("abs(-4)", {}, 4.0),
        ("min(1, 2, 3)", {}, 1.0),
        ("max(1, 5, 3)", {}, 5.0),
        ("round(2.567, 2)", {}, 2.57),
        ("floor(2.9)", {}, 2.0),
        ("ceil(2.1)", {}, 3.0),
        ("clamp(15, 0, 10)", {}, 10.0),
        ("sqrt(16)", {}, 4.0),
        ("pow(2, 5)", {}, 32.0),
        ("if(x > 5, 100, 200)", {"x": 10}, 100.0),
        ("if(x > 5, 100, 200)", {"x": 1}, 200.0),
        ("3 < 5", {}, 1.0),
        ("3 >= 5", {}, 0.0),
        ("2 == 2", {}, 1.0),
        ("2 != 2", {}, 0.0),
    ],
)
def test_eval_formula_valid(expr, env, expected):
    val = fm.eval_formula(expr, env)
    assert val is not None
    assert val == pytest.approx(expected)


@pytest.mark.parametrize(
    "expr,env",
    [
        ('__import__("os").system("echo 1")', {}),
        ("__import__('os').popen('whoami')", {}),
        ("(1).__class__", {}),
        ("x.__class__.__bases__", {"x": 1}),
        ("_private + 1", {"_private": 1}),
        ("__builtins__", {}),
        ("unknown_var + 1", {}),
        ("1 / 0", {}),
        ("1 % 0", {}),
        ("sqrt(-1)", {}),
        ("9 ** 9999", {}),
        ("2 ^ 1000", {}),
        ("1e308 * 10", {}),
        ("1 +", {}),
        ("", {}),
        ("1 + " * 100 + "1", {}),
        ("(" * 40 + "1" + ")" * 40, {}),
        ("[1, 2][0]", {}),
        ("lambda: 1", {}),
        ("open('x')", {}),
        ("abs(1, 2)", {}),
        ("if(1, 2)", {}),
        ("min()", {}),
        ("eval('1+1')", {}),
    ],
)
def test_eval_formula_rejects_unsafe(expr, env):
    assert fm.eval_formula(expr, env) is None


def test_eval_formula_non_string_and_nan_env():
    assert fm.eval_formula(None, {}) is None
    assert fm.eval_formula("x + 1", {"x": float("nan")}) is None
    assert fm.eval_formula("x + 1", {"x": float("inf")}) is None
    assert fm.eval_formula("x + 1", {"x": "bad"}) is None


def test_evaluate_calc_map_order():
    derived = fm.evaluate_calc_map({"a": 2}, {"b": "a * 2", "c": "b + 1", "bad": "1/0", "d": "c * 10"})
    assert derived == {"b": 4.0, "c": 5.0, "d": 50.0}


def test_format_metric_value():
    assert fm.format_metric_value(1234.5, digits=2, prefix="¥", suffix="元") == "¥1,234.50元"
    assert fm.format_metric_value(1234567, digits=0) == "1,234,567"
    assert fm.format_metric_value(None) == "—"
    assert fm.format_metric_value(float("nan")) == "—"
    assert fm.format_metric_value(float("inf")) == "—"
    assert fm.format_metric_value(-12.3, digits=1, suffix="%") == "-12.3%"


# ---------------- widgets ----------------

def _calc_spec() -> LiveCardSpec:
    data = {
        "data": {"price": 100, "rate": 0.05},
        "calc": {"total": "price * (1 + rate)", "monthly": "total / 12"},
        "metrics": [
            {"label": "总价", "key": "total", "prefix": "¥", "digits": 0},
            {"label": "月供", "key": "monthly", "prefix": "¥", "digits": 2, "tone": "ok"},
        ],
        "inputs": [
            {"kind": "slider", "label": "价格", "bind": "price", "min": 0, "max": 200, "step": 10, "prefix": "¥"},
            {"kind": "stepper", "label": "利率", "bind": "rate", "min": 0, "max": 0.2, "step": 0.01},
        ],
    }
    return LiveCardSpec(kind="calc", title="房贷计算", data=data, raw_json="{}")


def test_calc_widget_recalc_and_state(qapp):
    widget = CalcCardWidget(_calc_spec(), dark=False)
    events: list[dict] = []
    replies: list[str] = []
    widget.state_changed.connect(events.append)
    widget.reply_requested.connect(replies.append)

    assert widget._metric_labels["total"].text() == "¥105"
    assert widget._metric_labels["monthly"].text() == "¥8.75"

    slider = widget.findChildren(QSlider)[0]
    slider.setValue(15)  # price = 150
    assert events and events[-1]["values"]["price"] == pytest.approx(150.0)
    assert widget._metric_labels["total"].text() == "¥158"
    assert widget._metric_labels["monthly"].text() == "¥13.12"

    spin = widget.findChildren(QDoubleSpinBox)[0]
    spin.setValue(0.1)  # total = 150 * 1.1 = 165
    assert widget._metric_labels["total"].text() == "¥165"
    assert widget._metric_labels["monthly"].text() == "¥13.75"

    exported = widget.export_state()
    assert exported["values"]["price"] == pytest.approx(150.0)
    assert exported["derived"]["total"] == pytest.approx(165.0)

    restored = CalcCardWidget(_calc_spec(), initial_state=exported)
    assert restored._metric_labels["total"].text() == "¥165"
    assert restored.export_state()["values"]["price"] == pytest.approx(150.0)
    assert restored.findChildren(QSlider)[0].value() == 15

    restored.set_dark_mode(True)
    assert restored.is_dark

    widget.sync_button.click()
    assert replies and "房贷计算" in replies[-1] and "¥165" in replies[-1]

    pix = widget.grab()
    assert not pix.isNull() and pix.width() > 0


@pytest.mark.parametrize("kind", ["bar", "line", "area"])
@pytest.mark.parametrize("dark", [False, True])
def test_chart_widget_render(qapp, kind, dark):
    data = {
        "chart_kind": kind,
        "labels": ["一月", "二月", "三月", "四月"],
        "values": [12.5, 30, 22.8, 45],
        "unit": "万",
        "subtitle": "近四月收入",
    }
    spec = LiveCardSpec(kind="chart", title="收入趋势", data=data, raw_json="{}")
    widget = ChartCardWidget(spec, dark=dark)
    widget.resize(420, 320)
    widget.show()
    qapp.processEvents()
    pix = widget.grab()
    assert not pix.isNull()
    assert pix.width() > 0 and pix.height() > 0
    img = pix.toImage()
    colors = set()
    for x in range(10, img.width(), 25):
        for y in range(10, img.height(), 25):
            colors.add(img.pixel(x, y))
    assert len(colors) > 2
    out_png = os.path.join(TESTDIR, f"chart_{kind}_{'dark' if dark else 'light'}.png")
    assert pix.save(out_png)
    assert os.path.getsize(out_png) > 200
    widget.close()

    other = ChartCardWidget(spec, dark=not dark)
    other.set_dark_mode(dark)
    assert other.is_dark is dark
    assert other.export_state()["values"] == [12.5, 30.0, 22.8, 45.0]
    other.close()


def test_chart_widget_empty_and_line_single_point(qapp):
    empty = LiveCardSpec(kind="chart", title="空图", data={"chart_kind": "bar", "labels": [], "values": []}, raw_json="{}")
    w = ChartCardWidget(empty)
    w.resize(300, 240)
    w.show()
    qapp.processEvents()
    assert not w.grab().isNull()
    w.close()
    single = LiveCardSpec(kind="chart", title="单点", data={"chart_kind": "line", "labels": ["A"], "values": [5]}, raw_json="{}")
    w2 = ChartCardWidget(single)
    w2.resize(300, 240)
    w2.show()
    qapp.processEvents()
    assert not w2.grab().isNull()
    w2.close()
