# -*- coding: utf-8 -*-
"""设置窗口通用 UI 控件工厂与折叠卡片助手（从 window.py 拆出）。

所有函数第一个参数 win 为 SettingsWindow 实例，保持与原方法 100% 相同
的视觉样式、对象名、信号行为与返回值。
"""
import logging
import re

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QComboBox, QDialog, QFrame, QHBoxLayout, QLabel, QPushButton, QScrollArea,
    QSlider, QVBoxLayout, QWidget,
)

from petcore.consts import FONT_SIZE, SPACE, TICK, log
from petcore.toggle_switch import SettingControlRow, SettingToggleRow, ValuePill


def make_page_container():
    """构建单个设置页的限宽滚动容器，返回 (page_widget, content_layout)。"""
    w = QWidget()
    lay = QVBoxLayout()
    lay.setContentsMargins(18, 12, 18, 20)
    lay.setSpacing(10)
    scroll = QScrollArea(w)
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(QFrame.Shape.NoFrame)
    inner = QWidget()
    inner.setObjectName("SettingsPageInner")
    inner.setMaximumWidth(820)
    inner.setLayout(lay)
    wrap = QWidget()
    wrap.setObjectName("SettingsPageInner")
    wlay = QHBoxLayout(wrap)
    wlay.setContentsMargins(0, 0, 0, 0)
    wlay.setSpacing(0)
    wlay.addWidget(inner, 1)
    wlay.addStretch(0)
    scroll.setWidget(wrap)
    outer = QVBoxLayout(w)
    outer.setContentsMargins(0, 0, 0, 0)
    outer.addWidget(scroll)
    return w, lay


def build_title(win, lay, text, desc=None):
    """页面标题区：清晰主标题 + 柔和副标题（超长说明保留右侧 i 图标）。"""
    t = win._theme()
    title_fg = t.get("fg", "#2c3040")
    sub_fg = t.get("sub", "#8a8f9c")
    hdr = QVBoxLayout()
    hdr.setContentsMargins(2, 0, 2, 4)
    hdr.setSpacing(4)

    row = QHBoxLayout()
    row.setContentsMargins(0, 0, 0, 0)
    row.setSpacing(SPACE[2])
    lab = QLabel(text)
    f = QFont()
    f.setPixelSize(FONT_SIZE["xl"])
    f.setBold(True)
    lab.setFont(f)
    lab.setStyleSheet("color:%s;" % title_fg)
    row.addWidget(lab)
    row.addStretch(1)

    long_desc = bool(desc and ("\n" in desc or len(desc) > 52))
    if long_desc:
        row.addWidget(win._info_btn(text, desc))
    hdr.addLayout(row)

    if desc:
        sub_text = desc.splitlines()[0].strip() if long_desc else desc.strip()
        if sub_text:
            sub_lab = QLabel(sub_text)
            sub_lab.setWordWrap(True)
            sub_lab.setStyleSheet(
                "color:%s;font-size:%dpx;" % (sub_fg, FONT_SIZE["xs"]))
            hdr.addWidget(sub_lab)
    lay.addLayout(hdr)


def expand_cards_for_search(win, text):
    """搜索设置关键词时，自动展开内部包含匹配文字的折叠卡片。"""
    kw = str(text or "").strip().lower()
    if not kw:
        return
    for hdr, box, set_open in getattr(win, "_collapsible_cards", ()):
        if box.isVisible():
            continue
        hit = kw in (hdr.text() or "").lower()
        if not hit:
            for child in (*box.findChildren(QLabel), *box.findChildren(QPushButton)):
                if kw in (child.text() or "").lower():
                    hit = True
                    break
        if hit:
            set_open(True, persist=False)


