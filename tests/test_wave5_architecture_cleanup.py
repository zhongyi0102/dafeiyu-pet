# -*- coding: utf-8 -*-
import ast
import importlib
import os
import sys

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE not in sys.path:
    sys.path.insert(0, os.path.join(BASE, "tests", "scripts"))


def test_appcontext_is_dict():
    from petcore.app.context import AppContext
    ctx = AppContext({})
    assert isinstance(ctx, dict)


def test_appcontext_keys(monkeypatch, tmp_path):
    monkeypatch.setenv("DFY_TEST_MODE", "1")
    monkeypatch.setenv("DFY_APP_DIR", str(tmp_path))
    from petcore.app.context import build_app_context
    ctx = build_app_context()
    assert ctx.app_dir is not None
    assert ctx.log is not None
    assert ctx.pro is not None
    assert ctx.sv is not None
    assert ctx.consts is not None
    assert ctx["P"] is ctx["PRO"]
    assert hasattr(ctx["P"], "normalize_cfg")
    assert hasattr(ctx["P"], "_hit")


def test_with_overrides():
    from petcore.app.context import AppContext
    ctx = AppContext({})
    ctx.with_overrides({"TEST_MODE": True})
    assert ctx["TEST_MODE"] is True
    assert "__builtins__" not in ctx
    assert "PetApp" not in ctx


def test_deskpet_no_wildcard():
    path = os.path.join(BASE, "桌宠.py")
    src = open(path, encoding="utf-8").read()
    tree = ast.parse(src)
    bad = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module == "petcore.consts":
            for a in node.names:
                if a.name == "*":
                    bad.append(node.lineno)
    assert not bad


def test_deskpet_no_globals_runtime():
    path = os.path.join(BASE, "桌宠.py")
    src = open(path, encoding="utf-8").read()
    tree = ast.parse(src)
    bad = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            for t in node.targets:
                if isinstance(t, ast.Attribute) and t.attr == "_app_runtime":
                    v = node.value
                    if isinstance(v, ast.Call) and isinstance(v.func, ast.Name) and v.func.id == "globals":
                        bad.append(node.lineno)
    assert not bad


def test_ui_reexports():
    names = (
        "form_layout",
        "text_layout",
        "nav_icons",
        "wrapped_text",
        "ui_style",
        "window_geometry",
        "toggle_switch",
        "qss_settings",
    )
    for name in names:
        old_mod = importlib.import_module(f"petcore.{name}")
        new_mod = importlib.import_module(f"petcore.ui.{name}")
        assert old_mod is new_mod


def test_config_app_reexports():
    for name in ("timeouts", "data_loader", "consts_lines", "json_store"):
        old_mod = importlib.import_module(f"petcore.{name}")
        new_mod = importlib.import_module(f"petcore.config.{name}")
        assert old_mod is new_mod
    for name in ("bluetooth_provider", "bluetooth_service", "weather_service", "geo_locate"):
        old_mod = importlib.import_module(f"petcore.{name}")
        new_mod = importlib.import_module(f"petcore.app.{name}")
        assert old_mod is new_mod
    dl = importlib.import_module("petcore.data_loader")
    assert os.path.isdir(dl._data_dir())
    assert isinstance(dl.load_json("consts_presets.json"), dict)


def test_architecture_redline8():
    sys.path.insert(0, os.path.join(BASE, "tests", "scripts"))
    import test_architecture as ta
    assert ta.check_no_wildcard_or_globals_runtime() == []
    assert ta.check_file_size_ratchet() == []
