# -*- coding: utf-8 -*-
"""Wave 25：Colab 冬装换皮任务包 pack/unpack 闭环与 Notebook 静态校验。"""
from __future__ import annotations

import ast
import io
import json
import os
import subprocess
import sys
import zipfile
from pathlib import Path

import cv2
from PIL import Image, ImageDraw

from petcore.pet.outfits import outfit_has_action_frames

BASE = Path(__file__).resolve().parents[1]
TOOL = BASE / "tools" / "colab_winter_pack.py"
NOTEBOOK = BASE / "tools" / "colab_wan22_winter_swap.ipynb"


def _run_cli(*args):
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    return subprocess.run(
        [sys.executable, str(TOOL), *[str(a) for a in args]],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        env=env, check=False,
    )


def _frame_image(w=120, h=160, dy=0, color=(40, 110, 200, 255)):
    im = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(im)
    draw.ellipse((30, 30 + dy, 90, 130 + dy), fill=color)
    draw.ellipse((48, 68 + dy, 72, 92 + dy), fill=(255, 255, 255, 255))
    return im


def _make_action_frames(sprite_dir, action, count):
    adir = sprite_dir / "anim" / action
    adir.mkdir(parents=True, exist_ok=True)
    for i in range(count):
        _frame_image(dy=i % 2).save(adir / ("%04d.png" % (i + 1)))


def _make_outfit_front(sprite_dir, outfit):
    odir = sprite_dir / "outfits" / outfit
    odir.mkdir(parents=True, exist_ok=True)
    im = _frame_image(90, 120, color=(70, 130, 210, 255))
    im.save(odir / "正面.webp", "WEBP", lossless=True)


def _make_actions_json(path):
    data = {
        "ACTIONS": {
            "fx_winter": {"fps": 8, "loop": False},
            "eat_candy": {"fps": 10, "loop": False},
            "idle_dance": {"loop": False},
            "walk": {"fps": 6, "loop": True},
        }
    }
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def _webp_bytes(im):
    buf = io.BytesIO()
    im.save(buf, "WEBP", lossless=True)
    return buf.getvalue()


def test_pack_sample_and_unpack_closed_loop(tmp_path):
    sprite_dir = tmp_path / "sprites"
    counts = {"fx_winter": 3, "eat_candy": 4, "idle_dance": 2, "walk": 5}
    for action, count in counts.items():
        _make_action_frames(sprite_dir, action, count)
    _make_outfit_front(sprite_dir, "chibi_winter")
    actions_json = tmp_path / "actions.json"
    _make_actions_json(actions_json)
    pack_zip = tmp_path / "chibi_winter_colab_pack.zip"

    res = _run_cli(
        "pack", "--outfit", "chibi_winter", "--mode", "sample",
        "--sprite-dir", sprite_dir, "--actions-json", actions_json,
        "--out-zip", pack_zip, "--canvas-size", "512",
    )
    assert res.returncode == 0, res.stdout + res.stderr
    assert pack_zip.is_file() and pack_zip.stat().st_size > 0

    expected = {
        "fx_winter": (8, 3, True),
        "eat_candy": (10, 4, True),
        "idle_dance": (12, 2, False),
    }
    with zipfile.ZipFile(pack_zip) as zf:
        names = set(zf.namelist())
        assert {"manifest.json", "refer_chibi_winter.png"} <= names
        for name in expected:
            assert "videos/%s.mp4" % name in names
            (tmp_path / ("%s.mp4" % name)).write_bytes(zf.read("videos/%s.mp4" % name))
        assert "videos/walk.mp4" not in names
        manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
        refer_bytes = zf.read("refer_chibi_winter.png")

    assert manifest["outfit_id"] == "chibi_winter"
    assert manifest["refer_image"] == "refer_chibi_winter.png"
    by_name = {a["name"]: a for a in manifest["actions"]}
    assert set(by_name) == set(expected)
    for name, (fps, frame_count, prefer) in expected.items():
        row = by_name[name]
        assert row["fps"] == fps
        assert row["frame_count"] == frame_count
        assert row["loop"] is False
        assert row["prefer_replace"] is prefer
        assert row["replace_strategy"] == ("prefer_replace" if prefer else "replace")
        assert row["video"] == "videos/%s.mp4" % name

    with Image.open(io.BytesIO(refer_bytes)) as im:
        assert im.size == (512, 512)
        rgb = im.convert("RGB")
        for xy in ((0, 0), (511, 0), (0, 511), (511, 511)):
            assert rgb.getpixel(xy) == (255, 255, 255)
        assert any(px != (255, 255, 255) for px in rgb.getdata())

    for name, (fps, frame_count, _prefer) in expected.items():
        cap = cv2.VideoCapture(str(tmp_path / ("%s.mp4" % name)))
        assert cap.isOpened()
        try:
            assert abs(cap.get(cv2.CAP_PROP_FPS) - fps) < 0.5
            assert int(cap.get(cv2.CAP_PROP_FRAME_COUNT)) == frame_count
            ok, frame = cap.read()
            assert ok and frame is not None
            assert frame.shape[:2] == (512, 512)
            b, g, r = (int(v) for v in frame[0, 0])
            assert b <= 15 and g >= 240 and r <= 15
        finally:
            cap.release()

    cloud_zip = tmp_path / "chibi_winter_ready.zip"
    with zipfile.ZipFile(cloud_zip, "w", zipfile.ZIP_DEFLATED) as zf:
        for name in expected:
            for i in range(1, 3):
                zf.writestr("%s/%04d.webp" % (name, i), _webp_bytes(_frame_image(dy=i % 2)))

    res2 = _run_cli(
        "unpack", "--zip", cloud_zip,
        "--sprite-dir", sprite_dir, "--outfit", "chibi_winter",
    )
    assert res2.returncode == 0, res2.stdout + res2.stderr
    assert "fx_winter" in res2.stdout and "idle_dance" in res2.stdout
    for name in expected:
        adir = sprite_dir / "outfits" / "chibi_winter" / "anim" / name
        frames = sorted(adir.glob("*.webp"))
        assert len(frames) == 2
        with Image.open(frames[0]) as im:
            assert im.mode == "RGBA"
            assert im.getchannel("A").getbbox() is not None
        assert outfit_has_action_frames(str(sprite_dir), "chibi_winter", name) is True


