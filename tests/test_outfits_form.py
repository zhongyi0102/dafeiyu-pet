# -*- coding: utf-8 -*-
"""换装衣橱、双形态切换（Q 版 ↔ 成人版）与三视图自动切图导入器单元测试。"""
import os
import tempfile

from PIL import Image, ImageDraw


def _make_synthetic_turnaround(path: str):
    """构造一张带顶部标题、底部标签、人物内部白围裙的合成白底三视图。"""
    img = Image.new("RGB", (900, 500), (255, 255, 255))
    dr = ImageDraw.Draw(img)
    # 顶部标题条（与主人物之间留空白，应被自动剔除）
    dr.rectangle((320, 12, 580, 26), fill=(90, 90, 90))
    # 左/中/右三个角色（外深蓝轮廓 + 内部纯白围裙，验证白围裙不被抠穿）
    for cx in (150, 450, 750):
        dr.rectangle((cx - 55, 70, cx + 55, 410), fill=(40, 60, 140), outline=(25, 35, 90), width=4)
        dr.rectangle((cx - 25, 200, cx + 25, 310), fill=(255, 255, 255))
    # 底部 FRONT / SIDE / BACK 文字条（应被自动剔除）
    for cx in (150, 450, 750):
        dr.rectangle((cx - 35, 455, cx + 35, 472), fill=(80, 80, 80))
    img.save(path, "PNG")


def test_turnaround_importer_preserves_inner_white_and_strips_labels():
    from petcore.pet.outfit_importer import import_turnaround_sheet
    from petcore.pet.outfits import FORM_ADULT, FORM_CHIBI, list_outfits, outfit_height_for, pick_toggle_form_outfit

    with tempfile.TemporaryDirectory(prefix="dfy-outfit-") as tmp:
        sprite_dir = os.path.join(tmp, "sprites")
        os.makedirs(sprite_dir, exist_ok=True)
        # 放一张默认 Q 版正面图
        Image.new("RGBA", (120, 180), (40, 80, 180, 255)).save(os.path.join(sprite_dir, "正面.png"))
        sheet = os.path.join(tmp, "sheet.png")
        _make_synthetic_turnaround(sheet)

        res = import_turnaround_sheet(
            sprite_dir, sheet, "adult_demo", "成人版 · 测试蓝女仆", form=FORM_ADULT,
        )
        assert res["id"] == "adult_demo"
        for view in ("正面", "侧面", "背面"):
            p = os.path.join(res["dir"], f"{view}.webp")
            assert os.path.isfile(p)
            with Image.open(p) as im:
                assert im.mode == "RGBA"
                # 四个角必须是透明背景
                assert im.getpixel((0, 0))[3] == 0
                # 人物中心白围裙必须保持不透明白色，不能被误抠
                cx, cy = im.width // 2, int(im.height * 0.52)
                r, g, b, a = im.getpixel((cx, cy))
                assert a == 255 and r > 240 and g > 240 and b > 240
                # 顶底标题/文字已被裁掉，高度应接近主人物高度（340 + pad*2 = 352），而非整张 500
                assert 320 <= im.height <= 375

        all_items = list_outfits(sprite_dir)
        assert len(all_items) == 2
        assert len(list_outfits(sprite_dir, form=FORM_CHIBI)) == 1
        assert len(list_outfits(sprite_dir, form=FORM_ADULT)) == 1

        # 成人版高度按 scale_hint 放大
        h_chibi = outfit_height_for(sprite_dir, "default", 0.7)
        h_adult = outfit_height_for(sprite_dir, "adult_demo", 0.7)
        assert h_adult > h_chibi

        # Q 版 <-> 成人版一键切换
        nxt = pick_toggle_form_outfit(sprite_dir, "default")
        assert nxt is not None and nxt["id"] == "adult_demo"
        back = pick_toggle_form_outfit(sprite_dir, "adult_demo")
        assert back is not None and back["id"] == "default"

        # 重命名与删除自定义套装，同时保护 default 不可删/不可改
        from petcore.pet.outfits import delete_outfit, find_outfit, rename_outfit
        assert rename_outfit(sprite_dir, "default", "非法") is False
        assert delete_outfit(sprite_dir, "default") is False
        assert rename_outfit(sprite_dir, "adult_demo", "星海蓝女仆") is True
        assert find_outfit(sprite_dir, "adult_demo")["label"] == "星海蓝女仆"
        assert delete_outfit(sprite_dir, "adult_demo") is True
        assert len(list_outfits(sprite_dir)) == 1


def test_pet_config_preserves_per_pet_outfit():
    from petcore.config.validate import migrate_and_validate

    cfg, _changed, issues = migrate_and_validate({
        "pets": [
            {"id": "main", "name": "主宠物", "size": 0.7, "mode": "wander", "display": True, "outfit": "adult_maid"},
            {"id": "pet2", "name": "小鱼 2", "size": 0.7, "mode": "still", "display": True, "outfit": "default"},
        ],
    })
    assert not any("outfit" in x for x in issues)
    assert cfg["pets"][0]["outfit"] == "adult_maid"
    assert cfg["pets"][1]["outfit"] == "default"


