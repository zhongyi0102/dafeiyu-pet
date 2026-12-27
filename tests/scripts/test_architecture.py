# -*- coding: utf-8 -*-
"""test_architecture.py — 架构红线断言（结构纪律的机器化）。

参考 MerZlin/dsh-pet-indesktop 的 tests/test_architecture.py 思路：
把「靠人记住」的结构约定变成机器可校验的断言，红了就是架构倒退。

三条红线：
  1. 纯逻辑层不依赖 Qt
     physics.py / lyrics.py / weather_cn.py 必须能在没有 Qt 的环境下
     被 import（它们是纯算法，被 UI 层调用，不该反向依赖）。

  2. 单函数行数预算
     超过 BUDGET_FUNC 行的函数会让维护成本陡增（读完要滚好几屏）。
     预算只许降不许涨——要涨必须在提交里说明理由并同步上调本文件。

  3. 文件行数预算
     超过 BUDGET_FILE 行的模块该拆了。同理只许降不许涨。

运行：
    .venv\\Scripts\\python.exe test_architecture.py

为什么不用 pytest：本项目 4 个回归测试都是自写 assert + 直接跑，
保持一致（后续引入 pytest 时可平滑迁移成 test_ 函数）。
"""
import ast
import io
import os
import sys

BASE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if BASE not in sys.path:
    sys.path.insert(0, BASE)

# 不参与架构检查的目录（第三方/数据/素材/一次性脚本）
SKIP_DIRS = {
    ".venv", ".ocr-venv", "__pycache__", "backup", "build", "dist",
    ".git", "voice-server", "ocr_data", "chat_images", "sprites", "data",
    "tools/asset-tools",
}

# 纯开发脚本（不进产品运行路径）：预算检查对它们没意义，
# 它们是一次性工具，拆开反而增加维护负担。
SKIP_FILES = {
    "tools/make_frames.py",
    "tools/anim_audit.py",
    "tools/audit_all.py",
    "tools/convert_all.py",
    "tools/make_cover.py",
    "tools/make_gpu_package.py",
    "tools/rvc_cover.py",
    "tools/rvc_convert_cli.py",
    "tools/migrate_data_dirs.py",
}

# ---- 预算（只许降不许涨；涨了必须在提交里说明）----
# 单函数行数预算。历史上最大的几个已拆分到 100 以下，
# 剩余超预算的都是「纯数据/字符串清单」（QSS 模板、字段校验清单），
# 拆开只会增加跳转成本，故给它们单独的豁免清单而不是硬拆。
BUDGET_FUNC = 100

# 文件行数预算。现有 15 个文件超 1000 行，逐批拆分中；
# 先按当前实测设预算，拆分后应同步下调。
BUDGET_FILE = 1500

# ---- 豁免清单（写明原因，不许默默放行）----
# 单函数豁免：行数来自「数据量」而非「职责混杂」。
FUNC_EXEMPT = {
    # 302 行全是 QSS 规则字符串。拆成多个函数后改一个颜色要跳好几处，
    # 反而更难对照。属「数据」不是「逻辑」。
    ("petcore/chat/qss.py", "chat_qss"): 320,
    # 默认配置字段清单（纯数据字典）。
    ("petcore/config/defaults.py", "default_config"): 140,
    # 提醒扩展字段的校验清单（逐字段 if，线性结构）。
    ("petcore/config/fields.py", "_merge_remind_extras"): 140,
    # 聊天参数迁移的字段清单（同上）。
    ("petcore/config/validate.py", "_migrate_chat_params"): 140,
    # 模型能力判定表（纯映射数据 + 少量判断）。
    ("petcore/vision/core.py", "model_caps"): 120,
    # 物理积分主循环：顺序敏感，拆开会把中间量暴露成参数，
    # 反而容易在重构中改变数值行为。有 45 个物理回归用例兜底。
    ("petcore/pet/physics.py", "step_body"): 130,
    # 看屏编排：已按阶段调用子函数，主函数是流程串联。
    ("petcore/vision/screen_vision.py", "analyze_screen"): 130,
    # FastAPI 流式端点：解析请求 → 逐片合成 → yield。
    # 中间量（payload/ref 参数）拆出去要跨函数传 6-7 个参数，
    # 反而更难读；属「一个 HTTP 端点一个函数」的合理粒度。
    ("tools/gptsovits_server.py", "tts_stream"): 110,
}

