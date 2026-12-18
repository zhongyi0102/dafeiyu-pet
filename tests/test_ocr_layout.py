# -*- coding: utf-8 -*-
"""QQ 风格本地取字多策略识别、排版合并与原图划词浮层单元测试。"""
import os
import sys

from PIL import Image

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE not in sys.path:
    sys.path.insert(0, BASE)


def test_sort_merge_selection_and_url_extraction():
    from petcore.vision.ocr_layout import boxes_in_selection, extract_first_url, sort_and_merge_ocr_items

    # 乱序输入两行（第 1 行两块左右分布，第 2 行一个网址）
    raw_items = [
        {"box": [[10, 80], [260, 80], [260, 110], [10, 110]], "text": "www.dongman.to", "score": 0.999},
        {"box": [[160, 12], [280, 12], [280, 40], [160, 40]], "text": "世界", "score": 0.98},
        {"box": [[10, 10], [120, 10], [120, 42], [10, 42]], "text": "你好", "score": 0.99},
    ]
    ordered, merged = sort_and_merge_ocr_items(raw_items)
    assert [it["text"] for it in ordered] == ["你好", "世界", "www.dongman.to"]
    assert merged == "你好 世界\nwww.dongman.to"

    # 选区命中测试：只框住第 2 行
    hits = boxes_in_selection(ordered, (0, 75, 300, 120))
    assert hits == [2]
    assert extract_first_url(merged) == "https://www.dongman.to"
    assert extract_first_url("纯中文没有链接") is None


def test_recognize_with_fallback_recovers_dark_banner_and_single_line():
    from petcore.vision.ocr_layout import recognize_with_fallback

    # 1) 模拟暗底白字：首次返回空，反色增强后识别成功，且坐标映射回原图范围
    calls = {"n": 0}

    def fake_engine_invert(arr, use_det=True, use_cls=True, use_rec=True):
        calls["n"] += 1
        if calls["n"] == 1:
            return None, None
        # work 图是 pad=40, scale=2.0 -> 映射回原图应落在 [0..460, 0..78]
        return [[[[160.0, 100.0], [820.0, 100.0], [820.0, 210.0], [160.0, 210.0]], "www.dongman.to", 0.998]], None

    img = Image.new("RGB", (460, 78), (22, 24, 38))
    items = recognize_with_fallback(fake_engine_invert, img)
    assert len(items) == 1 and items[0]["text"] == "www.dongman.to"
    for pt in items[0]["box"]:
        assert 0.0 <= pt[0] <= 460.0 and 0.0 <= pt[1] <= 78.0

    # 2) 模拟极端超窄单行：det 两次均空，走 use_det=False 直识兜底
    def fake_engine_rec_only(arr, use_det=True, use_cls=True, use_rec=True):
        if use_det:
            return None, None
        return [["www.dongman.to", 0.995]], None

    items2 = recognize_with_fallback(fake_engine_rec_only, img)
    assert len(items2) == 1 and items2[0]["text"] == "www.dongman.to"


def test_ocr_result_overlay_widget_selection_and_url():
    os.environ.setdefault("DFY_TEST_MODE", "1")
    from PySide6.QtGui import QPixmap
    from conftest import get_qapp
    from petcore.vision.ocr_overlay import OcrResultOverlay

    app = get_qapp()
    pix = QPixmap(460, 78)
    items = [{"box": [[80.0, 16.0], [390.0, 16.0], [390.0, 62.0], [80.0, 62.0]], "text": "www.dongman.to", "score": 0.9995}]
    ov = OcrResultOverlay(pix, items, "www.dongman.to", auto_copy=False)
    assert ov._url == "https://www.dongman.to"
    ov._canvas.select_all()
    assert ov._selected_text() == "www.dongman.to"
    ov._toggle_editor()
    assert (not ov._editor.isHidden()) and ov._editor.toPlainText() == "www.dongman.to"
    ov.close()
    ov.deleteLater()
    app.processEvents()
