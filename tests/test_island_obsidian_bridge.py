import io
import os
import types

import pytest

os.environ["DFY_TEST_MODE"] = "1"

from petcore.island import folia_bridge as fb  # noqa: E402
from petcore.island.theme import THEMES, theme_key, theme_stylesheet  # noqa: E402

STATUS = {"ok": True, "data": {"data": {
    "playerState": "PLAYING", "positionMs": 1234,
    "current": {"title": "夜曲", "artist": "周杰伦", "album": "十一月的萧邦",
                "coverUrl": "https://x.test/c.jpg", "durationMs": 226000}}}}


class FakeClient:
    def __init__(self, status=None):
        self.status = status if status is not None else STATUS
        self.calls = 0
        self.controls = []

    def _request(self, method, path, payload=None, timeout=None):
        self.calls += 1
        return self.status

    def control(self, action, value=None):
        self.controls.append(action)
        return {"ok": True, "action": action}


def test_snapshot_parse_and_throttle(tmp_path):
    c = FakeClient()
    b = fb.FoliaBridge(str(tmp_path), client_factory=lambda: c, min_interval=60)
    s = b.snapshot()
    assert (s.active, s.playing, s.title, s.artist, s.album) == (True, True, "夜曲", "周杰伦", "十一月的萧邦")
    assert (s.position_ms, s.duration_ms, s.lyric_line) == (1234, 226000, "")
    b.snapshot()
    assert c.calls == 1
    b.snapshot(force=True)
    assert c.calls == 2


def test_idle_and_offline_degrade(tmp_path):
    idle = {"ok": True, "data": {"playerState": "IDLE", "current": None}}
    assert not fb.FoliaBridge(str(tmp_path), lambda: FakeClient(idle)).snapshot().active
    assert not fb.FoliaBridge(str(tmp_path), lambda: FakeClient({"ok": False})).snapshot().active
    assert not fb.FoliaBridge(str(tmp_path)).snapshot().active  # 测试模式无 factory

    def boom():
        raise RuntimeError("x")
    assert not fb.FoliaBridge(str(tmp_path), boom).snapshot().active
    assert fb.FoliaBridge(str(tmp_path)).control("next")["ok"] is False


def test_control_syncs_host(tmp_path):
    c = FakeClient()
    b = fb.FoliaBridge(str(tmp_path), lambda: c)
    host = types.SimpleNamespace(main_pet=None)
    assert b.control("toggle", host)["ok"]
    assert c.controls == ["toggle"]
    assert host._island_music_state["title"] == "夜曲" and host.media_title == "夜曲"
    assert b.control("bogus")["ok"] is False


def test_cover_cache(tmp_path):
    app = str(tmp_path)
    assert fb.cover_cache_path(app, "file:///etc/passwd") == ""
    assert fb.cover_cache_path(app, "javascript:1") == ""
    p = fb.cover_cache_path(app, "https://x.test/c.jpg")
    assert p.startswith(os.path.join(app, "data", "cache", "folia_cover"))
    assert fb.fetch_cover(app, "ftp://x/y") is None
    assert fb.fetch_cover(app, "https://x.test/c.jpg") is None  # 测试模式无网络
    got = fb.fetch_cover(app, "https://x.test/c.jpg", opener=lambda u, timeout: io.BytesIO(b"img"))
    assert got == p and os.path.isfile(p)
    big = lambda u, timeout: io.BytesIO(b"0" * (fb.COVER_MAX_BYTES + 5))  # noqa: E731
    assert fb.fetch_cover(app, "https://y.test/b.jpg", opener=big) is None


def test_theme():
    assert theme_key("obsidian") == "obsidian"
    assert theme_key("classic") == "classic"
    assert theme_key("junk") == "obsidian" and theme_key(None) == "obsidian"
    css = theme_stylesheet(THEMES["obsidian"], "Segoe UI")
    for sel in ("QTabBar::tab:selected", "QTableWidget", "QScrollBar", "QPushButton#IslandTodoAdd"):
        assert sel in css
    for key, th in THEMES.items():
        assert theme_stylesheet(th, "Segoe UI"), key


def _lum(h):
    r, g, b = (int(h[i:i + 2], 16) / 255 for i in (1, 3, 5))
    f = lambda v: v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4  # noqa: E731
    return 0.2126 * f(r) + 0.7152 * f(g) + 0.0722 * f(b)


@pytest.mark.parametrize("fg,bg", [("text", "surface"), ("muted", "control"), ("muted", "surface"),
                                   ("primary_text", "primary")])
def test_obsidian_contrast(fg, bg):
    t = THEMES["obsidian"]
    a, b = sorted((_lum(getattr(t, fg)), _lum(getattr(t, bg))), reverse=True)
    assert (a + 0.05) / (b + 0.05) >= 4.5
