# -*- coding: utf-8 -*-
"""test_call_screen.py — 语音通话屏幕感知与 HUD 高亮单元测试。"""

from __future__ import annotations

import io
import os
import pytest
from PIL import Image

from petcore.vision.call_screen import (
    RollingScreenMemory,
    capture_dual_view,
    draw_cursor_marker,
    is_private_window,
    is_screen_intent,
)
from petcore.vision.screen_hud import ScreenHighlightHud, extract_hud_regions


# ---- 1. 隐私黑名单测试 ----


@pytest.mark.parametrize(
    ("title", "proc"),
    [
        ("1Password - Vault", "1password.exe"),
        ("Bitwarden Web Vault", "chrome.exe"),
        ("KeePassXC - database.kdbx", "keepassxc.exe"),
        ("LastPass Password Manager", "msedge.exe"),
        ("支付宝 - 收银台付款", "chrome.exe"),
        ("微信支付确认", "WeChat.exe"),
        ("招商银行网上银行 - 网银登录", "chrome.exe"),
        ("请输入登录密码", "app.exe"),
        ("安全校验 - 短信验证码", "chrome.exe"),
        ("Change your password", "firefox.exe"),
        ("无痕浏览 - Edge", "msedge.exe"),
        ("", "Bitwarden.exe"),
    ],
)
def test_is_private_window_blocks_sensitive(title, proc):
    assert is_private_window(title, proc) is True


@pytest.mark.parametrize(
    ("title", "proc"),
    [
        ("main.py - dafeiyu-pet - Visual Studio Code", "Code.exe"),
        ("哔哩哔哩 (゜-゜)つロ 干杯~", "chrome.exe"),
        ("Spotify Premium", "Spotify.exe"),
        ("Windows Terminal", "WindowsTerminal.exe"),
        ("", ""),
        (None, None),
    ],
)
def test_is_private_window_allows_normal(title, proc):
    assert is_private_window(title, proc) is False


# ---- 2. 自然语言看屏意图测试 ----


@pytest.mark.parametrize(
    "text",
    [
        "你看这个怎么回事",
        "帮我看看这段代码哪里错了",
        "屏幕上这个弹窗能关吗",
        "这行报错是什么意思啊",
        "这里啥意思呀",
        "这个怎么改比较好",
        "保存按钮在哪呢",
        "刚才那个图表再讲一下",
        "看看这个页面排版",
        "What is on my screen right now?",
        "Can you look at my screen and check this error?",
        "Where is the button to export?",
    ],
)
def test_is_screen_intent_positive(text):
    assert is_screen_intent(text) is True


@pytest.mark.parametrize(
    "text",
    [
        "今天天气怎么样",
        "晚上吃什么好呢",
        "帮我设一个明天八点的提醒",
        "唱首歌给我听",
        "",
        None,
    ],
)
def test_is_screen_intent_negative(text):
    assert is_screen_intent(text) is False


# ---- 3. RollingScreenMemory 去重 / 30s 过期 / 最多 3 帧测试 ----


def _solid_jpeg_bytes(rgb: tuple[int, int, int]) -> bytes:
    img = Image.new("RGB", (64, 36), rgb)
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=90)
    return buf.getvalue()


def test_rolling_memory_dedup_and_cap(tmp_path):
    mem = RollingScreenMemory(max_frames=3, max_age_sec=30.0, diff_threshold=0.04)

    paths = []
    for i in range(4):
        p = tmp_path / f"f{i}.jpg"
        p.write_bytes(b"img")
        paths.append(str(p))

    dark = _solid_jpeg_bytes((10, 10, 10))
    almost_dark = _solid_jpeg_bytes((12, 12, 12))  # MAE ~0.008 < 0.04
    mid = _solid_jpeg_bytes((120, 120, 120))
    bright = _solid_jpeg_bytes((230, 230, 230))
    mid2 = _solid_jpeg_bytes((60, 60, 60))

    assert mem.push_frame(paths[0], dark, ts=100.0) is True
    # 与上一帧几乎相同 -> 应被去重跳过
    assert mem.push_frame(paths[1], almost_dark, ts=102.0) is False
    assert len(mem) == 1

    # 画面明显变化 -> 依次入队
    assert mem.push_frame(paths[1], mid, ts=105.0) is True
    assert mem.push_frame(paths[2], bright, ts=110.0) is True
    assert mem.push_frame(paths[3], mid2, ts=115.0) is True

    # 最多保留 3 帧，最早的 paths[0] 被挤出
    assert len(mem) == 3
    assert mem.recent_paths(limit=3, now=120.0) == [paths[1], paths[2], paths[3]]