# 文件豁免：正在拆分中的大文件，预算按实测设定，拆完应下调。
FILE_EXEMPT = {
    "petcore/chat/window.py": 1050,
    "petcore/consts.py": 1100,
    "petcore/pet/window.py": 950,
    "petcore/settings/window.py": 700,
}

# 纯逻辑层：必须不依赖 Qt，且能被单独 import
PURE_LOGIC = [
    "petcore/pet/physics.py", "petcore/island/lyrics.py",
    "weather_cn.py", "petcore/data_loader.py", "petcore/settings/schema.py",
    "petcore/chat/agent_brain.py",
    "petcore/chat/prompt_builder.py", "petcore/todo/form_rules.py",
    "petcore/todo/reminder_policy.py", "petcore/voice/expressive.py",
]

# Qt 相关的 import 特征（用于红线 1）
QT_MARKERS = ("PySide6", "PyQt5", "PyQt6")


def _parse_or_none(src):
    """解析源码。失败返回 None 并打印原因。

    注意：这里**不能静默吞掉语法错误**——一旦某个文件解析失败，
    依赖它的红线就等于失效（曾经的坑：文件被加了 BOM 导致 ast 失败，
    红线 1 静默跳过，检查显示全绿但实际没检查）。
    """
    try:
        return ast.parse(src)
    except SyntaxError as ex:
        print("[WARN] 解析失败（该文件的红线检查被跳过）: %s" % ex)
        return None


def _iter_py():
    """遍历参与检查的 .py 文件（跳过 SKIP_DIRS / SKIP_FILES）。"""
    for root, dirs, names in os.walk(BASE):
        rel_root = os.path.relpath(root, BASE).replace(os.sep, "/")
        # 目录剪枝
        dirs[:] = [
            d for d in dirs
            if d not in {s for s in SKIP_DIRS if "/" not in s}
            and ("%s/%s" % (rel_root, d)).lstrip("./") not in SKIP_DIRS
            and d != "__pycache__"
        ]
        for n in sorted(names):
            if not n.endswith(".py") or n.startswith("_"):
                continue
            full = os.path.join(root, n)
            rel = os.path.relpath(full, BASE).replace(os.sep, "/")
            if rel in SKIP_DIRS or rel in SKIP_FILES:
                continue
            yield full, rel


def _read_lines(path):
    return io.open(path, "r", encoding="utf-8", errors="replace").read().split("\n")


def _iter_funcs(path):
    """产出 (函数名, 起始行号 1-based, 行数)。

    用 ast 而不是正则：能正确处理装饰器、嵌套 def、
    以及跨多行的函数签名。
    """
    src = io.open(path, "r", encoding="utf-8", errors="replace").read()
    tree = _parse_or_none(src)
    if tree is None:
        return
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        start = node.lineno
        # decorator 行也算在函数里（拆行数时它们一起走）
        if getattr(node, "decorator_list", None):
            start = min(d.lineno for d in node.decorator_list)
        end = getattr(node, "end_lineno", None)
        if end is None:
            continue
        yield node.name, start, end - start + 1


def check_no_qt_in_pure_logic():
    """红线 1：纯逻辑层不依赖 Qt。返回违规列表。

    解析失败也算违规——否则文件一旦语法坏掉，这条红线就静默失效。
    """
    bad = []
    for rel in PURE_LOGIC:
        full = os.path.join(BASE, rel)
        if not os.path.isfile(full):
            bad.append("%s 不存在（PURE_LOGIC 清单需同步更新）" % rel)
            continue
        src = io.open(full, "r", encoding="utf-8", errors="replace").read()
        tree = _parse_or_none(src)
        if tree is None:
            bad.append("%s 解析失败，无法校验 Qt 依赖" % rel)
            continue
        for node in ast.walk(tree):
            names = []
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom):
                names = [node.module or ""]
            for nm in names:
                if any(nm.startswith(q) for q in QT_MARKERS):
                    bad.append("%s:%d 导入了 %s" % (rel, node.lineno, nm))
    return bad


def check_func_budget():
    """红线 2：单函数行数。返回违规列表。"""
    bad = []
    for full, rel in _iter_py():
        for name, at, n in _iter_funcs(full):
            limit = FUNC_EXEMPT.get((rel, name), BUDGET_FUNC)
            if n > limit:
                bad.append("%s:%d %s() 有 %d 行（预算 %d）"
                           % (rel, at, name, n, limit))
    return bad


