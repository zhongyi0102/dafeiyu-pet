# -*- coding: utf-8 -*-


def test_fact_labels_split_user_and_self():
    from petcore.memory.recall_router import format_active_facts_yaml
    facts = [
        {"entity": "pet", "attr": "lunch", "value": "面"},
        {"entity": "user", "attr": "city", "value": "重庆"},
        {"attr": "nickname", "value": "小鱼"},
    ]
    out = format_active_facts_yaml(facts, labeled=True)
    assert out.count("【关于用户】") == 1 and out.count("【关于你自己】") == 1
    assert "【" not in format_active_facts_yaml(facts)