def build_card(win, lay, title="", collapsible=True, expanded=True, state_key=None):
    """WinUI 3 风格可折叠设置卡片：点击标题栏展开/收起，状态持久化到 ui_sections。"""
    box = QFrame()
    box.setObjectName("SettingsCard")
    clay = QVBoxLayout(box)
    clay.setContentsMargins(14, 10, 14, 10)
    clay.setSpacing(6)
    if title and collapsible:
        key = state_key or ("card:" + title)
        saved = (win.app.cfg.get("ui_sections") or {}).get(key) if hasattr(win.app, "cfg") else None
        state = [saved if isinstance(saved, bool) else bool(expanded)]
        hdr = QPushButton()
        hdr.setObjectName("SettingsCardHeader")
        hdr.setCursor(Qt.CursorShape.PointingHandCursor)
        hdr.setToolTip("点击展开 / 收起")

        def _set_open(val, persist=True):
            state[0] = bool(val)
            hdr.setText(("▾  " if state[0] else "▸  ") + title)
            box.setVisible(state[0])
            if persist and hasattr(win.app, "cfg"):
                try:
                    sec = win.app.cfg.setdefault("ui_sections", {})
                    if isinstance(sec, dict):
                        sec[key] = state[0]
                        if hasattr(win.app, "save_cfg"):
                            win.app.save_cfg()
                except Exception:
                    pass

        hdr.clicked.connect(lambda _=False: _set_open(not state[0], persist=True))
        _set_open(state[0], persist=False)
        cards = getattr(win, "_collapsible_cards", None)
        if cards is None:
            cards = []
            win._collapsible_cards = cards
        cards.append((hdr, box, _set_open))
        lay.addWidget(hdr)
    elif title:
        sec_lab = QLabel(title)
        sec_lab.setObjectName("SettingsSectionTitle")
        lay.addWidget(sec_lab)
    lay.addWidget(box)
    return clay


def add_setting_row(lay, row_w):
    """往布局添加标准设置行；相邻设置行间自动插入极浅细分隔线。"""
    if lay.count() > 0:
        prev_item = lay.itemAt(lay.count() - 1)
        prev_w = prev_item.widget() if prev_item is not None else None
        if isinstance(prev_w, SettingControlRow):
            sep = QFrame()
            sep.setObjectName("SettingRowSep")
            sep.setFrameShape(QFrame.Shape.HLine)
            lay.addWidget(sep)
    lay.addWidget(row_w)


def build_check(win, lay, label, checked, on_toggle, desc=None, note=None,
                indent=0, failure_message=None):
    """标准现代设置行：左名称+浅灰说明，右统一对齐滑动开关。"""
    row_w = SettingToggleRow(
        label, checked=bool(checked), desc=desc, note=note, indent=indent)
    cb = row_w.switch

    def changed(value):
        def restore():
            blocked = cb.blockSignals(True)
            cb.setChecked(not value)
            cb.blockSignals(blocked)
        win._run_setting(on_toggle, value, restore, failure_message)

    cb.toggled.connect(changed)
    add_setting_row(lay, row_w)
    return cb


def build_slider_row(win, lay, label, value, lo, hi, step, fmt, on_change, suffix=""):
    """一行：标签 + 滑块 + 数值框（双向同步）。

    step 为小数时（如弹性 0.05），QSlider 内部用整数刻度
    [0, (hi-lo)/step]，显示时再乘回 step —— 否则 0.05 会被
    QSlider 的 int 截成 0，滑条只能整档跳（0 或 1）。
    """
    row = QHBoxLayout()
    name = QLabel(label)
    name.setFixedWidth(96)
    row.addWidget(name)

    is_float_step = isinstance(step, float) and step < 1
    if is_float_step:
        scale = step
        s = QSlider(Qt.Orientation.Horizontal)
        s.setRange(0, int(round((hi - lo) / scale)))
        s.setSingleStep(1)
        s.setPageStep(5)
        s.setValue(int(round((float(value) - lo) / scale)))
    else:
        scale = 1.0
        s = QSlider(Qt.Orientation.Horizontal)
        s.setRange(int(lo), int(hi))
        s.setSingleStep(int(step))
        s.setPageStep(int(step) * 5)
        s.setValue(int(value))
    s.setMinimumWidth(220)
    row.addWidget(s, 1)
    box = ValuePill(
        value=float(value), lo=lo, hi=hi, step=step,
        decimals=(2 if is_float_step else 0), suffix=suffix)
    box.setFixedWidth(116)
    row.addWidget(box)
    lay.addLayout(row)

    def slider_to_val(iv):
        return lo + iv * scale if is_float_step else float(iv)

    def val_to_slider(v):
        return int(round((float(v) - lo) / scale)) if is_float_step else int(round(v))

    confirmed = [float(value)]
    win.__dict__.setdefault("_setting_sync", []).append(
        lambda: confirmed.__setitem__(0, box.value()))

    def restore():
        for control, old in ((s, val_to_slider(confirmed[0])), (box, confirmed[0])):
            blocked = control.blockSignals(True)
            control.setValue(old)
            control.blockSignals(blocked)

    def from_slider(iv):
        v = slider_to_val(iv)
        if abs(box.value() - v) > 1e-9:
            box.blockSignals(True)
            box.setValue(v)
            box.blockSignals(False)
        if win._run_setting(on_change, v, restore):
            confirmed[0] = box.value()

    def from_box(v):
        iv = val_to_slider(v)
        if s.value() != iv:
            s.blockSignals(True)
            s.setValue(iv)
            s.blockSignals(False)
        if win._run_setting(on_change, float(v), restore):
            confirmed[0] = box.value()

    s.valueChanged.connect(from_slider)
    box.valueChanged.connect(from_box)
    return s, box


