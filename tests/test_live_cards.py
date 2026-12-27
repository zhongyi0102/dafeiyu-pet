# -*- coding: utf-8 -*-
"""Track 1 聊天原生交互卡隔离单测：不弹窗、不碰真实数据。"""
from __future__ import annotations

import json
import os
import shutil
import tempfile

os.environ.setdefault("DFY_TEST_MODE", "1")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_TESTDIR = os.path.join(tempfile.gettempdir(), "dfy-live-cards")
shutil.rmtree(_TESTDIR, ignore_errors=True)
os.makedirs(_TESTDIR, exist_ok=True)
os.environ["DFY_APP_DIR"] = _TESTDIR

from PySide6.QtWidgets import QApplication  # noqa: E402

from petcore.cards import (  # noqa: E402
    LiveCardSpec,
    build_card_protocol_hint,
    build_live_card_widget,
    build_local_checklist_card,
    build_local_timer_card,
    detect_card_intent,
    parse_live_cards,
)
from petcore.cards.widgets_basic import ChecklistCardWidget, TimerCardWidget  # noqa: E402
from petcore.cards.widgets_interactive import (  # noqa: E402
    ChoicesCardWidget,
    QuizCardWidget,
)

_APP = QApplication.instance() or QApplication([])


def _spec(kind: str, title: str, **data) -> LiveCardSpec:
    return LiveCardSpec(kind=kind, title=title, data=data, raw_json=json.dumps(data, ensure_ascii=False))


