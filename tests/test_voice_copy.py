# -*- coding: utf-8 -*-
"""test_voice_copy.py — 语音条「复制成文件」的行为约定。

用户诉求（2026-12）：
  「桌宠发的语音条要能复制」「语音能被复制发送」
  —— 复制后粘贴到 QQ/微信能直接发出去，不是复制一段文字。

这组测试锁住：
  1. 剪贴板里放的是**文件 URL**（mime.setUrls），不是纯文本
  2. 同时带 text/uri-list 文本形式（有些程序只认这个）
  3. 文件丢失时明确失败，不静默
  4. 没有语音的气泡不出语音菜单项
  5. 菜单项齐全（复制 / 另存 / 播放 / 停止 / 显示文字）
"""
import os
import sys
import wave

import pytest

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE not in sys.path:
    sys.path.insert(0, BASE)


@pytest.fixture(scope="module")
def qapp():
    os.environ.setdefault("DFY_TEST_MODE", "1")
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication(sys.argv)
    yield app


@pytest.fixture()
def wav(tmp_path):
    """造一个 1 秒的合法 wav。"""
    p = str(tmp_path / "voice.wav")
    with wave.open(p, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(b"\x00\x00" * 16000)
    return p


@pytest.fixture()
def bubble(qapp, wav):
    from petcore.chat import ChatBubble
    return ChatBubble("pet", "测试语音", voice_path=wav,
                      voice_sec=1.0, voice_text="测试文字")


# ============================================================
# 菜单项
# ============================================================

class TestMenuItems:
    def test_有语音时有复制项(self, bubble):
        menu = bubble._bubble_menu()
        texts = [a.text() for a in menu.actions() if a.text()]
        assert any("复制语音文件" in t for t in texts), texts

    def test_有语音时有另存项(self, bubble):
        texts = [a.text() for a in bubble._bubble_menu().actions() if a.text()]
        assert any("另存" in t for t in texts), texts

    def test_有语音时有播放控制(self, bubble):
        texts = [a.text() for a in bubble._bubble_menu().actions() if a.text()]
        assert any("播放" in t for t in texts)
        assert any("停止" in t for t in texts)

    def test_有文字时有显示文字项(self, bubble):
        texts = [a.text() for a in bubble._bubble_menu().actions() if a.text()]
        assert any("显示文字" in t for t in texts), texts

    def test_无语音气泡没有语音菜单项(self, qapp):
        from petcore.chat import ChatBubble
        b = ChatBubble("pet", "纯文字消息")
        texts = [a.text() for a in b._bubble_menu().actions() if a.text()]
        assert not any("复制语音" in t for t in texts), texts
        assert not any("播放" in t for t in texts), texts

    def test_空文字气泡菜单为空(self, qapp):
        from petcore.chat import ChatBubble
        b = ChatBubble("pet", "")
        menu = b._bubble_menu()
        assert not menu.actions(), "空气泡不该有菜单项"


# ============================================================
# 剪贴板：必须是文件，不是文字
# ============================================================

class _FakeClipboard:
    """隔离系统剪贴板：既完整验证 _copy_voice_file 写入的 QMimeData，又不污染用户真实剪贴板。"""
    def __init__(self):
        self._mime = None

    def setMimeData(self, md):
        self._mime = md

    def mimeData(self):
        return self._mime


@pytest.fixture
def fake_clipboard(monkeypatch):
    from PySide6.QtGui import QGuiApplication
    cb = _FakeClipboard()
    monkeypatch.setattr(QGuiApplication, "clipboard", staticmethod(lambda: cb))
    return cb


class TestClipboardFile:
    def test_剪贴板有文件URL(self, bubble, wav, fake_clipboard):
        assert bubble._copy_voice_file(wav) is True
        md = fake_clipboard.mimeData()
        assert md.hasUrls(), "剪贴板里没有文件 URL（粘贴不出文件）"
        urls = md.urls()
        assert len(urls) >= 1
        got = urls[0].toLocalFile().replace("\\", "/")
        assert got.endswith("voice.wav"), got

    def test_剪贴板同时有文本形式(self, bubble, wav, fake_clipboard):
        """有些程序只认 text/uri-list 文本，所以两种都要带。"""
        assert bubble._copy_voice_file(wav) is True
        md = fake_clipboard.mimeData()
        assert md.hasText()
        assert "file://" in md.text().lower(), md.text()

    def test_文件丢失时返回False(self, bubble, tmp_path):
        missing = str(tmp_path / "不存在.wav")
        assert bubble._copy_voice_file(missing) is False

    def test_空路径返回False(self, bubble):
        assert bubble._copy_voice_file("") is False

    def test_路径是绝对路径(self, bubble, wav, fake_clipboard):
        """相对路径粘出去别人打不开。"""
        assert bubble._copy_voice_file(wav) is True
        md = fake_clipboard.mimeData()
        got = md.urls()[0].toLocalFile()
        assert os.path.isabs(got)


# ============================================================
# 方法归属（拆分后的约束）
# ============================================================

class TestMethodPlacement:
    """语音相关方法放在 VoiceCardMixin 里（chat.py 行数预算）。"""

    def test_方法在VoiceCardMixin(self):
        from petcore.chat.voice_card import VoiceCardMixin
        for name in ("_copy_voice_file", "_save_voice_as",
                     "_bubble_menu", "contextMenuEvent"):
            assert hasattr(VoiceCardMixin, name), "VoiceCardMixin 缺 %s" % name

    def test_chat_py在行数预算内(self):
        """架构红线：chat.py 不能超 3500 行。"""
        import io
        p = os.path.join(BASE, "petcore", "chat", "window.py")
        n = len(io.open(p, encoding="utf-8").read().split("\n"))
        assert n <= 3500, "chat.py 有 %d 行，超预算 3500" % n