def build_sep_line():
    """分组之间的水平分隔线（统一使用 SettingsSep 样式）。"""
    f = QFrame()
    f.setObjectName("SettingsSep")
    f.setFrameShape(QFrame.Shape.HLine)
    return f


def build_hint_label(win, text):
    """统一风格的灰色小字说明（P2-1：颜色/字号走主题与 Token）。"""
    w = QLabel(text)
    w.setWordWrap(True)
    t = win._theme()
    w.setStyleSheet(
        "color:%s;font-size:%dpx;margin-left:%dpx;"
        % (t.get("sub", "#8a8f9c"), FONT_SIZE["2xs"], SPACE[5] + SPACE[0.5]))
    return w


def build_sub_hint(win, text):
    """紧贴控件的单行小字：灰色、比控件标签小一号、无左缩进。

    放在 QFormLayout 的字段列，与上方控件留小间距（由行距控制）。
    P2-1：颜色/字号走主题与 Token。

    宽度：QFormLayout 的字段列宽度受同行控件约束——同一行的控件窄
    （如下拉框只有 120px），提示就会被挤成两三行、右边留一大片空白。
    用 add_hint() 添加可让它跨两列（占满整行宽度）。
    """
    w = QLabel(text)
    w.setWordWrap(True)
    t = win._theme()
    w.setStyleSheet("color:%s;font-size:%dpx;"
                    % (t.get("sub", "#8a8f9c"), FONT_SIZE["2xs"]))
    w.setContentsMargins(0, 0, 0, 0)
    return w


def add_hint(win, form, text):
    """把说明文字加进表单并**跨两列**（占满整行，不会被窄控件挤成多行）。"""
    w = build_sub_hint(win, text)
    try:
        form.addRow(w)
        # 跨列：QFormLayout.addRow(单控件) 会占满整行
    except Exception:
        form.addRow("", w)
    return w


def build_tokens_field(value, lo, hi, step, on_change, suffix="tokens"):
    """滑块 + 数字框 + 单位，装进一个 QWidget（供 QFormLayout 用）。

    返回 (容器 widget, 滑块, 数字框)。
    """
    w = QWidget()
    h = QHBoxLayout(w)
    h.setContentsMargins(0, 0, 0, 0)
    h.setSpacing(6)

    s = QSlider(Qt.Orientation.Horizontal)
    s.setRange(lo, hi)
    s.setSingleStep(step)
    s.setPageStep(step * 5)
    s.setValue(int(value))
    s.setMinimumWidth(200)
    h.addWidget(s, 1)

    box = ValuePill(
        value=float(value), lo=lo, hi=hi, step=step,
        decimals=0, suffix=suffix)
    box.setFixedWidth(116)
    h.addWidget(box)

    def from_slider(v):
        if abs(box.value() - v) > 1e-9:
            box.blockSignals(True)
            box.setValue(float(v))
            box.blockSignals(False)
        on_change(float(v))

    def from_box(v):
        iv = int(round(v))
        if s.value() != iv:
            s.blockSignals(True)
            s.setValue(iv)
            s.blockSignals(False)
        on_change(float(v))

    s.valueChanged.connect(from_slider)
    box.valueChanged.connect(from_box)
    return w, s, box


def build_combo_row(win, lay, label, items, current, on_change, desc=None):
    cb = QComboBox()
    cb.setFixedWidth(200)
    for text, value in items:
        cb.addItem(text, value)
    for i in range(cb.count()):
        if cb.itemData(i) == current:
            cb.setCurrentIndex(i)
            break
    confirmed = [cb.currentIndex()]
    win.__dict__.setdefault("_setting_sync", []).append(
        lambda: confirmed.__setitem__(0, cb.currentIndex()))

    def changed(_index):
        def restore():
            blocked = cb.blockSignals(True)
            cb.setCurrentIndex(confirmed[0])
            cb.blockSignals(blocked)
        if win._run_setting(on_change, cb.currentData(), restore):
            confirmed[0] = cb.currentIndex()

    cb.currentIndexChanged.connect(changed)
    row_w = SettingControlRow(label, control=cb, desc=desc)
    add_setting_row(lay, row_w)
    return cb


def save_section_state(win, name, expanded):
    """把区块展开状态写进配置（只影响显示）。"""
    try:
        sec = win.app.cfg.get("ui_sections")
        if not isinstance(sec, dict):
            sec = {}
        sec[str(name)] = bool(expanded)
        win.app.cfg["ui_sections"] = sec
        win.app.save_cfg()
    except Exception as ex:
        log("保存区块状态失败: %s" % ex, logging.WARNING)


