from petcore.voice import cover_library as cl


def test_snippet_track_detection():
    assert cl._is_snippet_track({"title": "寂寞烟火 (47秒1.0x版片段)", "duration": 100})
    assert not cl._is_snippet_track({"title": "寂寞烟火", "duration": 8.7})
    assert not cl._is_snippet_track({"title": "寂寞烟火", "duration": 240})
    assert not cl._is_snippet_track({"title": "寂寞烟火", "duration": 0})


def test_find_track_skips_snippet(tmp_path, monkeypatch):
    tracks = [
        {"id": "a", "title": "寂寞烟火 (47秒1.0x版片段)", "artist": "x", "duration": 8.7},
        {"id": "b", "title": "寂寞烟火", "artist": "朱婧汐", "duration": 240},
    ]
    monkeypatch.setattr(cl, "load_library", lambda d: tracks)
    assert cl.find_track(str(tmp_path), "寂寞烟火")["id"] == "b"
    only_snippet = tracks[:1]
    monkeypatch.setattr(cl, "load_library", lambda d: only_snippet)
    assert cl.find_track(str(tmp_path), "寂寞烟火") is None