def check_file_budget():
    """红线 3：文件行数。返回违规列表。"""
    bad = []
    for full, rel in _iter_py():
        n = len(_read_lines(full))
        limit = FILE_EXEMPT.get(rel, BUDGET_FILE)
        if n > limit:
            bad.append("%s 有 %d 行（预算 %d）" % (rel, n, limit))
    return bad


# 需做真实运行态符号审计的拆分/通配导入模块（防止 import * 掩盖漏导入）
SYMBOL_AUDIT_MODULES = (
    "petcore.chat.window", "petcore.chat.dialogs", "petcore.chat.widgets",
    "petcore.chat.layout_ui", "petcore.chat.scroll_theme",
    "petcore.chat.message_view", "petcore.chat.model_picker",
    "petcore.pet.window", "petcore.pet.renderer", "petcore.pet.frame_turn",
    "petcore.app.avoid_monitor", "petcore.app.social_coordinator", "petcore.todo.remind_bubble",
    "petcore.settings.window", "petcore.settings.widgets", "petcore.settings.core_pages",
    "petcore.settings.reminder", "petcore.settings.ocr_island", "petcore.settings.voice",
    "petcore.island.widget", "petcore.island.todo_table", "petcore.island.controller",
    "petcore.settings.vision", "petcore.settings.vision_test",
    "petcore.todo.manager", "petcore.todo.form",
    "petcore.todo.app_reminders", "petcore.todo.app_reminder_delivery",
)
# 允许的防御性 globals() / 条件探测符号
_SYMBOL_AUDIT_ALLOW = frozenset(("theme_qss",))


