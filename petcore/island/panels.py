# -*- coding: utf-8 -*-
"""panels.py — 灵动岛展开页子视图卡片构造（待办 / 健康 / 天气 / 蓝牙 / 音乐，从 island/widget.py 拆出）。"""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QPushButton, QLabel,
    QTabWidget, QFrame, QScrollArea, QLayout, QSizePolicy, QStackedWidget,
)
from petcore import ui_style
from petcore.consts import APP_DIR
from petcore.bluetooth_service import MAX_DEVICES
from petcore.island.todo_table import IslandTodoTable
from petcore.island import overview_card, seg_bar

def _build_header(self, root):
    """顶部按钮：点击展开/收起，长按后沿边拖动；右侧为折叠态极简播控区。"""
    self.header_row = QWidget()
    header_layout = QHBoxLayout(self.header_row)
    header_layout.setContentsMargins(0, 0, 0, 0)
    header_layout.setSpacing(4)
    self.header = QPushButton("大肥鱼 · 提醒与日常")
    self.header.setObjectName("IslandHeader")
    self.header.setFixedHeight(44)
    self.header.setAccessibleName("展开或收起大肥鱼灵动岛")
    self.header.clicked.connect(self.toggle)
    self.header.installEventFilter(self)
    header_layout.addWidget(self.header, 1)

    self.capsule_controls = QWidget(self.header_row)
    ctrl_layout = QHBoxLayout(self.capsule_controls)
    ctrl_layout.setContentsMargins(0, 0, 0, 0)
    ctrl_layout.setSpacing(4)
    btn_qss = "QPushButton { padding: 0; border-radius: 12px; font-size: 11px; }"
    self.capsule_pause_btn = QPushButton("⏸", self.capsule_controls)
    self.capsule_pause_btn.setObjectName("IslandCapsuleCtrl")
    self.capsule_pause_btn.setFixedSize(24, 24)
    self.capsule_pause_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    self.capsule_pause_btn.setToolTip("暂停播放")
    self.capsule_pause_btn.setAccessibleName("暂停或继续播放 Folia 音乐")
    self.capsule_pause_btn.setStyleSheet(btn_qss)
    self.capsule_pause_btn.clicked.connect(lambda: self.owner.on_capsule_control("pause_toggle"))
    self.capsule_next_btn = QPushButton("⏭", self.capsule_controls)
    self.capsule_next_btn.setObjectName("IslandCapsuleCtrl")
    self.capsule_next_btn.setFixedSize(24, 24)
    self.capsule_next_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    self.capsule_next_btn.setToolTip("下一首")
    self.capsule_next_btn.setAccessibleName("切到下一首 Folia 音乐")
    self.capsule_next_btn.setStyleSheet(btn_qss)
    self.capsule_next_btn.clicked.connect(lambda: self.owner.on_capsule_control("next"))
    ctrl_layout.addWidget(self.capsule_pause_btn)
    ctrl_layout.addWidget(self.capsule_next_btn)
    self.capsule_controls.hide()
    header_layout.addWidget(self.capsule_controls, 0, Qt.AlignmentFlag.AlignVCenter)

    self.expanded_bar = seg_bar.build_expanded_bar(self)
    self.expanded_bar.hide()
    header_layout.addWidget(self.expanded_bar, 1)

    self.installEventFilter(self)
    root.addWidget(self.header_row)

def _build_body(self, root):
    """提醒卡 + 4 分段页面容器（概览 / 日常 / 音乐 / 状态）。"""
    self.body = QWidget()
    self.body.setMinimumWidth(0)
    content = QVBoxLayout(self.body)
    content.setSizeConstraint(QLayout.SizeConstraint.SetMinimumSize)
    content.setContentsMargins(0, 0, 0, 0)
    content.setSpacing(4)
    content.setAlignment(Qt.AlignmentFlag.AlignTop)
    self._build_alert(content)
    self.tabs = QTabWidget()
    self.tabs.setStyleSheet("QStackedWidget { background: transparent; }")
    self.tabs.setMinimumWidth(0)
    self.tabs.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Ignored)
    self.tabs.tabBar().hide()
    self.tabs.setDocumentMode(True)
    content.addWidget(self.tabs)
    overview_card.build_overview_page(self)
    _build_daily_page(self)
    _build_music_page(self)
    _build_status_page(self)
    self.tabs.currentChanged.connect(self._on_tab_changed)


