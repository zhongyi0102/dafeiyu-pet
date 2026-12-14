# -*- coding: utf-8 -*-
"""本地毫秒级「看屏找空位」防遮挡引擎单元测试。"""
from PIL import Image, ImageDraw


def _make_busy_left_blank_right_screen():
    """构造一张左半屏密布模拟文字线条、右半屏纯白留白的测试屏幕图。"""
    img = Image.new("RGB", (1200, 720), (255, 255, 255))
    dr = ImageDraw.Draw(img)
    # 模拟顶部标题栏
    dr.rectangle((0, 0, 1200, 36), fill=(220, 225, 235))
    # 左半屏密布模拟文字行
    for y in range(60, 680, 18):
        for x in range(30, 620, 28):
            dr.rectangle((x, y, x + 18, y + 8), fill=(35, 40, 50))
    return img


def test_find_empty_spots_moves_pets_out_of_text_and_no_overlap():
    from petcore.screen_avoid import find_empty_spots

    img = _make_busy_left_blank_right_screen()
    pets = [
        {"id": "main", "w": 180, "h": 240, "bubble_h": 60, "x": 120, "y": 140},
        {"id": "pet2", "w": 180, "h": 240, "bubble_h": 60, "x": 200, "y": 260},
    ]
    spots = find_empty_spots(img, (0, 0, 1200, 720), pets, force_move=True)
    x1, y1 = spots["main"]
    x2, y2 = spots["pet2"]
    # 两只宠物都应自动避开左半屏密集文字区，挪到右侧空白区（x >= 600）且整队中心线对齐
    assert x1 >= 600 and x2 >= 600, f"应避开左侧文字区，实际 spots={spots}"
    assert abs(x1 - x2) <= 2, f"右侧空白带应整队垂直对齐，实际 x1={x1}, x2={x2}"
    # 两只宠物之间必须互不重叠
    overlap = (x1 < x2 + 180 and x1 + 180 > x2 and y1 < y2 + 180 and y1 + 180 > y2)
    assert not overlap, f"多只宠物找空位后不应重叠：{spots}"


def test_find_empty_spots_stays_put_when_already_in_blank_area():
    from petcore.screen_avoid import find_empty_spots

    img = _make_busy_left_blank_right_screen()
    pets = [{"id": "main", "w": 180, "h": 240, "bubble_h": 60, "x": 920, "y": 260}]
    spots = find_empty_spots(img, (0, 0, 1200, 720), pets, force_move=False)
    # 已经在干净空白区时保持原地不动，避免无故乱跑
    assert spots["main"] == (920, 260)


def test_pet_screen_avoid_config_migration():
    from petcore.config_validate import migrate_and_validate

    cfg, _c, issues = migrate_and_validate({"pet_screen_avoid": True})
    assert cfg["pet_screen_avoid"] is True and "pet_screen_avoid" not in issues


def test_mask_self_prevents_dodging_own_sprite_and_dark_theme_works():
    from petcore.screen_avoid import find_empty_spots

    # 1) 纯白屏中只在宠物自己当前占位内画密集纹样（模拟未开 capture_hide 拍到自己）：
    # mask_self=True 应抹平自身并保持原地不动，绝不「自己躲自己」
    img = Image.new("RGB", (1200, 720), (255, 255, 255))
    dr = ImageDraw.Draw(img)
    for y in range(280, 455, 10):
        dr.line((885, y, 1035, y), fill=(20, 40, 120), width=3)
    pets = [{"id": "main", "w": 180, "h": 240, "bubble_h": 40, "x": 870, "y": 230}]
    spots = find_empty_spots(img, (0, 0, 1200, 720), pets, force_move=False, mask_self=True)
    assert spots["main"] == (870, 230), f"开启 mask_self 后不应自己躲自己：{spots}"

    # 2) 深色主题（黑灰底 + 左侧浅灰文字）：同样应自动挪到右侧纯黑空白区
    dark = Image.new("RGB", (1200, 720), (24, 26, 32))
    ddr = ImageDraw.Draw(dark)
    for y in range(60, 680, 18):
        for x in range(30, 600, 28):
            ddr.rectangle((x, y, x + 18, y + 8), fill=(195, 200, 210))
    dspots = find_empty_spots(
        dark, (0, 0, 1200, 720),
        [{"id": "main", "w": 180, "h": 240, "bubble_h": 60, "x": 120, "y": 140}],
        force_move=True, mask_self=False,
    )
    assert dspots["main"][0] >= 580, f"深色主题下也应避开左侧文字区：{dspots}"


