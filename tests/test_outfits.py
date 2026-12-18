# -*- coding: utf-8 -*-
"""整套服装衣橱（petcore/outfits.py）单元测试。"""
import json


def test_outfits_list_resolve_and_guard(tmp_path):
    """验证默认套装、新服装目录发现、视角路径回退与防穿帮动作隔离。"""
    from petcore.pet import outfits as OF

    sp = tmp_path / "sprites"
    sp.mkdir()
    (sp / "正面.png").write_bytes(b"\x89PNG\r\n\x1a\n")
    (sp / "侧面.png").write_bytes(b"\x89PNG\r\n\x1a\n")

    # 1) 仅默认套装
    items = OF.list_outfits(str(sp))
    assert len(items) == 1 and items[0]["id"] == OF.DEFAULT_OUTFIT_ID

    # 2) 新增一套只有正面图的现成衣服
    pajama = sp / "outfits" / "pajama"
    pajama.mkdir(parents=True)
    (pajama / "正面.png").write_bytes(b"\x89PNG\r\n\x1a\n")
    (pajama / OF.OUTFIT_META_FILENAME).write_text(json.dumps({
        "label": "软萌居家睡衣",
        "lines": ["换上睡衣好舒服～"],
    }, ensure_ascii=False), encoding="utf-8")

    items2 = OF.list_outfits(str(sp))
    assert len(items2) == 2
    assert items2[1]["id"] == "pajama"
    assert items2[1]["label"] == "软萌居家睡衣"

    # 缺少侧面图时自动用该套装的正面图兜底，不会闪回默认女仆装
    resolved_side = OF.resolve_sprite_path(str(sp), "pajama", "侧面", 340)
    assert resolved_side.endswith("pajama\\正面.png") or resolved_side.endswith("pajama/正面.png")

    # 非默认套装没有专属帧时返回 False（防穿帮）；默认套装返回 True
    assert OF.outfit_has_action_frames(str(sp), OF.DEFAULT_OUTFIT_ID, "idle_dance") is True
    assert OF.outfit_has_action_frames(str(sp), "pajama", "idle_dance") is False


def test_outfits_webp_priority_and_png_compat(tmp_path):
    """验证 .webp 服装发现、同视角优先 .webp 以及老 .png 兼容。"""
    from petcore.pet import outfits as OF

    sp = tmp_path / "sprites"
    sp.mkdir()
    (sp / "正面.png").write_bytes(b"\x89PNG\r\n\x1a\n")

    wdir = sp / "outfits" / "adult_webp"
    wdir.mkdir(parents=True)
    (wdir / "正面.webp").write_bytes(b"RIFF\x00\x00\x00\x00WEBP")
    (wdir / "侧面.png").write_bytes(b"\x89PNG\r\n\x1a\n")

    items = OF.list_outfits(str(sp))
    ids = [it["id"] for it in items]
    assert "adult_webp" in ids
    front = OF.resolve_sprite_path(str(sp), "adult_webp", "正面", 340)
    side = OF.resolve_sprite_path(str(sp), "adult_webp", "侧面", 340)
    back = OF.resolve_sprite_path(str(sp), "adult_webp", "背面", 340)
    assert front.endswith("正面.webp")
    assert side.endswith("侧面.png")
    assert back.endswith("正面.webp")