def _add_card(layout):
    """圆角子卡片容器：统一三层色阶中的 card 面 + card_border 细描边。"""
    card = QFrame()
    card.setObjectName("IslandCard")
    card.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
    body = QVBoxLayout(card)
    body.setContentsMargins(12, 10, 12, 10)
    body.setSpacing(6)
    layout.addWidget(card)
    return card, body


def _build_daily_page(self):
    """「日常」页：上下两张圆角子卡片（待办区 + 健康区）。"""
    self.daily_page, layout = self.page("日常")
    layout.setContentsMargins(0, 2, 0, 2)
    layout.setSpacing(8)
    self.todo_card, todo_layout = _add_card(layout)
    _build_todo_section(self, todo_layout)
    self.health_card, health_layout = _add_card(layout)
    _build_health_section(self, health_layout)
    # 旧页面属性保持兼容 controller.py 的 currentWidget 判定
    self.todo_page = self.daily_page
    self.health_page = self.daily_page

def _build_alert(self, content):
    """提醒卡：标题 + 可滚动正文 + 知道了/稍后再提醒。"""
    owner = self.owner
    self.alert = QFrame()
    self.alert.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum)
    alert_layout = QVBoxLayout(self.alert)
    alert_layout.setContentsMargins(0, 0, 0, 8)
    self.alert_title = QLabel()
    self.alert_title.setTextFormat(Qt.TextFormat.PlainText)
    self.alert_title.setProperty("islandTone", "accent")
    self.alert_title.setProperty("islandEmphasis", True)
    self.alert_text = QLabel()
    self.alert_text.setTextFormat(Qt.TextFormat.PlainText)
    self.alert_text.setWordWrap(True)
    self.alert_text.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
    self.alert_scroll = QScrollArea()
    self.alert_scroll.setFrameShape(QFrame.Shape.NoFrame)
    self.alert_scroll.setWidgetResizable(False)
    self.alert_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    self.alert_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
    self.alert_scroll.setStyleSheet(ui_style.SCROLL_FLAT)
    self.alert_scroll.setAccessibleName("提醒正文，可滚动阅读完整内容")
    self.alert_scroll.setWidget(self.alert_text)
    self.alert_scroll.viewport().setAutoFillBackground(False)
    alert_layout.addWidget(self.alert_title)
    alert_layout.addWidget(self.alert_scroll)
    buttons = QHBoxLayout()
    self.know = self.button("知道了", lambda: owner.respond("know"), buttons)
    self.later = self.button("稍后再提醒", lambda: owner.respond("snooze"), buttons)
    alert_layout.addLayout(buttons)
    content.addWidget(self.alert)
    self.alert.hide()

def _build_todo_section(self, layout):
    """待办区：表格 + 添加/全部待办按钮 + 空态提示。"""
    owner = self.owner
    self.todos = IslandTodoTable(self.theme)
    self.todo_delegate = self.todos.delegate
    self.todo_count = self.hint("待处理", layout)
    self.todo_count.setProperty("islandTone", "primary")
    self.todo_count.setProperty("islandEmphasis", True)
    self.todo_status = self.hint("", layout)
    self.todo_status.setTextFormat(Qt.TextFormat.PlainText)
    self.todo_status.setAccessibleName("待办提醒暂停原因")
    self.todo_status.hide()
    layout.addWidget(self.todos)
    self.todo_empty = self.hint("暂无待处理事项\n添加一条待办，提醒时间会显示在这里。", layout)
    self.todo_actions = QWidget()
    row = QHBoxLayout(self.todo_actions)
    row.setContentsMargins(0, 0, 0, 0)
    self.todo_add = self.button("添加待办", owner.add_todo, row)
    self.todo_add.setObjectName("IslandTodoAdd")
    self.todo_all = self.button("全部待办", owner.open_todo_manager, row)
    layout.addWidget(self.todo_actions)
    self.todo_hint = self.hint("点击事项，在桌宠中编辑。", layout)
    self.todo_hint.hide()
    self.todos.setToolTip("单击事项或用方向键选择后按 Enter，在桌宠中编辑。")
    self.todos.itemClicked.connect(owner.edit_todo)
    self.todos.itemActivated.connect(owner.edit_todo)

