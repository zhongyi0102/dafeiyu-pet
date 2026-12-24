# -*- coding: utf-8 -*-
from petcore.memory.extract import build_prompt, parse_ops
from petcore import privacy


def _parse(js):
    return parse_ops(js, set(), set())[0]


def test_self_op_accepted():
    ops = _parse('{"ops":[{"op":"SELF","attr":"Lunch","text":"我中午吃了小面"}]}')
    assert ops == [{"op": "SELF", "attr": "lunch", "text": "我中午吃了小面"}]
    kept, _ = privacy.filter_ops(ops)
    assert kept == ops


def test_self_op_conservative():
    for t in ("你可以吃面", "我今天吃什么好？", "建议你早点睡", "我可能会去吃面", "字" * 41):
        assert _parse('{"ops":[{"op":"SELF","attr":"x","text":"%s"}]}' % t) == []
    assert _parse('{"ops":[{"op":"SELF","text":"我吃了面"}]}') == []


def test_prompt_self_section_optional():
    assert "【桌宠自述片段】" not in build_prompt(["user: hi"], [], "t")
    assert "【桌宠自述片段】" in build_prompt(["user: hi"], [], "t", ["assistant: 吃了面"])
