# -*- coding: utf-8 -*-
"""全皮肤通用程序化动作引擎单元测试。"""


def test_proc_actions_all_five_and_spin_views():
    from petcore.proc_actions import PROC_ACTIONS, eval_music_sway, eval_proc_action

    # 10 种动作在起/中/末进度均返回 6 元组且数值合法
    assert len(PROC_ACTIONS) >= 10
    for name in PROC_ACTIONS:
        for p in (0.0, 0.25, 0.5, 0.75, 1.0):
            rot, sx, sy, dx, dy, view = eval_proc_action(name, p, strength=1.0)
            assert all(isinstance(v, float) for v in (rot, sx, sy, dx, dy))
            assert view is None or (isinstance(view, tuple) and len(view) == 2)

    # somersault 应产生大角度旋转与起跳；hug_lean 应响应 dir_sign 方向符号
    s_rot, _, _, _, s_dy, _ = eval_proc_action("somersault", 0.42)
    assert abs(s_rot) > 120.0 and s_dy < -20.0
    h_r = eval_proc_action("hug_lean", 0.5, dir_sign=1)
    h_l = eval_proc_action("hug_lean", 0.5, dir_sign=-1)
    assert h_r[0] > 0 and h_l[0] < 0 and h_r[3] > 0 and h_l[3] < 0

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


def test_pet_social_dialogues_and_cooldown():
    from petcore.pet_social import SocialCooldown, pick_feed_envy_line, pick_pair_dialogue
    from petcore.proc_actions import PROC_ACTIONS

    # 角色专属双人对话（正反顺序都应命中专属台词且返回合法程序化动作）
    la, lb, aa, ab, pt = pick_pair_dialogue("dafeiyu", "claude", "大肥鱼", "Claude 娘")
    assert la and lb and aa in PROC_ACTIONS and ab in PROC_ACTIONS and pt in ("heart", "star", "note")
    la2, lb2, aa2, ab2, _ = pick_pair_dialogue("claude", "dafeiyu", "Claude 娘", "大肥鱼")
    assert la2 and lb2 and aa2 in PROC_ACTIONS and ab2 in PROC_ACTIONS

    # 喂食围观台词包含食物名称（确定性 rng 选第一句）
    first_rng = type("R", (), {"choice": staticmethod(lambda seq: seq[0])})()
    envy = pick_feed_envy_line("gemini", "珍珠奶茶", rng=first_rng)
    assert "珍珠奶茶" in envy

    # 冷却防刷屏：全局/成对/手动/喂食
    cd = SocialCooldown(global_gap=45.0, pair_gap=90.0, manual_gap=8.0, feed_gap=25.0)
    assert cd.can_interact("main", "pet2", 100.0) is True
    cd.mark_interacted("main", "pet2", 100.0)
    assert cd.can_interact("main", "pet2", 120.0) is False
    assert cd.can_interact("main", "pet2", 110.0, manual=True) is True
    assert cd.can_interact("main", "pet2", 105.0, manual=True) is False
    assert cd.can_interact("main", "pet2", 200.0) is True

    assert cd.can_feed_envy(100.0) is True
    cd.mark_feed_envy(100.0)
    assert cd.can_feed_envy(110.0) is False
    assert cd.can_feed_envy(130.0) is True

    # 角色专属单击/摸头/戳脸台词：Gemini/Claude/GPT 有专属池，大肥鱼返回 None 走原池
    from petcore.pet_social import pick_role_touch_line
    for role in ("gemini", "claude", "gpt"):
        for kind in ("head_pat", "poke", "click"):
            assert pick_role_touch_line(role, kind)
    assert pick_role_touch_line("dafeiyu", "head_pat") is None

    # 配置迁移保留 pet_auto_social
    from petcore.config_validate import migrate_and_validate
    cfg, _c, issues = migrate_and_validate({"pet_auto_social": False})
    assert cfg["pet_auto_social"] is False and "pet_auto_social" not in issues

    # 吃醋争宠跟踪器、互撞斗嘴与串门冷却
    from petcore.pet_social import JealousyTracker, pick_bump_banter, pick_jealous_line
    jt = JealousyTracker(window_sec=20.0, cooldown_sec=40.0, threshold=2)
    assert jt.record_and_check("main", 100.0) is False
    assert jt.record_and_check("main", 105.0) is True
    assert jt.record_and_check("main", 110.0) is False  # 冷却期内不连发
    assert "大肥鱼" in pick_jealous_line("gemini", "大肥鱼", rng=first_rng) or pick_jealous_line("gemini", "大肥鱼")
    ba, bb = pick_bump_banter()
    assert ba and bb
    assert cd.can_visit(100.0) is True
    cd.mark_visit(100.0)
    assert cd.can_visit(150.0) is False
    assert cd.can_visit(230.0) is True
    assert cd.can_bump(100.0) is True
    cd.mark_bump(100.0)
    assert cd.can_bump(105.0) is False
    assert cd.can_bump(115.0) is True


def test_island_companion_reactions_zero_token():
    """方案 A 灵动岛 × 多宠协同（0 token）：待办庆祝、音乐切歌、雨雪/极端天气、深夜护眼。"""
    from petcore.pet_social import (
        pick_celebrate_line,
        pick_late_night_line,
        pick_music_react_line,
        pick_weather_care_line,
    )
    from petcore.proc_actions import PROC_ACTIONS

    for role in ("dafeiyu", "gemini", "claude", "gpt"):
        assert pick_celebrate_line(role)
        assert pick_music_react_line(role, "青花瓷")
        act_r, line_r = pick_weather_care_line(role, "中雨", 18.0)
        assert act_r in PROC_ACTIONS and line_r
        act_s, line_s = pick_weather_care_line(role, "小雪", -2.0)
        assert act_s in PROC_ACTIONS and line_s
        act_h, line_h = pick_weather_care_line(role, "晴", 36.0)
        assert act_h in PROC_ACTIONS and line_h
        assert pick_weather_care_line(role, "多云", 22.0) is None
        act_n, line_n = pick_late_night_line(role, 23)
        assert act_n == "nap_sway" and line_n
        assert pick_late_night_line(role, 14) is None