def _build_health_section(self, layout):
    """健康区：喝水/起身/护眼三行 + 共同暂停原因 + 提醒设置入口。"""
    owner = self.owner
    self.health_reason = self.hint("", layout)
    self.health_reason.setProperty("islandTone", "accent")
    self.health_reason.setProperty("islandSmall", True)
    self.health_reason.setAccessibleName("健康提醒共同暂停原因")
    self.health_reason.hide()
    self.health_labels = {}
    self.health_intervals = {}
    for index, kind in enumerate(("water", "stand", "eyes")):
        if index:
            self.divider(layout)
        row = QWidget()
        body = QVBoxLayout(row)
        body.setContentsMargins(0, 4, 0, 4)
        body.setSpacing(4)
        heading = QHBoxLayout()
        primary = self.hint("", heading)
        primary.setObjectName("IslandHealthPrimary")
        primary.setTextFormat(Qt.TextFormat.RichText)
        primary.setProperty("islandTone", "primary")
        primary.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        interval = self.hint("", heading)
        interval.setProperty("islandSmall", True)
        interval.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        body.addLayout(heading)
        secondary = self.hint("", body)
        secondary.setProperty("islandSmall", True)
        self.health_labels[kind] = (primary, secondary)
        self.health_intervals[kind] = interval
        layout.addWidget(row)
    self.health_settings = self.button("提醒设置", lambda: owner.app.open_settings("reminder"), layout)
    self.health_settings.setToolTip("在桌宠设置中调整喝水、起身、护眼提醒与免打扰。")

def _build_status_page(self):
    """「状态」页：上下两张圆角子卡片（天气区 + 蓝牙区）。"""
    self.status_page, layout = self.page("状态")
    layout.setContentsMargins(0, 2, 0, 2)
    layout.setSpacing(8)
    self.weather_card, weather_layout = _add_card(layout)
    _build_weather_section(self, weather_layout)
    self.bluetooth_card, bluetooth_layout = _add_card(layout)
    _build_bluetooth_section(self, bluetooth_layout)
    self.weather_page = self.status_page
    self.bluetooth_page = self.status_page


def _build_weather_section(self, layout):
    """天气区：当前天气 + 7 行预建预报 + 刷新/城市设置。"""
    owner = self.owner
    current = QHBoxLayout()
    description = QVBoxLayout()
    description.setSpacing(4)
    self.weather_city = self.hint("", description)
    self.weather_city.setObjectName("IslandWeatherCity")
    self.weather_city.setProperty("islandTone", "primary")
    self.weather = self.hint("暂无天气数据", description)
    self.weather.setProperty("islandSmall", True)
    current.addLayout(description, 1)
    self.weather_temperature = self.hint("", current)
    self.weather_temperature.setTextFormat(Qt.TextFormat.RichText)
    self.weather_temperature.setObjectName("IslandReading")
    self.weather_temperature.setProperty("islandTone", "primary")
    self.weather_temperature.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
    self.weather_temperature.hide()
    layout.addLayout(current)
    self.weather_extra = self.hint("", layout)
    self.weather_extra.setProperty("islandSmall", True)
    self.weather_extra.hide()
    # 预报是显示行，不是第二层滚动列表；预建上限行以复用原缩放基准。
    self.forecast = QWidget()
    self.forecast.setAccessibleName("天气预报，接口实际返回天数")
    forecast_layout = QVBoxLayout(self.forecast)
    forecast_layout.setContentsMargins(0, 0, 0, 0)
    forecast_layout.setSpacing(0)
    self.forecast_rows = []
    for _index in range(7):
        row = QWidget()
        body = QVBoxLayout(row)
        body.setContentsMargins(0, 0, 0, 0)
        self.divider(body)
        line = QHBoxLayout()
        line.setContentsMargins(0, 4, 0, 4)
        dates = QVBoxLayout()
        dates.setSpacing(4)
        day = self.hint("", dates)
        day.setProperty("islandTone", "primary")
        day.setProperty("islandEmphasis", True)
        date = self.hint("", dates)
        date.setProperty("islandSmall", True)
        line.addLayout(dates)
        conditions = QVBoxLayout()
        conditions.setSpacing(4)
        condition = self.hint("", conditions)
        condition.setProperty("islandTone", "primary")
        rain = self.hint("", conditions)
        rain.setProperty("islandSmall", True)
        line.addLayout(conditions, 1)
        temperature = self.hint("", line)
        temperature.setObjectName("IslandForecastRange")
        temperature.setProperty("islandTone", "primary")
        temperature.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        body.addLayout(line)
        forecast_layout.addWidget(row)
        row.hide()
        self.forecast_rows.append((row, day, date, condition, rain, temperature))
    layout.addWidget(self.forecast)
    self.forecast.hide()
    self.forecast_empty = self.hint("", layout)
    self.forecast_empty.setProperty("islandSmall", True)
    self.forecast_empty.hide()
    query = QHBoxLayout()
    self.weather_status = self.hint("尚未查询 · wttr.in", query)
    self.weather_status.setProperty("islandSmall", True)
    query.setStretch(0, 1)
    self.weather_button = self.button("刷新", owner.weather_action, query)
    self.weather_button.setAccessibleName("刷新天气")
    self.weather_settings = self.button("城市设置", owner.open_weather_settings, query)
    self.weather_settings.setAccessibleName("在桌宠中设置天气城市")
    self.weather_settings.setToolTip("进入桌宠设置 → 通用 → 设置城市。")
    layout.addLayout(query)
    self.weather_message = self.hint("", layout)
    self.weather_message.setProperty("islandSmall", True)
    self.weather_message.setProperty("islandTone", "accent")
    self.weather_message.hide()