def test_fixed_rects_and_pos_locked_grace_period():
    from petcore.screen_avoid import find_empty_spots
    from petcore.pet_interactions import PetInteractionMixin
    from petcore.config_validate import migrate_and_validate

    # 1) fixed_rects（鼠标禁区或锁定宠物）必须被严格绕开
    blank = Image.new("RGB", (1200, 720), (255, 255, 255))
    fixed = [(900, 260, 200, 220)]
    spots = find_empty_spots(
        blank, (0, 0, 1200, 720),
        [{"id": "main", "w": 180, "h": 240, "bubble_h": 60, "x": 910, "y": 240}],
        force_move=True, mask_self=False, fixed_rects=fixed,
    )
    tx, ty = spots["main"]
    assert not (tx < 1100 and tx + 180 > 900 and ty + 60 < 480 and ty + 240 > 260)

    # 2) 手动摆放 20s 保护期与位置锁定均阻止自动避让
    class _P(PetInteractionMixin):
        def __init__(self):
            self.dragging = False
            self.pet = {"id": "main", "pos_locked": False}
            self._manual_place_until = 0.0

    p = _P()
    assert p.can_auto_avoid(now=100.0) is True
    p.mark_manual_placed(20.0)
    assert p.can_auto_avoid() is False
    p._manual_place_until = 0.0
    p.pet["pos_locked"] = True
    assert p.can_auto_avoid(now=100.0) is False

    # 3) 配置迁移保留 pets[i].pos_locked
    cfg, _c, issues = migrate_and_validate({
        "pets": [{"id": "main", "name": "主宠物", "size": 0.7, "mode": "wander", "display": True, "pos_locked": True}],
    })
    assert cfg["pets"][0]["pos_locked"] is True and not any("pos_locked" in x for x in issues)


def test_modern_three_pane_layout_nearest_blank_corridor_no_cross_screen():
    """模拟三栏软件（左浅灰侧栏 + 左2纯白走廊 + 中间正文 + 右上概览卡 + 右下纯白区）：
    左宠应就近退入左2纯白走廊（不压侧栏、不横穿正文），右上宠应就近退入右下纯白区。
    """
    from petcore.screen_avoid import find_empty_spots

    img = Image.new("RGB", (1200, 720), (255, 255, 255))
    dr = ImageDraw.Draw(img)
    # 左侧浅灰目录侧栏 (0..160)
    dr.rectangle((0, 0, 160, 720), fill=(244, 246, 250))
    for y in range(40, 680, 28):
        dr.rectangle((16, y, 130, y + 10), fill=(120, 126, 138))
    # 左 2 纯白空白走廊 (161..340) 保持纯白 #FFFFFF
    # 中间正文区 (350..920)
    for y in range(60, 680, 22):
        dr.rectangle((360, y, 900, y + 10), fill=(50, 55, 65))
    # 右上概览卡片 (960..1185, 40..300)
    dr.rectangle((960, 40, 1185, 300), fill=(246, 247, 251), outline=(220, 224, 232))
    for y in range(65, 275, 26):
        dr.rectangle((980, y, 1150, y + 10), fill=(110, 115, 125))
    # 右下纯白空白区 (960..1190, 320..700) 保持纯白 #FFFFFF

    pets = [
        {"id": "left_pet", "w": 130, "h": 190, "bubble_h": 40, "x": 16, "y": 140},
        {"id": "right_pet", "w": 130, "h": 190, "bubble_h": 40, "x": 990, "y": 70},
    ]
    spots = find_empty_spots(img, (0, 0, 1200, 720), pets, force_move=False, mask_self=True)
    lx, _ly = spots["left_pet"]
    rx, ry = spots["right_pet"]
    assert 162 <= lx <= 230, f"左宠应就近退入左2纯白走廊且不横穿屏幕，实际={spots}"
    assert rx >= 940 and ry + 40 >= 305, f"右上宠应就近下退入右下纯白区，实际={spots}"


