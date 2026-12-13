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