def _has_opaque_pixel(widget) -> bool:
    img = widget.grab().toImage()
    if img.isNull() or img.width() <= 0 or img.height() <= 0:
        return False
    for y in range(0, img.height(), max(1, img.height() // 20)):
        for x in range(0, img.width(), max(1, img.width() // 20)):
            if img.pixelColor(x, y).alpha() > 0:
                return True
    return False


# ---------- schema: parse_live_cards ----------

def test_parse_valid_card_strips_block():
    text = "给你定好啦：\n```dfy-card\n{\"kind\":\"timer\",\"title\":\"专注\",\"minutes\":25}\n```\n加油！"
    body, specs = parse_live_cards(text)
    assert len(specs) == 1
    spec = specs[0]
    assert spec.kind == "timer" and spec.title == "专注"
    assert spec.data["minutes"] == 25
    assert "dfy-card" not in body
    assert "给你定好啦" in body and "加油" in body


def test_parse_multiple_and_all_kinds():
    text = "\n".join([
        build_local_timer_card(10, "短番茄"),
        build_local_checklist_card("旅行清单", ["护照", "充电器"]),
        '```dfy-card\n{"kind":"choices","title":"吃啥","options":["面","饭"]}\n```',
        '```dfy-card\n{"kind":"quiz","title":"算术","question":"1+1?","options":["1","2"],"answer":1}\n```',
    ])
    body, specs = parse_live_cards(text)
    assert [s.kind for s in specs] == ["timer", "checklist", "choices", "quiz"]
    assert specs[1].data["items"] == ["护照", "充电器"]
    assert body == ""


def test_parse_invalid_keeps_original_without_raising():
    bad_json = "```dfy-card\n{not json}\n```"
    bad_kind = '```dfy-card\n{"kind":"unknown","title":"x"}\n```'
    bad_fields = '```dfy-card\n{"kind":"quiz","question":"q","options":["a"]}\n```'
    non_dict = "```dfy-card\n[1,2,3]\n```"
    huge = '```dfy-card\n{"kind":"checklist","title":"' + ("长" * 9000) + '","items":["a"]}\n```'
    text = "前言\n" + "\n".join([bad_json, bad_kind, bad_fields, non_dict, huge]) + "\n后记"
    body, specs = parse_live_cards(text)
    assert specs == []
    for piece in ("{not json}", "unknown", '"question":"q"', "[1,2,3]", "长" * 100):
        assert piece in body
    assert "前言" in body and "后记" in body


def test_parse_mixed_valid_and_invalid():
    text = (
        "开头\n```dfy-card\n{bad}\n```\n"
        '```dfy-card\n{"kind":"checklist","title":"清单","items":["a"]}\n```\n结尾'
    )
    body, specs = parse_live_cards(text)
    assert len(specs) == 1 and specs[0].kind == "checklist"
    assert "{bad}" in body and "结尾" in body


def test_parse_empty_text():
    assert parse_live_cards("") == ("", [])


def test_local_builders_roundtrip():
    body, specs = parse_live_cards(build_local_timer_card(5))
    assert body == "" and specs[0].kind == "timer" and specs[0].data["minutes"] == 5
    body, specs = parse_live_cards(build_local_checklist_card("待办", ["写代码", "喝水"]))
    assert body == "" and specs[0].data["items"] == ["写代码", "喝水"]


# ---------- schema: intent + hint ----------

def test_detect_card_intent_hits():
    assert detect_card_intent("来个25分钟番茄钟") == "timer"
    assert detect_card_intent("帮我定个时") == "timer"
    assert detect_card_intent("帮我列个清单") == "checklist"
    assert detect_card_intent("把这拆成步骤") == "checklist"
    assert detect_card_intent("给我几个选项") == "choices"
    assert detect_card_intent("二选一，你帮我选") == "choices"
    assert detect_card_intent("考考我") == "quiz"
    assert detect_card_intent("出个题") == "quiz"


def test_detect_card_intent_no_false_positive():
    for text in ("今天天气怎么样", "我有点累了", "讲个笑话", "晚上吃什么好呢", "我好困啊", "", "   "):
        assert detect_card_intent(text) == "", text


def test_protocol_hint_length_and_empty():
    assert build_card_protocol_hint("") == ""
    assert build_card_protocol_hint("nope") == ""
    for kind in ("timer", "checklist", "choices", "quiz"):
        hint = build_card_protocol_hint(kind)
        assert hint and "dfy-card" in hint
        assert len(hint) <= 260
        assert f'"kind":"{kind}"' in hint


# ---------- widgets ----------

def test_timer_card_steps_to_finish():
    w = TimerCardWidget(_spec("timer", "番茄", minutes=1))
    finished: list[str] = []
    w.timer_finished.connect(finished.append)
    assert w.digits_label.text() == "01:00"
    assert w.remaining == 60
    w.start()
    assert w.running and w.start_button.text() == "暂停"
    w.pause()
    assert not w.running and w.start_button.text() == "继续"
    for _ in range(59):
        w.step_second()
    assert w.digits_label.text() == "00:01" and finished == []
    w.step_second()
    assert w.digits_label.text() == "00:00"
    assert finished == ["番茄"]
    assert not w.running and not w.start_button.isEnabled()
    w.step_second()  # 归零后再推进不重复触发
    assert finished == ["番茄"]
    w.reset()
    assert w.remaining == 60 and w.start_button.isEnabled()


def test_timer_card_seconds_field():
    w = TimerCardWidget(_spec("timer", "快计时", seconds=3))
    finished: list[str] = []
    w.timer_finished.connect(finished.append)
    for _ in range(3):
        w.step_second()
    assert finished == ["快计时"]


def test_checklist_card_toggle_and_feedback():
    w = ChecklistCardWidget(_spec("checklist", "清单", items=["写代码", "喝水", "运动"]))
    progress: list[tuple[int, int]] = []
    replies: list[str] = []
    w.progress_changed.connect(lambda d, t: progress.append((d, t)))
    w.reply_requested.connect(replies.append)
    assert len(w.boxes) == 3 and w.progress_label.text() == "0/3 已完成"
    w.boxes[0].setChecked(True)
    w.boxes[2].setChecked(True)
    assert progress == [(1, 3), (2, 3)]
    assert w.progress_label.text() == "2/3 已完成"
    assert w.progress.value() == 2
    w.feedback_button.click()
    assert len(replies) == 1
    assert "2/3" in replies[0] and "写代码" in replies[0] and "喝水" in replies[0]


def test_choices_card_option_locks_and_replies():
    w = ChoicesCardWidget(_spec("choices", "午饭", options=["红烧牛肉面", "番茄炒蛋"]))
    replies: list[str] = []
    w.reply_requested.connect(replies.append)
    w.option_buttons[0].click()
    assert replies == ["我选了：红烧牛肉面"]
    assert w.locked and w.selected_value == "红烧牛肉面"
    assert all(not b.isEnabled() for b in w.option_buttons)
    w.option_buttons[1].click()
    assert replies == ["我选了：红烧牛肉面"]  # 锁定后不重复回传


def test_choices_card_rating_locks_and_replies():
    w = ChoicesCardWidget(_spec("choices", "今晚安排", rating_max=5))
    replies: list[str] = []
    w.reply_requested.connect(replies.append)
    assert len(w.star_buttons) == 5
    w.star_buttons[4].click()
    assert replies == ["给「今晚安排」打了 5/5 分"]
    assert w.locked
    assert [b.isChecked() for b in w.star_buttons] == [True] * 5
    w.star_buttons[0].click()
    assert len(replies) == 1
    assert [b.isChecked() for b in w.star_buttons] == [True] * 5


def test_quiz_card_correct_wrong_retry():
    spec = _spec("quiz", "算术", question="1+1=?", options=["1", "2", "3"], answer=1, explain="基础加法")
    w = QuizCardWidget(spec)
    answers: list[bool] = []
    replies: list[str] = []
    w.answered.connect(answers.append)
    w.reply_requested.connect(replies.append)
    w.option_buttons[0].click()  # 错
    assert answers == [False] and replies == []
    assert not w.retry_button.isHidden()
    assert w.feedback_label.objectName() == "cardFeedbackBad"
    w.retry_button.click()
    assert w.retry_button.isHidden() and all(b.isEnabled() for b in w.option_buttons)
    w.option_buttons[1].click()  # 对
    assert answers == [False, True]
    assert w.solved and w.feedback_label.objectName() == "cardFeedbackOk"
    assert "基础加法" in w.feedback_label.text()
    assert len(replies) == 1 and "2" in replies[0]
    assert all(not b.isEnabled() for b in w.option_buttons)
    w.option_buttons[2].click()  # 已答对后不再响应
    assert answers == [False, True]


def test_quiz_card_string_answer():
    w = QuizCardWidget(_spec("quiz", "选择", question="天是?", options=["蓝的", "红的"], answer="蓝的"))
    answers: list[bool] = []
    w.answered.connect(answers.append)
    w.option_buttons[0].click()
    assert answers == [True] and w.solved


def test_factory_returns_widgets_and_none_for_unknown():
    specs = [
        _spec("timer", "t", minutes=5),
        _spec("checklist", "c", items=["a"]),
        _spec("choices", "ch", options=["a", "b"]),
        _spec("quiz", "q", question="?", options=["a", "b"], answer=0),
    ]
    expected = [TimerCardWidget, ChecklistCardWidget, ChoicesCardWidget, QuizCardWidget]
    for spec, cls in zip(specs, expected):
        w = build_live_card_widget(spec)
        assert isinstance(w, cls)
    assert build_live_card_widget(LiveCardSpec(kind="nope", title="x", data={}, raw_json="{}")) is None


def test_render_light_and_dark_non_empty():
    specs = [
        _spec("timer", "番茄钟", minutes=25),
        _spec("checklist", "清单", items=["第一步", "第二步"]),
        _spec("choices", "选一个", options=["红烧牛肉面", "番茄炒蛋"], rating_max=5),
        _spec("quiz", "小测验", question="1+1=?", options=["1", "2"], answer=1, explain="基础加法"),
    ]
    for dark in (False, True):
        for spec in specs:
            w = build_live_card_widget(spec, dark=dark)
            assert w is not None
            w.resize(360, 240)
            w.show()
            _APP.processEvents()
            assert _has_opaque_pixel(w), (spec.kind, dark)
            w.set_dark_mode(not dark)
            _APP.processEvents()
            assert _has_opaque_pixel(w), (spec.kind, "toggled")
            w.close()