def test_unpack_rejects_invalid_non_rgba_frame(tmp_path):
    sprite_dir = tmp_path / "sprites"
    _make_outfit_front(sprite_dir, "chibi_winter")
    bad_zip = tmp_path / "bad_result.zip"
    rgb_buf = io.BytesIO()
    Image.new("RGB", (32, 32), (10, 20, 30)).save(rgb_buf, "WEBP")
    with zipfile.ZipFile(bad_zip, "w") as zf:
        zf.writestr("fx_winter/0001.webp", rgb_buf.getvalue())
    res = _run_cli(
        "unpack", "--zip", bad_zip,
        "--sprite-dir", sprite_dir, "--outfit", "chibi_winter",
    )
    assert res.returncode != 0
    assert "RGBA" in (res.stdout + res.stderr)
    target = sprite_dir / "outfits" / "chibi_winter" / "anim" / "fx_winter"
    assert not target.exists()


def _cell_source(cell):
    src = cell.get("source", "")
    return "".join(src) if isinstance(src, list) else str(src)


def test_notebook_is_valid_nbformat_v4_and_all_code_cells_parse():
    nb = json.loads(NOTEBOOK.read_text(encoding="utf-8"))
    assert nb["nbformat"] == 4
    assert isinstance(nb["nbformat_minor"], int) and nb["nbformat_minor"] >= 4
    cells = nb["cells"]
    code_cells = [c for c in cells if c["cell_type"] == "code"]
    md_cells = [c for c in cells if c["cell_type"] == "markdown"]
    assert len(code_cells) == 5
    assert len(md_cells) >= 1
    sources = []
    for cell in code_cells:
        assert "metadata" in cell and "outputs" in cell and "execution_count" in cell
        src = _cell_source(cell)
        assert src.strip()
        ast.parse(src, filename="notebook_%s.py" % cell.get("id", "cell"))
        for line in src.splitlines():
            stripped = line.lstrip()
            assert not stripped.startswith("!"), "禁止 ! 魔术命令: %s" % line
            assert not stripped.startswith("%"), f"禁止 % 魔术命令: {line}"
        sources.append(src)
    joined = "\n".join(sources)
    for token in (
        "subprocess.run", "Wan-AI/Wan2.2-Animate-14B", "replace_flag",
        "done_manifest.json", "failed.json", "chibi_winter_ready.zip",
        "preview_grid.png", "RUN_MODE", "resolution_area", "70", "36",
        "768, 768", "640, 640", "512, 512",
    ):
        assert token in joined, "Notebook 缺少关键配置: %s" % token