def _collect_fn_locals(node):
    locs = set()
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
        for a in node.args.posonlyargs + node.args.args + node.args.kwonlyargs:
            locs.add(a.arg)
        if node.args.vararg:
            locs.add(node.args.vararg.arg)
        if node.args.kwarg:
            locs.add(node.args.kwarg.arg)
    for ch in ast.walk(node):
        if ch is not node and isinstance(ch, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            locs.add(ch.name)
        elif isinstance(ch, ast.Name) and isinstance(ch.ctx, ast.Store):
            locs.add(ch.id)
        elif isinstance(ch, ast.ExceptHandler) and ch.name:
            locs.add(ch.name)
        elif isinstance(ch, ast.alias):
            locs.add(ch.asname or ch.name.split(".")[0])
        elif isinstance(ch, ast.comprehension):
            for t in ast.walk(ch.target):
                if isinstance(t, ast.Name):
                    locs.add(t.id)
    return locs


def check_runtime_symbols():
    """红线 4：核心/拆分模块真实运行态无漏导入符号（弥补 import * 下 ruff F821 盲区）。"""
    import builtins
    import importlib

    bad = []
    base_names = set(dir(builtins)) | _SYMBOL_AUDIT_ALLOW
    for mname in SYMBOL_AUDIT_MODULES:
        try:
            mod = importlib.import_module(mname)
        except Exception as ex:
            bad.append("%s 导入失败: %s" % (mname, ex))
            continue
        tree = _parse_or_none(open(mod.__file__, encoding="utf-8").read())
        if tree is None:
            continue
        scopes = [base_names | set(vars(mod).keys())]
        missing = []

        class _V(ast.NodeVisitor):
            def visit_FunctionDef(self, n):
                scopes.append(_collect_fn_locals(n))
                self.generic_visit(n)
                scopes.pop()
            visit_AsyncFunctionDef = visit_FunctionDef
            visit_Lambda = visit_FunctionDef
            def visit_Name(self, n):
                if isinstance(n.ctx, ast.Load) and not any(n.id in s for s in scopes):
                    missing.append((n.lineno, n.id))

        _V().visit(tree)
        for ln, nm in missing:
            bad.append("%s:%d 未定义符号 %s" % (mname, ln, nm))
    return bad


def check_exempt_entries_valid():
    """豁免清单本身要有效：条目指向的函数/文件必须还存在。

    防止「函数改名了但豁免没删」——那样预算会悄悄放宽。
    """
    bad = []
    for (rel, name), _limit in FUNC_EXEMPT.items():
        full = os.path.join(BASE, rel)
        if not os.path.isfile(full):
            bad.append("FUNC_EXEMPT 里的 %s 不存在" % rel)
            continue
        found = any(n == name for n, _at, _ln in _iter_funcs(full))
        if not found:
            bad.append("FUNC_EXEMPT 里的 %s:%s() 找不到（函数改名或删了？）"
                       % (rel, name))
    for rel in FILE_EXEMPT:
        if not os.path.isfile(os.path.join(BASE, rel)):
            bad.append("FILE_EXEMPT 里的 %s 不存在" % rel)
    return bad


# 文件体积棘轮（M1-2 守卫）：新业务文件一律 <= 25 KB；存量超大文件只许减、不许涨。
BUDGET_NEW_FILE_BYTES = 25 * 1024
FROZEN_MIXINS = frozenset({
    "petcore/vision/capture_mixin.py",
    "petcore/vision/config_mixin.py",
    "petcore/vision/look_mixin.py",
    "petcore/vision/reply_mixin.py",
    "petcore/vision/tools_mixin.py",
})
FILE_SIZE_RATCHET = {
    "petcore/consts.py": 43 * 1024,
    "petcore/pet/window.py": 38 * 1024,
    "petcore/settings/chat.py": 27 * 1024,
    "petcore/app/controls.py": 22 * 1024,
    "petcore/settings/vision.py": 43 * 1024,
    "petcore/settings/proactive.py": 38 * 1024,
    "桌宠.py": 56 * 1024,
    "petcore/chat/window.py": 42 * 1024,
    "petcore/island/widget.py": 29 * 1024,
    "petcore/voice/tts.py": 54 * 1024,
    "petcore/todo/form.py": 33 * 1024,
    "petcore/pet/interactions.py": 32 * 1024,
    "petcore/proactive/engine.py": 47 * 1024,
    "petcore/settings/window.py": 28 * 1024,
    "petcore/proactive/app_proactive.py": 42 * 1024,
    "petcore/chat/widgets.py": 40 * 1024,
    "petcore/persona_lines.py": 33 * 1024,
    "petcore/chat/sessions.py": 38 * 1024,
    "petcore/settings/voice.py": 37 * 1024,
    "petcore/chat/voice_card.py": 36 * 1024,
    "petcore/island/controller.py": 35 * 1024,
    "petcore/memory/store.py": 35 * 1024,
    "petcore/todo/manager.py": 35 * 1024,
    "petcore/settings/vision_test.py": 34 * 1024,
    "petcore/chat/audio.py": 33 * 1024,
    "petcore/vision/screen_vision.py": 32 * 1024,
    "petcore/voice/cover.py": 30 * 1024,
    "petcore/vision/ocr_service.py": 30 * 1024,
    "petcore/todo/event_editor.py": 30 * 1024,
    "petcore/todo/remind_bubble.py": 30 * 1024,
    "petcore/chat/attachments.py": 28 * 1024,
    "petcore/island/screen_avoid.py": 28 * 1024,
    "petcore/vision/look_mixin.py": 28 * 1024,
}


def check_frozen_mixins():
    """红线 5：禁止新增 *_mixin.py（新能力一律用独立服务类或组件组合注入）。"""
    bad = []
    for _full, rel in _iter_py():
        if rel.endswith("_mixin.py") and rel not in FROZEN_MIXINS:
            bad.append("%s 不在存量白名单内（禁止新增 Mixin，请用组合组件）" % rel)
    return bad


def check_file_size_ratchet():
    """红线 6：业务文件体积棘轮（新文件 <= 25 KB，存量白名单只许减不许反弹；按 LF 归一化字节计数避免 CRLF 跨机漂移）。"""
    bad = []
    for full, rel in _iter_py():
        if rel.startswith("tests/") or rel.startswith("tools/"):
            continue
        with open(full, "rb") as _f:
            sz = len(_f.read().replace(b"\r\n", b"\n"))
        limit = FILE_SIZE_RATCHET.get(rel, BUDGET_NEW_FILE_BYTES)
        if sz > limit:
            bad.append("%s 体积 %.1f KB（上限 %.1f KB）" % (rel, sz / 1024.0, limit / 1024.0))
    return bad


# 底层领域子包：严禁反向导入 Qt 或上层 UI/应用编排模块
LAYERED_PURE_PACKAGES = (
    "petcore/config", "petcore/events", "petcore/memory", "petcore/todo",
    "petcore/vision", "petcore/proactive", "petcore/voice",
    "petcore/dialogue", "petcore/life",
)
_LAYERED_QT_EXEMPT = frozenset({
    # QThread 后台提取线程包装器，仅使用 PySide6.QtCore，仍严禁反向依赖上层 UI/应用模块
    "petcore/memory/extract.py",
    # todo 子包中的 UI 视图层（其余 10 个纯模型/调度/策略文件严格零 Qt）
    "petcore/todo/render.py",
    "petcore/todo/form.py",
    "petcore/todo/form_sections.py",
    "petcore/todo/manager.py",
    "petcore/todo/event_editor.py",
    "petcore/todo/remind_bubble.py",
    # vision 子包中的 UI 浮层/服务层（其余 14 个纯算法/OCR布局/去重文件严格零 Qt）
    "petcore/vision/ocr_overlay.py",
    "petcore/vision/ocr_service.py",
    "petcore/vision/region_select.py",
    "petcore/vision/tools_mixin.py",
    "petcore/vision/call_screen.py",
    "petcore/vision/screen_hud.py",
    # voice 子包中仅 tts.py 延迟导入 QtMultimedia 播音频（仍禁反向依赖上层 UI）
    "petcore/voice/tts.py",
})
_FORBIDDEN_UPPER_PREFIXES = (
    "petcore.settings", "petcore.app_", "petcore.app",
    "petcore.pet_window", "petcore.pet.window",
    "petcore.chat", "petcore.island.widget", "petcore.island.controller",
)


def check_layered_dependencies():
    """红线 7：底层领域子包不得反向依赖 Qt 或上层 UI/编排模块。"""
    bad = []
    for full, rel in _iter_py():
        if not any(rel.startswith(pkg + "/") for pkg in LAYERED_PURE_PACKAGES):
            continue
        src = io.open(full, "r", encoding="utf-8", errors="replace").read()
        tree = _parse_or_none(src)
        if tree is None:
            bad.append("%s 解析失败，无法校验依赖方向" % rel)
            continue
        prefixes = _FORBIDDEN_UPPER_PREFIXES + (
            () if rel in _LAYERED_QT_EXEMPT else QT_MARKERS
        )
        for node in ast.walk(tree):
            names = []
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom):
                names = [node.module or ""]
            for nm in names:
                if any(nm == p or nm.startswith(p + ".") or (p.endswith("_") and nm.startswith(p))
                       for p in prefixes):
                    bad.append("%s:%d 违规反向导入 %s" % (rel, node.lineno, nm))
    return bad