def test_wardrobe_section_filter_and_click():
    """验证设置页 WardrobeSection：缩略图加载、按形态筛选、单击换装与一键变身按钮联动。"""
    from PySide6.QtWidgets import QApplication
    from petcore.settings_wardrobe import WardrobeSection

    app = QApplication.instance() or QApplication([])
    assert app is not None

    class _DummyPet:
        def __init__(self):
            self.oid = "default"
            self.toggled = 0
        def current_outfit_id(self): return self.oid
        def current_form(self): return "adult" if self.oid.startswith("adult") else "chibi"
        def set_outfit(self, oid):
            self.oid = oid
            return True
        def toggle_form(self):
            self.toggled += 1
            self.oid = "adult_maid" if self.current_form() == "chibi" else "default"
            return True

    sec = WardrobeSection(None)
    pet = _DummyPet()
    sec.sync_pet(pet)
    # 至少包含默认 Q 版与内置成人版
    assert sec.grid.count() >= 2
    assert sec.toggle_form_btn.text() == "切换成人形态"

    # 切到「仅看成人版」筛选
    sec.filter_box.setCurrentIndex(2)
    assert sec.grid.count() >= 1
    first_item = sec.grid.item(0)
    sec._on_item_clicked(first_item)
    assert pet.oid.startswith("adult")
    assert sec.toggle_form_btn.text() == "切换回 Q 版"

    # 点「切换回 Q 版」
    sec._on_toggle_form()
    assert pet.toggled == 1 and pet.oid == "default"
    sec.close()


def test_short_outfit_label_and_multi_pet_perch_no_overlap():
    """验证衣橱短名去冗余不截断，以及多只宠物同时趴窗时自动错开不叠罗汉。"""
    from petcore.settings_wardrobe import short_outfit_label
    from petcore.pet.interactions import PetInteractionMixin

    assert short_outfit_label("经典女仆装（默认）") == "经典女仆装"
    assert short_outfit_label("成人版 · 黑色晚礼服") == "黑色晚礼服"
    assert short_outfit_label("Gemini 娘（成人版）") == "Gemini 娘"

    class _Geo:
        def left(self): return 0
        def top(self): return 0
        def right(self): return 1920
        def bottom(self): return 1040

    class _Scr:
        def availableGeometry(self): return _Geo()

    class _Pet(PetInteractionMixin):
        def __init__(self, app):
            self.app = app
            self._perch_active = False
            self._perch_manual_hold_rect = None
            self._perch_target = None
            self._perch_side = None
            self._perch_fx = None
            self._perch_fy = None
            self.dragging = False
            self._x, self._y = 100, 100
        def isVisible(self): return True
        def _foreground_win_rect(self): return (0, 0, 1920, 1040)
        def screen(self): return _Scr()
        def width(self): return 200
        def height(self): return 320
        def _bubble_area_h(self): return 100
        def x(self): return self._x
        def y(self): return self._y
        def move(self, x, y): self._x, self._y = x, y
        def _body_state(self): pass
        def _frame_list(self, _a): return []

    app = type("A", (), {"cfg": {"pet_perch_enabled": True, "pet_perch_ratio": 0.85}, "pets": []})()
    p1, p2 = _Pet(app), _Pet(app)
    app.pets = [p1, p2]
    p1._tick_perch()
    p2._tick_perch()
    assert p1._perch_target is not None and p2._perch_target is not None
    assert abs(p1._perch_target[0] - p2._perch_target[0]) >= 200, (
        f"两只宠物全屏趴窗不应重叠：{p1._perch_target} vs {p2._perch_target}"
    )

    # 普通窗 + 两只都为 auto 时自动环绕分布到不同边（不再全挤在同一侧）
    p1._foreground_win_rect = lambda: (350, 260, 1350, 740)
    p2._foreground_win_rect = lambda: (350, 260, 1350, 740)
    p1.pet = {"id": "main", "perch_enabled": True, "perch_side": "auto", "perch_ratio": -1.0}
    p2.pet = {"id": "pet2", "perch_enabled": True, "perch_side": "auto", "perch_ratio": -1.0}
    p1.pet_id, p2.pet_id = "main", "pet2"
    p1._tick_perch()
    p2._tick_perch()
    assert p1._perch_side != p2._perch_side, (
        f"四边均有空间时两只宠物应自动环绕到不同边：{p1._perch_side} vs {p2._perch_side}"
    )

    # 两只宠物都被强制指定到同一条 right 边时，必须沿 Y 轴严格错开不重叠
    p1.pet["perch_side"] = "right"
    p2.pet["perch_side"] = "right"
    p1._tick_perch()
    p2._tick_perch()
    assert abs(p1._perch_target[1] - p2._perch_target[1]) >= 220, (
        f"同在右侧趴窗的两只宠物不应重叠：{p1._perch_target} vs {p2._perch_target}"
    )

    # 单宠独立趴窗开关：只关掉 pet2 的趴窗，main 仍保持趴窗
    p2.pet["perch_enabled"] = False
    assert p1.perch_enabled() is True and p2.perch_enabled() is False

    # 同角色双形态切换：Claude Q版 -> Claude 成人版，大肥鱼 Q版 -> adult_maid
    from petcore import consts as _C
    from petcore.pet import outfits as _OF
    assert _OF.pick_toggle_form_outfit(_C.SPRITE_DIR, "chibi_claude")["id"] == "adult_claude"
    assert _OF.pick_toggle_form_outfit(_C.SPRITE_DIR, "chibi_gemini")["id"] == "adult_gemini"
    assert _OF.pick_toggle_form_outfit(_C.SPRITE_DIR, "chibi_gpt")["id"] == "adult_gpt"
    assert _OF.pick_toggle_form_outfit(_C.SPRITE_DIR, "default")["id"] == "adult_maid"