def _build_bluetooth_section(self, layout):
    """蓝牙区：预建设备行 + 刷新/蓝牙设置。"""
    owner = self.owner
    self.bluetooth_count = self.hint("已连接设备", layout)
    self.bluetooth_count.setProperty("islandTone", "primary")
    self.bluetooth_count.setProperty("islandEmphasis", True)
    self.bluetooth_empty = self.hint("打开此页后读取已连接设备。", layout)
    self.bluetooth_rows = []
    for _index in range(MAX_DEVICES):
        row = QWidget()
        body = QVBoxLayout(row)
        body.setContentsMargins(0, 0, 0, 0)
        self.divider(body)
        line = QHBoxLayout()
        line.setContentsMargins(0, 4, 0, 4)
        description = QVBoxLayout()
        description.setSpacing(4)
        name = self.hint("", description)
        name.setObjectName("IslandBluetoothName")
        name.setProperty("islandTone", "primary")
        connection = self.hint("已连接", description)
        connection.setProperty("islandSmall", True)
        line.addLayout(description, 1)
        battery = self.hint("", line)
        battery.setObjectName("IslandBluetoothBattery")
        battery.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        battery.setProperty("islandTone", "primary")
        body.addLayout(line)
        layout.addWidget(row)
        row.hide()
        self.bluetooth_rows.append((row, name, connection, battery))
    self.bluetooth_status = self.hint("尚未读取", layout)
    self.bluetooth_status.setProperty("islandSmall", True)
    actions = QHBoxLayout()
    self.bluetooth_button = self.button("刷新", owner.query_bluetooth, actions)
    self.bluetooth_button.setAccessibleName("刷新已连接蓝牙设备状态")
    self.bluetooth_settings = self.button("蓝牙设置", owner.open_bluetooth_settings, actions)
    self.bluetooth_settings.setToolTip("打开 Windows 蓝牙设置；配对和连接由系统负责。")
    layout.addLayout(actions)