def test_rolling_memory_30s_expiry_and_missing_file(tmp_path):
    mem = RollingScreenMemory(max_frames=3, max_age_sec=30.0, diff_threshold=0.04)
    p1 = tmp_path / "old.jpg"
    p2 = tmp_path / "mid.jpg"
    p3 = tmp_path / "gone.jpg"
    p1.write_bytes(b"1")
    p2.write_bytes(b"2")
    p3.write_bytes(b"3")

    assert mem.push_frame(str(p1), [0.0] * 16, ts=100.0) is True
    assert mem.push_frame(str(p2), [0.5] * 16, ts=120.0) is True
    assert mem.push_frame(str(p3), [1.0] * 16, ts=125.0) is True

    # 删除 p3 模拟文件被清理
    p3.unlink()

    # 在 t=135.0 时，p1（100.0，已过 35s）应过期，p3 不存在应过滤，仅剩 p2
    assert mem.recent_paths(limit=3, now=135.0) == [str(p2)]
    # 在 t=160.0 时全部过期
    assert mem.recent_paths(limit=3, now=160.0) == []


# ---- 4. 双视角截图安全守卫与光标绘制测试 ----


def test_capture_dual_view_respects_test_mode(monkeypatch, tmp_path):
    monkeypatch.setenv("DFY_TEST_MODE", "1")
    called = []
    monkeypatch.setattr(
        "petcore.vision.call_screen.get_foreground_window_info",
        lambda: (called.append(True) or ("Code", "Code.exe", (0, 0, 800, 600))),
    )
    assert capture_dual_view(out_dir=str(tmp_path)) == []
    assert called == []


def test_capture_dual_view_blocks_private_window(monkeypatch, tmp_path):
    monkeypatch.setenv("DFY_TEST_MODE", "1")
    monkeypatch.setattr(
        "petcore.vision.call_screen.get_foreground_window_info",
        lambda: ("1Password - Vault", "1password.exe", (0, 0, 800, 600)),
    )
    assert capture_dual_view(out_dir=str(tmp_path), allow_in_test_mode=True) == []


def test_capture_dual_view_writes_two_jpegs_when_mocked(monkeypatch, tmp_path):
    monkeypatch.setenv("DFY_TEST_MODE", "1")
    monkeypatch.setattr(
        "petcore.vision.call_screen.get_foreground_window_info",
        lambda: ("main.py - VS Code", "Code.exe", (0, 0, 1920, 1080)),
    )
    monkeypatch.setattr("petcore.vision.call_screen._get_cursor_pos", lambda: (500, 400))
    monkeypatch.setattr(
        "petcore.vision.call_screen._grab_region",
        lambda rect: Image.new("RGB", (1920, 1080) if rect and rect[2] > 1000 else (480, 480), (40, 50, 60)),
    )

    paths = capture_dual_view(out_dir=str(tmp_path), allow_in_test_mode=True)
    assert len(paths) == 2
    assert all(os.path.isfile(p) for p in paths)
    with Image.open(paths[0]) as fg:
        assert max(fg.size) <= 1280
    with Image.open(paths[1]) as cur:
        assert cur.size == (480, 480)


def test_draw_cursor_marker_changes_center_pixels():
    img = Image.new("RGB", (100, 100), (20, 20, 20))
    marked = draw_cursor_marker(img, 50, 50)
    r, g, b = marked.getpixel((50, 50))
    # 珊瑚色圆点使红色通道显著高于原底色
    assert r > 150 and r > g and r > b


# ---- 5. HUD 标签解析与 TTS 剥离测试 ----