def version_tuple(v):
    """'v1.2.0' → (1, 2, 0)；无法解析返回 ()。"""
    try:
        s = (v or "").strip().lstrip("vV")
        parts = [int(x) for x in re.findall(r"\d+", s)[:4]]
        return tuple(parts)
    except Exception:
        return ()


def pro_time_state(start, end):
    """判断时间段状态：('cross', '次日') / ('equal', '时间相同') / ('ok', '')。

    检测逻辑（proactive.in_work_session）已支持跨夜：a > b 时按
    「cur >= a or cur < b」判定。所以这里只做提示，不改逻辑。
    """
    def _min(t):
        m = re.match(r"^(\d{1,2}):(\d{2})$", (t or "").strip())
        if not m:
            return -1
        hh, mm = int(m.group(1)), int(m.group(2))
        if hh > 23 or mm > 59:
            return -1
        return hh * 60 + mm
    a, b = _min(start), _min(end)
    if a < 0 or b < 0:
        return "ok", ""
    if a == b:
        return "equal", "时间相同"
    if a > b:
        return "cross", "次日"
    return "ok", ""


def poll_voice_timer(win, ev):
    """轮询语音服务启动/重启结果（SettingsWindow.timerEvent 实现）。"""
    res = getattr(win, "_voice_srv_result", None)
    if res is not None:
        win.killTimer(win._voice_srv_poll)
        win._voice_srv_result = None
        btn = getattr(win, "_voice_start_btn", None)
        if btn is not None:
            btn.setEnabled(True)
        rbtn = getattr(win, "_voice_restart_btn", None)
        if rbtn is not None:
            rbtn.setEnabled(True)
        if res.get("ok"):
            # 启动/重启成功：配置已生效，清掉「需重启」标记
            win._voice_restart_needed = False
            win._voice_loaded_name = ""
            win._voice_status.setText(
                "✓ %s——现在可以点「测试语音」了" % res.get("msg"))
            # 拉一次服务端实际加载的音色，回填状态行
            try:
                win._refresh_voice_loaded()
            except Exception:
                pass
            # 稍等再刷状态（等 /health 有返回）
            try:
                from PySide6.QtCore import QTimer as _QT
                _QT.singleShot(2500, win._refresh_voice_status)
            except Exception:
                pass
        else:
            win._voice_status.setText("✗ %s" % res.get("msg"))
    QDialog.timerEvent(win, ev)


def on_pro_test_done(win, seq, text, err, dt, preview, welcome, real):
    """主动搭话测试结果回到主线程后的展示与真实弹气泡。"""
    if seq != getattr(win, "_pro_test_seq", 0):
        return
    win._pro_testing = False
    win._pro_test_btn.setEnabled(True)
    win._pro_test_welcome_btn.setEnabled(True)
    win._pro_test_cancel_btn.hide()

    if err:
        win._pro_set_test_out(
            "✗ 调用失败（%.1fs）：%s\n\n【发送内容】\n%s" % (dt, err, preview),
            "#c0392b")
        return
    line = ""
    try:
        from petcore.proactive import engine as _P
        line = _P.clean_reply(text)
    except Exception:
        line = (text or "").strip()
    if not line:
        win._pro_set_test_out(
            "模型返回 [SKIP]（表示这次没什么值得说的，实际运行时会静默）\n"
            "耗时 %.1fs\n\n【原始返回】\n%s\n\n【发送内容】\n%s"
            % (dt, (text or "（空）")[:200], preview),
            "#d08a00")
        return
    win._pro_set_test_out(
        "✓ %.1fs\n\n【宠物会说】\n%s\n\n【发送内容】\n%s"
        % (dt, line, preview), "#1a7f37")
    # 真实弹气泡（走测试专用路径，不计入每日次数、不写搭话记忆）
    if real:
        try:
            pet = win.app.main_pet
            if pet is not None:
                pet.say(line)
                # 与正式主动搭话一致：8 秒
                pet.bubble_until = pet.t * TICK / 1000.0 + 8.0
                pet.update()
        except Exception:
            pass
        # 同步写进聊天（与正式搭话一致）
        try:
            label = "[主动打招呼]" if welcome else "[主动搭话]"
            pairs = [("user", label), ("assistant", line)]
            cw = win.app.chat_window
            if cw is not None:
                for role, content in pairs:
                    cw.append_external(role, content)
            else:
                win.app._append_pairs_to_chat_file(pairs)
        except Exception:
            pass