def _build_music_page(self):
    """「音乐」页：双源分段切换（Folia 正在播 / 大肥鱼翻唱歌单），融入圆角卡片容器。"""
    from petcore.island.folia_card import FoliaMediaCard
    from petcore.island.music import IslandMusicPage

    self.music_tab = QWidget()
    tab_layout = QVBoxLayout(self.music_tab)
    tab_layout.setContentsMargins(0, 2, 0, 2)
    tab_layout.setSpacing(0)
    self.music_card, tab_layout = _add_card(tab_layout)

    switch_row = QHBoxLayout()
    switch_row.setContentsMargins(0, 0, 0, 0)
    switch_row.setSpacing(6)
    self.music_src_folia_btn = QPushButton("Folia 正在播")
    self.music_src_folia_btn.setCheckable(True)
    self.music_src_folia_btn.clicked.connect(
        lambda: self.set_music_source("folia", user_action=True)
    )
    self.music_src_cover_btn = QPushButton("大肥鱼翻唱歌单")
    self.music_src_cover_btn.setCheckable(True)
    self.music_src_cover_btn.clicked.connect(
        lambda: self.set_music_source("cover", user_action=True)
    )
    switch_row.addWidget(self.music_src_folia_btn, 1)
    switch_row.addWidget(self.music_src_cover_btn, 1)
    tab_layout.addLayout(switch_row)

    self.music_stack = QStackedWidget(self.music_tab)
    self.folia_card = FoliaMediaCard(
        self.music_tab, controller=self.owner, app_dir=APP_DIR
    )
    self.music_page = IslandMusicPage(self)
    self.music_page.playback_changed.connect(self._on_music_playback_changed)
    self.music_stack.addWidget(self.folia_card)
    self.music_stack.addWidget(self.music_page)
    tab_layout.addWidget(self.music_stack, 1)
    if hasattr(self.folia_card, "apply_theme"):
        self.folia_card.apply_theme(self.theme)
    if hasattr(self.folia_card, "set_ambient_callback"):
        self.folia_card.set_ambient_callback(self.set_ambient_color)

    now_playing = getattr(self.owner, "_folia_now_playing", None)
    folia_active = bool(
        now_playing and getattr(now_playing, "active", False)
        and str(getattr(now_playing, "title", "") or "").strip()
    )
    self.folia_card.update_snapshot(now_playing)
    self.set_music_source("folia" if folia_active else "cover", user_action=False)
    self.tabs.addTab(self.music_tab, "音乐")

def _on_music_playback_changed(self, title: str):
    try:
        if title:
            self.header.setText("🎵 正在播：%s" % title)
        else:
            self.header.setText(self._header_summary)
        owner = getattr(self, "owner", None) or getattr(self, "controller", None)
        app = getattr(owner, "app", None)
        artist = ""
        meta_fn = getattr(getattr(self, "music_page", None), "current_track_meta", None)
        if callable(meta_fn):
            _, artist = meta_fn()
        from petcore.island.companion_sync import sync_island_music_state
        sync_island_music_state(app, title=title, artist=artist, playing=bool(title))
        if app is not None and hasattr(app, "notify_music_changed"):
            app.notify_music_changed(title)
        overview_card.refresh_overview(self)
    except Exception as exc:
        import logging
        logging.getLogger(__name__).debug("[island.panels] 同步播歌状态失败: %s", exc)


def _refresh_overview(self):
    """刷新概览双列仪表盘与唤醒徽章未读圆点。"""
    return overview_card.refresh_overview(self)


def _wake_pet(self):
    """大肥鱼轻唤醒按钮：优先走既有未读留痕点击，否则打开聊天窗。"""
    owner = getattr(self, "owner", None)
    if owner is None:
        return
    try:
        handler = getattr(owner, "handle_header_click", None)
        if callable(handler) and handler():
            return
        app = getattr(owner, "app", None)
        for name in ("_open_chat", "open_chat"):
            fn = getattr(app, name, None) if app is not None else None
            if callable(fn):
                fn()
                return
    except Exception as exc:
        import logging
        logging.getLogger(__name__).debug("[island.panels] 唤醒大肥鱼失败: %s", exc)

def _build_scroll(self, root):
    """页面滚动容器：滚动位置记忆 + 岛内控件事件观察。"""
    self.scroll = QScrollArea()
    self.scroll.setFrameShape(QFrame.Shape.NoFrame)
    self.scroll.setWidgetResizable(True)
    self.scroll.setStyleSheet(ui_style.SCROLL_FLAT)
    self.scroll.setWidget(self.body)
    self.scroll.viewport().installEventFilter(self)
    for bar in (self.scroll.horizontalScrollBar(), self.scroll.verticalScrollBar()):
        bar.sliderMoved.connect(self._reminder_scroll_changed)
        bar.actionTriggered.connect(self._reminder_scroll_changed)
        bar.valueChanged.connect(self._remember_page_scroll)
    self._scroll_page = self.tabs.currentWidget()
    self.body.setAutoFillBackground(False)
    self.scroll.viewport().setAutoFillBackground(False)
    root.addWidget(self.scroll)
    self.scroll.hide()
    # 仅观察岛内原控件；提醒按钮不算转去操作其他功能，不劫持输入。
    for widget in self.body.findChildren(QWidget):
        widget.installEventFilter(self)