def test_universal_topology_avoids_chart_and_chat_sandwich_and_supports_center_split():
    """零硬编码布局测试：
    1) 四面包围带 1px 浅灰网格线的图表框、以及上下夹心的聊天列均应被自动避开；
    2) 左右分屏、中间留空桌面时，宠物应能正常停入正中间开放空白走廊（证明无写死中央禁区）。
    """
    from petcore.screen_avoid import plan_screen_avoid

    # 场景 A：左空白边栏 (0..220) + 右侧被卡片/输入框上下包围的夹心区与 1px 浅灰网格图表 (260..1180)
    img = Image.new("RGB", (1200, 720), (255, 255, 255))
    dr = ImageDraw.Draw(img)
    for x in range(260, 1160, 32):
        dr.rectangle((x, 60, x + 20, 150), fill=(50, 55, 65))
        dr.rectangle((x, 600, x + 20, 680), fill=(50, 55, 65))
    # 中间白色图表内部画 1px 极浅灰网格线 (#EAECEF)
    for y in range(210, 560, 45):
        dr.line((280, y, 1140, y), fill=(234, 236, 239), width=1)
    plan_a = plan_screen_avoid(
        img, (0, 0, 1200, 720),
        [{"id": "p1", "w": 130, "h": 190, "bubble_h": 40, "x": 580, "y": 260}],
        force_move=False, mask_self=False,
    )
    assert plan_a["p1"]["xy"][0] + 130 <= 260 and plan_a["p1"]["dense"] is False

    # 场景 B：左右两个分屏窗口 (0..380 与 820..1200)，正中间 (400..800) 为开放空白区
    split = Image.new("RGB", (1200, 720), (255, 255, 255))
    sdr = ImageDraw.Draw(split)
    for y in range(45, 685, 20):
        sdr.rectangle((20, y, 365, y + 10), fill=(40, 45, 55))
        sdr.rectangle((835, y, 1180, y + 10), fill=(40, 45, 55))
    plan_b = plan_screen_avoid(
        split, (0, 0, 1200, 720),
        [{"id": "p1", "w": 130, "h": 190, "bubble_h": 40, "x": 90, "y": 180}],
        force_move=False, mask_self=False,
    )
    assert 366 <= plan_b["p1"]["xy"][0] <= 700, f"左右分屏中间留空时应停入中间空白走廊：{plan_b}"


def test_incremental_monitor_keeps_healthy_pet_still_and_masks_own_animation():
    """实时增量监控：
    1) 宠物自身窗口内动画/气泡变化时，64x36 掩膜指纹差分为 0，不触发伪刷新；
    2) 新文字仅滚到 pet_b 身后时，pet_a 必须 0px 保持现状 (moved=False)，仅 pet_b 挪开；
    3) 浮动小窗口 fg_rect 激活时，压在小窗上的宠物自动退到窗口外侧桌面；
    4) 满屏密集界面标记 dense=True，且连续巡检 moved=False 绝不反复横跳。
    """
    from petcore.screen_avoid import fingerprint_diff, plan_screen_avoid, screen_fingerprint

    srect = (0, 0, 1200, 720)
    f1 = Image.new("RGB", (1200, 720), (255, 255, 255))
    f2 = f1.copy()
    # 仅在宠物窗口 (100, 200, 140, 200) 内部画剧烈颜色变化（模拟宠物自身播动作/冒气泡）
    ImageDraw.Draw(f2).rectangle((120, 220, 210, 370), fill=(30, 80, 220))
    fp1 = screen_fingerprint(f1, srect, [(100, 200, 140, 200)])
    fp2 = screen_fingerprint(f2, srect, [(100, 200, 140, 200)])
    assert fingerprint_diff(fp1, fp2) == 0.0

    # 外部滚动出大块新内容时指纹立刻检出变化
    f3 = f1.copy()
    ImageDraw.Draw(f3).rectangle((500, 200, 950, 520), fill=(40, 45, 55))
    fp3 = screen_fingerprint(f3, srect, [(100, 200, 140, 200)])
    assert fingerprint_diff(fp1, fp3) > 1.0

    # pet_a 在左侧干净空白区，pet_b 所在右侧刚滚出新文字 -> pet_a 保持原位不动，仅 pet_b 避让
    pets = [
        {"id": "pet_a", "w": 130, "h": 190, "bubble_h": 40, "x": 60, "y": 180},
        {"id": "pet_b", "w": 130, "h": 190, "bubble_h": 40, "x": 620, "y": 240},
    ]
    inc = plan_screen_avoid(f3, srect, pets, force_move=False, mask_self=False)
    assert inc["pet_a"]["xy"] == (60, 180) and inc["pet_a"]["moved"] is False
    assert inc["pet_b"]["moved"] is True and not (500 <= inc["pet_b"]["xy"][0] <= 950)

    # 浮动非最大化窗口 fg_rect=(500, 100, 1100, 620)：纯白屏上也应主动退到活动小窗外侧
    fg_plan = plan_screen_avoid(
        f1, srect,
        [{"id": "p_fg", "w": 130, "h": 190, "bubble_h": 40, "x": 680, "y": 220}],
        force_move=False, mask_self=False, fg_rect=(500, 100, 1100, 620),
    )
    assert fg_plan["p_fg"]["xy"][0] + 130 <= 500 or fg_plan["p_fg"]["xy"][0] >= 1100

    # 满屏密集界面：第一轮标记 dense=True，第二轮巡检保持现状 moved=False 不横跳
    dense_img = Image.new("RGB", (1200, 720), (255, 255, 255))
    ddr = ImageDraw.Draw(dense_img)
    for y in range(20, 700, 22):
        for x in range(16, 1180, 32):
            ddr.rectangle((x, y, x + 18, y + 9), fill=(55, 60, 70))
    r1 = plan_screen_avoid(
        dense_img, srect,
        [{"id": "pd", "w": 130, "h": 190, "bubble_h": 40, "x": 540, "y": 280}],
        force_move=False, mask_self=False,
    )
    assert r1["pd"]["dense"] is True
    r2 = plan_screen_avoid(
        dense_img, srect,
        [{"id": "pd", "w": 130, "h": 190, "bubble_h": 40, "x": r1["pd"]["xy"][0], "y": r1["pd"]["xy"][1]}],
        force_move=False, mask_self=False,
    )
    assert r2["pd"]["moved"] is False and r2["pd"]["dense"] is True


