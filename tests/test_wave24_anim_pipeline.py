# -*- coding: utf-8 -*-
"""Wave 24：驱动视频导出 → 抠底导入套装专属帧 → 运行时加载 全链路闭环回归。"""
from __future__ import annotations

import json
import os
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PIL import Image, ImageDraw  # noqa: E402

from petcore.pet.anim_importer import (  # noqa: E402
    export_driving_video,
    import_outfit_anim_video,
    list_available_driving_actions,
)
from petcore.pet.outfits import outfit_has_action_frames  # noqa: E402


def _make_ctrl(oid="default", **win_kw):
    """构造最小 PetFrameTurnController（窗口只提供帧动画所需字段）。"""
    win = dict(
        app=SimpleNamespace(cfg={"frame_anim": {"enabled": True}, "anim_rate": 1.0}),
        cur_h=180,
        dir="down",
        mode="wander",
        current_outfit_id=lambda oid=oid: oid,
    )
    win.update(win_kw)
    from petcore.pet.frame_turn import PetFrameTurnController
    return PetFrameTurnController(SimpleNamespace(**win))


def test_non_loop_frame_anim_truncates_chain_dur_at_last_frame(monkeypatch):
    """非循环帧动画播到尾帧后立即截断 chain_dur，不再干等整段动作时长。"""
    frames = ["f1", "f2", "f3"]
    monkeypatch.setattr("petcore.pet.frame_turn.frame_anim_spec",
                        lambda act: {"fps": 16, "loop": False, "hold_last": True})
    monkeypatch.setattr("petcore.pet.frame_turn._FRAME_CACHE.get",
                        lambda key, spec, h: (frames, ""))
    ctrl = _make_ctrl(
        "default",
        _paused_for_hidden=False,
        _turn_frame_action=None,
        _frame_action="happy_jump",
        _frame_index=0,
        _frame_elapsed=0.0,
        _frame_fps=16.0,
        _frame_loop=False,
        _frame_hold=True,
        chain_dur=5.0,
        chain_elapsed=0.4,
    )
    ctrl.step_frame_anim(1.0)
    assert ctrl._w._frame_index == len(frames) - 1
    assert ctrl._w.chain_dur <= ctrl._w.chain_elapsed + 0.3
    assert ctrl._w.chain_dur < 5.0


def _make_source_frames(anim_dir, count=4):
    """合成透明底原皮序列帧：椭圆身体 + 角色中心纯白毛绒围巾（封闭内部白色）。"""
    anim_dir.mkdir(parents=True, exist_ok=True)
    for i in range(count):
        im = Image.new("RGBA", (120, 160), (0, 0, 0, 0))
        draw = ImageDraw.Draw(im)
        dy = i % 2
        draw.ellipse((30, 30 + dy, 90, 130 + dy), fill=(40, 110, 200, 255))
        draw.ellipse((48, 68 + dy, 72, 92 + dy), fill=(255, 255, 255, 255))
        im.save(anim_dir / ("%04d.png" % (i + 1)))


def _make_outfit_front(sprite_dir):
    """创建套装正面图，让 list_outfits/find_outfit 能识别 chibi_winter。"""
    odir = sprite_dir / "outfits" / "chibi_winter"
    odir.mkdir(parents=True, exist_ok=True)
    im = Image.new("RGBA", (60, 90), (0, 0, 0, 0))
    ImageDraw.Draw(im).ellipse((10, 10, 50, 80), fill=(60, 120, 200, 255))
    im.save(odir / "正面.png")


