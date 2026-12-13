# -*- coding: utf-8 -*-
"""全皮肤通用程序化动作引擎单元测试。"""


def test_proc_actions_all_five_and_spin_views():
    from petcore.proc_actions import PROC_ACTIONS, eval_music_sway, eval_proc_action

    # 5 种动作在起/中/末进度均返回 6 元组且数值合法
    for name in PROC_ACTIONS:
        for p in (0.0, 0.25, 0.5, 0.75, 1.0):
            rot, sx, sy, dx, dy, view = eval_proc_action(name, p, strength=1.0)
            assert all(isinstance(v, float) for v in (rot, sx, sy, dx, dy))
            assert view is None or (isinstance(view, tuple) and len(view) == 2)

    # spin_360 必须依次经过 正面 -> 侧面(-1) -> 背面 -> 侧面(1) -> 正面
    seq = [eval_proc_action("spin_360", p)[5] for p in (0.05, 0.25, 0.50, 0.75, 0.95)]
    assert seq == [("正面", 1), ("侧面", -1), ("背面", 1), ("侧面", 1), ("正面", 1)]

    # 播歌全员同步摇摆：相同时间戳返回完全一致的姿态
    assert eval_music_sway(12.34, 1.0) == eval_music_sway(12.34, 1.0)


def test_proc_action_lifecycle_and_ambient_trigger():
    from petcore.pet_interactions import PetInteractionMixin

    class _DummyPet(PetInteractionMixin):
        def __init__(self, oid="adult_maid"):
            self._oid = oid
            self._proc_action = None
            self._proc_elapsed = 0.0
            self._proc_dur = 0.0
            self._proc_ambient_cd = 0.05
            self.dragging = False
            self._idle_stage = "normal"
            self.body = type("B", (), {"asleep": True})()
            self.app = type("A", (), {"cfg": {}})()
            self.emitted = []
            self.updated = 0

        def current_outfit_id(self): return self._oid
        def emit_emotion_particles(self, kind, count=1): self.emitted.append((kind, count))
        def update(self): self.updated += 1

    p = _DummyPet("adult_gemini")
    assert p.play_proc_action("spin_360", duration=1.0) is True
    assert p._proc_action == "spin_360" and p.emitted
    p._step_proc_action(0.5)
    assert p._current_proc_pose()[5] == ("背面", 1)
    p._step_proc_action(0.6)
    assert p._proc_action is None

    # 非默认套装空闲倒计时归零后自动轻播一个通用程序化动作
    p._proc_ambient_cd = 0.05
    p._step_proc_action(0.1)
    assert p._proc_action is not None
