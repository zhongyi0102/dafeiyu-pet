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
    from petcore.outfit_importer import import_turnaround_sheet
    from petcore.outfits import FORM_ADULT, FORM_CHIBI, list_outfits, outfit_height_for, pick_toggle_form_outfit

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
            p = os.path.join(res["dir"], f"{view}.png")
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


def test_pet_config_preserves_per_pet_outfit():
    from petcore.config_validate import migrate_and_validate

    cfg, _changed, issues = migrate_and_validate({
        "pets": [
            {"id": "main", "name": "主宠物", "size": 0.7, "mode": "wander", "display": True, "outfit": "adult_maid"},
            {"id": "pet2", "name": "小鱼 2", "size": 0.7, "mode": "still", "display": True, "outfit": "default"},
        ],
    })
    assert not any("outfit" in x for x in issues)
    assert cfg["pets"][0]["outfit"] == "adult_maid"
    assert cfg["pets"][1]["outfit"] == "default"