def test_extract_hud_regions_parses_and_strips_for_tts():
    reply = (
        "点左上角那个蓝色按钮就行 [HUD:120,80,260,140,保存按钮] ，"
        "或者看右下角报错 [HUD:700,820,980,950,报错行]。"
    )
    cleaned, regions = extract_hud_regions(reply)
    assert "[HUD" not in cleaned
    assert "120" not in cleaned
    assert "保存按钮" not in cleaned
    assert "点左上角那个蓝色按钮就行" in cleaned
    assert len(regions) == 2
    assert regions[0] == {"x1": 120, "y1": 80, "x2": 260, "y2": 140, "label": "保存按钮"}
    assert regions[1] == {"x1": 700, "y1": 820, "x2": 980, "y2": 950, "label": "报错行"}


def test_extract_hud_regions_clamps_swaps_and_drops_malformed():
    reply = (
        "看这里 [HUD:1200,500,-10,200,反序框] "
        "[HUD:100,100,100,200,零宽框] "
        "[HUD:bad_syntax] 好了。"
    )
    cleaned, regions = extract_hud_regions(reply)
    assert "[HUD" not in cleaned
    assert cleaned == "看这里 好了。"
    assert len(regions) == 1
    assert regions[0] == {"x1": 0, "y1": 200, "x2": 1000, "y2": 500, "label": "反序框"}


def test_screen_highlight_hud_respects_test_mode(monkeypatch):
    from tests.conftest import get_qapp

    monkeypatch.setenv("DFY_TEST_MODE", "1")
    get_qapp()
    hud = ScreenHighlightHud()
    try:
        shown = hud.show_regions(
            [{"x1": 100, "y1": 100, "x2": 400, "y2": 300, "label": "这里"}],
            duration_ms=3500,
        )
        assert shown is False
        assert hud.isVisible() is False
        assert len(hud.active_regions) == 1
        hud.hide_hud()
        assert hud.active_regions == []
    finally:
        hud.close()


def test_rolling_screen_memory_eviction_and_cleanup_temp_safety(monkeypatch, tmp_path):
    sys_tmp = tmp_path / "sys_tmp"
    outside = tmp_path / "outside"
    sys_tmp.mkdir()
    outside.mkdir()
    monkeypatch.setattr("petcore.vision.call_screen.tempfile.gettempdir", lambda: str(sys_tmp))

    f_evict_cap = sys_tmp / "dfy_call_1.jpg"
    f_evict_age = sys_tmp / "dfy_call_2.jpg"
    f_keep_in_tmp = sys_tmp / "user_fixture.jpg"
    f_keep_outside = outside / "dfy_call_user.jpg"
    f_cleanup = sys_tmp / "dfy_call_3.jpg"
    for p in (f_evict_cap, f_evict_age, f_keep_in_tmp, f_keep_outside, f_cleanup):
        p.write_bytes(b"img")

    mem = RollingScreenMemory(max_frames=2, max_age_sec=10.0, diff_threshold=0.04)
    # 1) 超过 max_frames 淘汰：dfy_call_1.jpg 被安全删除，非 dfy_call_ 与临时目录外文件保留
    assert mem.push_frame(str(f_evict_cap), [0.0] * 16, ts=100.0) is True
    assert mem.push_frame(str(f_keep_in_tmp), [0.3] * 16, ts=101.0) is True
    assert mem.push_frame(str(f_keep_outside), [0.6] * 16, ts=102.0) is True
    assert not f_evict_cap.exists()
    assert f_keep_in_tmp.exists()
    assert f_keep_outside.exists()

    # 再推入一帧把 f_keep_in_tmp 挤出 max_frames -> 仍不能删除非 dfy_call_ 文件
    assert mem.push_frame(str(f_evict_age), [0.9] * 16, ts=103.0) is True
    assert f_keep_in_tmp.exists()
    assert f_keep_outside.exists()

    # 2) 超过 max_age_sec 淘汰：f_evict_age 被删除，f_keep_outside 依然保留
    assert mem.push_frame(str(f_cleanup), [0.1] * 16, ts=120.0) is True
    assert not f_evict_age.exists()
    assert f_keep_outside.exists()
    assert f_cleanup.exists()

    # 3) cleanup() 清空缓冲并删除剩余 dfy_call_ 临时文件
    mem.cleanup()
    assert len(mem) == 0
    assert not f_cleanup.exists()
    assert f_keep_in_tmp.exists()
    assert f_keep_outside.exists()