def check_no_wildcard_or_globals_runtime():
    """红线 8：入口禁止通配导入（import *）与任意 globals() 注入（防 AnnAssign/别名绕过）。"""
    bad = []
    path = os.path.join(BASE, "桌宠.py")
    src = io.open(path, "r", encoding="utf-8", errors="replace").read()
    tree = _parse_or_none(src)
    if tree is None:
        return ["桌宠.py 解析失败"]
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            for a in node.names:
                if a.name == "*":
                    bad.append("桌宠.py:%d 禁止通配导入 from %s import *" % (node.lineno, node.module or ""))
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "globals":
            bad.append("桌宠.py:%d 禁止调用 globals() 注入运行时" % node.lineno)
    return bad


def main():
    checks = [
        ("红线1 纯逻辑层不依赖 Qt", check_no_qt_in_pure_logic),
        ("红线2 单函数行数预算", check_func_budget),
        ("红线3 文件行数预算", check_file_budget),
        ("红线4 拆分模块运行态符号完整", check_runtime_symbols),
        ("红线5 禁止新增 Mixin 文件", check_frozen_mixins),
        ("红线6 业务文件体积棘轮(<=25KB)", check_file_size_ratchet),
        ("红线7 底层领域子包依赖方向", check_layered_dependencies),
        ("红线8 入口禁止通配导入与 globals 注入", check_no_wildcard_or_globals_runtime),
        ("附加 豁免清单有效性", check_exempt_entries_valid),
    ]
    failed = 0
    for title, fn in checks:
        try:
            bad = fn()
        except Exception as ex:
            print("[ERROR] %s 执行失败: %s: %s" % (title, type(ex).__name__, ex))
            failed += 1
            continue
        if bad:
            print("[FAIL] %s（%d 项）" % (title, len(bad)))
            for b in bad:
                print("       " + b)
            failed += 1
        else:
            print("[ OK ] %s" % title)

    print()
    total = len(checks)
    print("RESULT: %d / %d" % (total - failed, total))
    print("FAILED: " + ("none" if failed == 0 else "%d 项" % failed))
    if failed:
        print()
        print("说明：预算只许降不许涨。确实该涨时，")
        print("      1) 在提交信息里写清理由与实测数据；")
        print("      2) 同步上调本文件里的 BUDGET_* 或豁免清单；")
        print("      3) 不许靠删检查放行。")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