def test_anim_pipeline_export_import_and_outfit_frame_loading(monkeypatch, tmp_path):
    """完整闭环：扫出动作 → 导出绿幕 mp4 → 抠底脚底对齐写入 WebP → 运行时加载专属帧。"""
    sprite_dir = tmp_path / "sprites"
    _make_source_frames(sprite_dir / "anim" / "fx_winter")
    _make_outfit_front(sprite_dir)

    # 1) 扫描动作
    actions = list_available_driving_actions(str(sprite_dir))
    assert "fx_winter" in actions

    # 2) 导出纯绿幕驱动视频
    out_mp4 = tmp_path / "driving" / "fx_winter.mp4"
    exp = export_driving_video(str(sprite_dir), "fx_winter", str(out_mp4), fps=16)
    assert exp["frames"] == 4
    assert exp["bg_rgb"] == [0, 255, 0]
    assert out_mp4.is_file() and out_mp4.stat().st_size > 0

    # 3) 导入：自动抠透明底 + 脚底对齐写入套装专属动画帧
    res = import_outfit_anim_video(
        str(sprite_dir), "chibi_winter", "fx_winter", str(out_mp4),
        mode="auto", target_fps=16, target_h=360,
    )
    assert res["ok"] is True
    assert res["outfit_id"] == "chibi_winter"
    assert res["action"] == "fx_winter"
    assert res["height"] == 360
    assert len(res["paths"]) >= 2
    first = res["paths"][0].replace("\\", "/")
    assert first.endswith("outfits/chibi_winter/anim/fx_winter/0001.webp")
    assert all(os.path.isfile(p) for p in res["paths"])

    # 4) 导出 WebP：四角全透明 + 中心纯白毛绒不被抠穿
    with Image.open(res["paths"][0]) as im:
        rgba = im.convert("RGBA")
        w, h = rgba.size
        for xy in ((0, 0), (w - 1, 0), (0, h - 1), (w - 1, h - 1)):
            assert rgba.getpixel(xy)[3] == 0, "角点 %s 未透明" % (xy,)
        r, g, b, a = rgba.getpixel((w // 2, h // 2))
        assert a == 255, "角色中心白色毛绒被抠穿 alpha=%s" % a
        assert min(r, g, b) >= 220, "角色中心应为白色毛绒，实测 RGB=(%s,%s,%s)" % (r, g, b)

    # 5) 套装帧存在性判定
    assert outfit_has_action_frames(str(sprite_dir), "chibi_winter", "fx_winter") is True

    # 6) 运行时 frame_list 在 chibi_winter 下加载到专属帧
    from tests.conftest import get_qapp
    from petcore.consts_actions import _FRAME_CACHE
    get_qapp()
    monkeypatch.setattr("petcore.pet.frame_turn.SPRITE_DIR", str(sprite_dir))
    _FRAME_CACHE.clear()
    try:
        ctrl = _make_ctrl("chibi_winter")
        frames = ctrl.frame_list("fx_winter")
        assert frames
        assert len(frames) == len(res["paths"])
        assert all(not f.isNull() for f in frames)
        assert all(f.height() == 180 for f in frames)
    finally:
        _FRAME_CACHE.clear()


def test_actions_json_no_low_8fps_and_nonloop_duration_aligned():
    """所有动作 fps 不得低于 12；非循环动作 duration 与 frame_count/fps 误差 <= 1s。"""
    base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    with open(os.path.join(base, "assets", "data", "actions.json"), encoding="utf-8") as f:
        actions = json.load(f)["ACTIONS"]
    anim_root = os.path.join(base, "sprites", "anim")
    exts = {".png", ".webp", ".jpg", ".jpeg"}
    for name, spec in actions.items():
        fps = spec.get("fps", 12)
        assert isinstance(fps, (int, float)) and fps >= 12, "%s fps=%s" % (name, fps)
        if spec.get("loop") is not False:
            continue
        adir = os.path.join(anim_root, name)
        if not os.path.isdir(adir):
            continue
        count = sum(1 for fn in os.listdir(adir)
                    if os.path.splitext(fn)[1].lower() in exts)
        if count <= 0:
            continue
        expected = count / float(fps)
        assert abs(float(spec.get("duration", 0.0)) - expected) <= 1.0, (
            "%s duration=%s expected=%.2f (frames=%d fps=%s)"
            % (name, spec.get("duration"), expected, count, fps))


def test_frame_blend_smooth_tail_only(monkeypatch):
    """current_frame_blend 仅最后 30% 进度混合下一帧，前 70% 无拖影。"""
    frames = ["f1", "f2", "f3"]
    monkeypatch.setattr("petcore.pet.frame_turn.frame_anim_spec",
                        lambda act: {"fps": 12, "loop": True, "facing": "front"})
    monkeypatch.setattr("petcore.pet.frame_turn._FRAME_CACHE.get",
                        lambda key, spec, h: (frames, ""))
    ctrl = _make_ctrl(
        "default",
        _frame_action="idle_dance",
        _frame_index=0,
        _frame_elapsed=0.3,
        _frame_fps=12.0,
        _frame_loop=True,
        _frame_hold=False,
    )
    cur, nxt, alpha = ctrl.current_frame_blend()
    assert cur == "f1"
    assert nxt is None and alpha == 0.0
    ctrl._w._frame_elapsed = 0.85
    cur, nxt, alpha = ctrl.current_frame_blend()
    assert cur == "f1" and nxt == "f2"
    assert abs(alpha - 0.5) < 1e-6


def test_outfit_anim_import_dialog_offscreen_and_import(monkeypatch, tmp_path):
    """衣橱「导入动作…」弹窗离屏可用：动作下拉框、模式切换、MP4 导入并触发热重载回调。"""
    from tests.conftest import get_qapp
    get_qapp()
    monkeypatch.setenv("DFY_TEST_MODE", "1")

    sprite_dir = tmp_path / "sprites"
    _make_source_frames(sprite_dir / "anim" / "fx_winter")
    _make_outfit_front(sprite_dir)
    out_mp4 = tmp_path / "driving" / "fx_winter.mp4"
    export_driving_video(str(sprite_dir), "fx_winter", str(out_mp4), fps=16)

    from petcore.settings.outfit_anim_dialog import OutfitAnimImportDialog
    called = []
    dlg = OutfitAnimImportDialog(
        str(sprite_dir), "chibi_winter", "Q 版 · 毛绒冬装",
        on_imported=lambda: called.append(True),
    )
    try:
        # 1) 动作下拉框有项且带中文名
        assert dlg.action_box.count() >= 1
        assert "fx_winter" in dlg.actions()
        idx = dlg.action_box.findData("fx_winter")
        assert "堆雪人" in dlg.action_box.itemText(idx)

        # 2) 单文件 / 目录模式切换
        assert dlg.mode() == "single"
        dlg.set_mode("batch")
        assert dlg.mode() == "batch"
        assert dlg.batch_panel.isVisibleTo(dlg)
        assert not dlg.single_panel.isVisibleTo(dlg)
        dlg.set_mode("single")
        assert dlg.mode() == "single"
        assert dlg.single_panel.isVisibleTo(dlg)
        assert not dlg.batch_panel.isVisibleTo(dlg)

        # 3) 传入测试 MP4 导入，写入专属帧并触发 on_imported
        assert dlg.select_action("fx_winter") is True
        dlg.set_video_file(str(out_mp4))
        assert dlg.start_import() is True
        assert dlg.last_result is not None
        assert dlg.last_result["ok"] == 1
        assert called == [True]
        first = os.path.join(
            str(sprite_dir), "outfits", "chibi_winter", "anim", "fx_winter", "0001.webp")
        assert os.path.isfile(first)
        assert outfit_has_action_frames(str(sprite_dir), "chibi_winter", "fx_winter") is True
    finally:
        dlg.close()
        dlg.deleteLater()
