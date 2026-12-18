# -*- coding: utf-8 -*-
"""test_memory_scope.py — 记忆作用域的设计约定测试。

## 设计决定（2026-12）

**记忆独立于会话**：删除对话只删聊天记录与附件，
已抽取的长期记忆（memory.json）保留，跨会话生效。

理由：记忆是「对用户的认知」（喜欢猫、在做 XX 项目），
不该因为清理某次对话就丢掉。这是有意设计，不是遗漏。

## 这组测试锁住什么

1. 删除对话时**不删记忆**（设计约定的机器化）
2. 删除对话框**明确告知用户**记忆会保留
   （否则用户以为记忆也没了，下次发现「它还记得」会困惑）
3. 文案指向的入口真实存在（聊天窗口「设置」→「长期记忆…」）
"""
import io
import os
import re


BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _read(rel):
    return io.open(os.path.join(BASE, rel), "r", encoding="utf-8").read()


# ============================================================
# 1. 删除对话不碰记忆
# ============================================================

class TestDeleteSessionKeepsMemory:
    """_delete_session 只删聊天数据，不调记忆删除。"""

    def test_删除会话不调用记忆删除(self):
        src = _read("petcore/chat/sessions.py")
        i = src.find("def _delete_session")
        assert i > 0, "找不到 _delete_session"
        # 取该函数体（到下一个 def 为止）
        rest = src[i:]
        m = re.search(r"\n    def ", rest[10:])
        body = rest[:m.start() + 10] if m else rest

        # 不该出现删除记忆的调用
        for bad in ("memory.remove", "memory.delete", "memory.clear",
                    "mem.remove", "mem.delete", "_mem_clear",
                    "MEMORY_PATH"):
            assert bad not in body, (
                "_delete_session 里出现了 %r —— 与「记忆独立于会话」的设计冲突"
                % bad)

    def test_删除会话会清理附件(self):
        """附件属于会话，该删（对照：记忆不删）。"""
        src = _read("petcore/chat/sessions.py")
        i = src.find("def _delete_session")
        rest = src[i:]
        m = re.search(r"\n    def ", rest[10:])
        body = rest[:m.start() + 10] if m else rest
        assert "delete_session_images" in body, "附件图片该随会话清理"


# ============================================================
# 2. 删除对话框必须告知「记忆会保留」
# ============================================================

class TestDeleteDialogWording:
    """用户必须能在删除前知道记忆不会跟着删。"""

    def _dialog_text(self):
        src = _read("petcore/chat/sessions.py")
        i = src.find("确定删除对话")
        assert i > 0, "找不到删除对话框文案"
        # 取接下来的一段（文案 + 参数）
        return src[i:i + 600]

    def test_文案提到记忆会保留(self):
        text = self._dialog_text()
        assert "记忆" in text, "删除对话框没提记忆"
        assert "保留" in text, "没说明记忆会保留"

    def test_文案说明记忆独立于对话(self):
        text = self._dialog_text()
        assert "独立" in text or "跨会话" in text, (
            "没解释「为什么记忆不跟着删」")

    def test_文案说明聊天记录会被删(self):
        text = self._dialog_text()
        assert "聊天记录" in text
        assert "不可恢复" in text or "删除" in text

    def test_文案指出清记忆的入口(self):
        text = self._dialog_text()
        assert "长期记忆" in text, "没告诉用户去哪里清记忆"


# ============================================================
# 3. 文案指向的入口真实存在
# ============================================================

class TestMemoryEntryExists:
    """文案说「聊天窗口设置 → 长期记忆…」，这个入口必须真的在。

    曾经的情况：settings.py 里有个 _MemoryGroup 类，
    但从未被使用（死代码）——文案若指向它会误导用户。
    """

    def test_聊天窗口有长期记忆菜单项(self):
        src = _read("petcore/chat/window.py") + "\n" + _read("petcore/chat/layout_ui.py")
        assert "长期记忆" in src, "聊天窗口没有「长期记忆」入口"
        assert "_open_memory" in src, "没有 _open_memory 方法"

    def test_没有残留的死代码MemoryGroup(self):
        """_MemoryGroup 定义了但没用，已删。防止有人又加回来。"""
        src = _read("petcore/settings/window.py")
        assert "_MemoryGroup" not in src, (
            "settings.py 里又出现了 _MemoryGroup —— 它从未被使用，"
            "会误导「记忆入口在设置页」")

    def test_记忆管理对话框存在(self):
        src = _read("petcore/chat/window.py") + "\n" + _read("petcore/chat/dialogs.py")
        assert "class MemoryDialog" in src, "记忆管理对话框不存在"


# ============================================================
# 4. 记忆是全局的（不是每会话一份）
# ============================================================

class TestMemoryIsGlobal:
    """memory.json 只有一个，不按会话分文件。"""

    def test_记忆路径是全局单文件(self):
        import petcore.consts as C
        assert C.MEMORY_PATH.endswith("memory.json")
        # 路径里不该出现会话 id 之类的占位
        assert "%s" not in C.MEMORY_PATH
        assert "{" not in C.MEMORY_PATH

    def test_记忆不按会话分目录(self):
        import petcore.consts as C
        # 在 data/memory/ 下，不是 data/chat/<sid>/ 之类
        assert "memory" in C.MEMORY_PATH.replace("\\", "/")
        assert "chat" not in C.MEMORY_PATH.replace("\\", "/")
