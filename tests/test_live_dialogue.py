# -*- coding: utf-8 -*-
from petcore.voice.live_dialogue import (
    StreamingSentenceSplitter,
    ThinkingFillerController,
)


class FakeClock:
    def __init__(self, start: float = 0.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, delta: float) -> None:
        self.now += delta


def feed_char_by_char(splitter: StreamingSentenceSplitter, text: str) -> list[tuple[int, str]]:
    emitted: list[tuple[int, str]] = []
    for idx, ch in enumerate(text):
        for sentence in splitter.feed(ch):
            emitted.append((idx, sentence))
    return emitted


def test_streaming_first_sentence_emitted_immediately() -> None:
    splitter = StreamingSentenceSplitter(
        first_min_chars=4, normal_min_chars=8, max_chars=45
    )
    text = "你好呀，今天天气不错。我们一起去散步吧！"
    emitted = feed_char_by_char(splitter, text)
    sentences = [s for _, s in emitted] + splitter.flush()

    assert emitted, "首句应被及时吐出"
    first_idx, first_sentence = emitted[0]
    assert "你好呀" in first_sentence
    # 首句必须在句子结束处就出来，而不是等整段文本结束
    assert first_sentence == "你好呀，今天天气不错。"
    assert first_idx < len(text) - 1
    assert sentences == ["你好呀，今天天气不错。", "我们一起去散步吧！"]


def test_first_sentence_short_comma_break() -> None:
    splitter = StreamingSentenceSplitter(first_min_chars=4, normal_min_chars=8)
    # 首句 4 字 + 逗号即可抢跑
    out: list[str] = []
    for ch in "我马上就到了，":
        out.extend(splitter.feed(ch))
    assert out == ["我马上就到了，"]


def test_leading_action_not_split() -> None:
    splitter = StreamingSentenceSplitter(first_min_chars=4, normal_min_chars=8)
    emitted = feed_char_by_char(splitter, "（眨眨眼）你好呀，今天很开心。")
    sentences = [s for _, s in emitted]
    assert sentences
    for s in sentences:
        assert "眨眨眼" not in s
        assert "（" not in s and "）" not in s
    # 动作不能把首句截断：首个输出必须包含完整可读内容
    assert sentences[0].startswith("你好呀，")


def test_mid_sentence_star_action_not_split() -> None:
    splitter = StreamingSentenceSplitter(first_min_chars=4, normal_min_chars=8)
    emitted = feed_char_by_char(splitter, "今天真的好开心*转圈圈*呀，我们走吧。")
    joined = "".join(s for _, s in emitted) + "".join(splitter.flush())
    assert "转圈圈" not in joined
    assert "呀，我们走吧" in joined


def test_code_block_skipped() -> None:
    splitter = StreamingSentenceSplitter(first_min_chars=4, normal_min_chars=8)
    text = "我来看看。\n```python\nprint('hello')\n```\n好了。"
    outputs: list[str] = []
    for ch in text:
        outputs.extend(splitter.feed(ch))
    outputs.extend(splitter.flush())
    joined = "".join(outputs)
    assert "print" not in joined
    assert "我来看看。" in joined


def test_flush_returns_tail() -> None:
    splitter = StreamingSentenceSplitter(first_min_chars=4, normal_min_chars=8)
    out = splitter.feed("这是一个比较长的没有结束标点的句子")
    assert out == []
    tail = splitter.flush()
    assert tail == ["这是一个比较长的没有结束标点的句子"]
    assert splitter.flush() == []


def test_reset_clears_state() -> None:
    splitter = StreamingSentenceSplitter(first_min_chars=4, normal_min_chars=8)
    splitter.feed("残留的文本")
    splitter.reset()
    assert splitter.flush() == []


# ---------------------------------------------------------------- 垫词调度器
def test_no_filler_before_delay() -> None:
    clock = FakeClock()
    ctrl = ThinkingFillerController(delay_sec=1.2, cooldown_sec=6.0, clock=clock)
    ctrl.start_turn("t1")
    clock.advance(1.19)
    assert ctrl.should_trigger_filler("t1") is False


def test_filler_triggers_after_delay_once() -> None:
    clock = FakeClock()
    ctrl = ThinkingFillerController(delay_sec=1.2, cooldown_sec=6.0, clock=clock)
    ctrl.start_turn("t1")
    clock.advance(1.2)
    assert ctrl.should_trigger_filler("t1") is True
    clock.advance(5.0)
    assert ctrl.should_trigger_filler("t1") is False  # 单轮只触发一次


def test_cooldown_blocks_next_turn() -> None:
    clock = FakeClock()
    ctrl = ThinkingFillerController(delay_sec=1.2, cooldown_sec=6.0, clock=clock)
    ctrl.start_turn("t1")
    clock.advance(1.2)
    assert ctrl.should_trigger_filler("t1") is True

    # 冷却内新开一轮：不触发
    clock.advance(1.3)
    ctrl.start_turn("t2")
    clock.advance(1.2)
    assert ctrl.should_trigger_filler("t2") is False

    # 冷却结束后再开一轮：可以触发
    clock.advance(6.2)
    ctrl.start_turn("t3")
    clock.advance(1.2)
    assert ctrl.should_trigger_filler("t3") is True

    # 冷却边界：刚好满 cooldown_sec 即可再次触发
    ctrl2 = ThinkingFillerController(delay_sec=1.2, cooldown_sec=6.0, clock=clock)
    ctrl2.start_turn("a")
    clock.advance(1.2)
    assert ctrl2.should_trigger_filler("a") is True
    clock.advance(6.0)
    ctrl2.start_turn("b")
    clock.advance(1.2)
    assert ctrl2.should_trigger_filler("b") is True


def test_mark_first_sentence_stops_filler() -> None:
    clock = FakeClock()
    ctrl = ThinkingFillerController(delay_sec=1.2, cooldown_sec=6.0, clock=clock)
    ctrl.start_turn("t1")
    ctrl.mark_first_sentence("t1")
    clock.advance(10.0)
    assert ctrl.should_trigger_filler("t1") is False


def test_cancel_stops_filler() -> None:
    clock = FakeClock()
    ctrl = ThinkingFillerController(delay_sec=1.2, cooldown_sec=6.0, clock=clock)
    ctrl.start_turn("t1")
    clock.advance(1.0)
    ctrl.cancel("t1")
    clock.advance(1.0)
    assert ctrl.should_trigger_filler("t1") is False

    # 无参数 cancel 等价于取消当前轮
    ctrl.start_turn("t2")
    ctrl.cancel()
    clock.advance(2.0)
    assert ctrl.should_trigger_filler("t2") is False


def test_wrong_turn_id_ignored() -> None:
    clock = FakeClock()
    ctrl = ThinkingFillerController(delay_sec=1.2, cooldown_sec=6.0, clock=clock)
    ctrl.start_turn("t1")
    clock.advance(2.0)
    assert ctrl.should_trigger_filler("other") is False
    assert ctrl.should_trigger_filler("t1") is True