def test_local_roi_and_settle_cooldown_semi_transparent_transition():
    """方案 A 防乱动验证：
    1) 屏幕别处大幅变动 / 宠物自身动画均不触发局部 ROI 刷新，仅宠物外围 24px 出现新内容才触发；
    2) 刚挪完 7s 镇定期内再被精准盖住：先原地 0.38 半透明过渡 (deferred=True)，等镇定期满再补挪；
    3) 25s 内同窗连挪 2 次后进入 18s 静默半透明保护，切换外部软件则立刻解除冷却。
    """
    from petcore.screen_avoid import (
        decide_pet_avoid_action,
        pet_roi_fingerprints,
        roi_fingerprints_changed,
    )

    srect = (0, 0, 1200, 720)
    specs = [{"id": "p1", "w": 130, "h": 190, "bubble_h": 40, "x": 60, "y": 180}]
    base = Image.new("RGB", (1200, 720), (255, 255, 255))
    fp0 = pet_roi_fingerprints(base, srect, specs)

    # 1a) 屏幕别处剧烈变化（远离宠物）+ 宠物自身身体内部动画：均不应触发局部 ROI 刷新
    far_and_self = base.copy()
    dr = ImageDraw.Draw(far_and_self)
    dr.rectangle((500, 100, 1100, 620), fill=(30, 35, 45))
    dr.rectangle((80, 240, 170, 350), fill=(20, 120, 240))
    fp_far = pet_roi_fingerprints(far_and_self, srect, specs)
    assert roi_fingerprints_changed(fp0, fp_far) is False

    # 1b) 宠物外围 24px 环带出现新文字/弹窗：立刻检出
    near = base.copy()
    ImageDraw.Draw(near).rectangle((192, 240, 212, 340), fill=(35, 40, 50))
    fp_near = pet_roi_fingerprints(near, srect, specs)
    assert roi_fingerprints_changed(fp0, fp_near) is True

    # 2) 镇定状态机：挪一次 -> 3s 后再被精准盖住先原地半透明过渡 -> 镇定期满再挪
    st: dict = {}
    hit_info = {"moved": True, "dense": False, "cur_dirty": True}
    a1, op1, def1 = decide_pet_avoid_action(hit_info, st, now=100.0)
    assert (a1, op1, def1) == ("move", 1.0, False)

    # 刚挪完 2.5s 内再次被新内容精准盖住 -> 先原地 0.38 半透明过渡并标记 deferred=True
    a2, op2, def2 = decide_pet_avoid_action(hit_info, st, now=102.5)
    assert (a2, op2, def2) == ("stay", 0.38, True)

    # 镇定期满 (107.5s) 后依然被盖住 -> 干净利落补挪一次
    a3, op3, def3 = decide_pet_avoid_action(hit_info, st, now=107.5)
    assert (a3, op3, def3) == ("move", 1.0, False)

    # 3) 25s 内已连挪 2 次，镇定期满 (115.0s) 第 3 次又被挡 -> 转原地 0.38 半透明不再满屏乱跑
    a4, op4, def4 = decide_pet_avoid_action(hit_info, st, now=115.0)
    assert (a4, op4, def4) == ("stay", 0.38, True)

    # 切换外部软件 -> 立刻清空同窗镇定限制，允许第一时间让位
    a5, op5, def5 = decide_pet_avoid_action(hit_info, st, now=116.0, window_switch=True)
    assert (a5, op5, def5) == ("move", 1.0, False)
