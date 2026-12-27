# -*- coding: utf-8 -*-
"""qss_chat.py — 聊天窗口的整体样式表。

从 ``petcore.consts`` 抽出（原 1907–2216 行）。这是一段纯 QSS 字符串
模板，与配置、业务逻辑无关；单独成文件后，改配色不用在 3000 行的
常量文件里翻找。

为什么用延迟导入
----------------
``consts.py`` 末尾 re-export 本模块的 ``chat_qss``，两者在顶层互相
import 会成环。所以这里在函数内部取常量（模块有缓存，开销可忽略）。

配色令牌仍留在 ``consts.py``（CHAT_THEME_* 与 CHAT_* 尺寸），
本模块只负责把它们拼成样式表。
"""


def _consts():
    """延迟取 consts 模块，规避与 re-export 垫片的循环导入。"""
    from petcore import consts
    return consts



def _ptt_qss():
    """语音输入按钮与录音态原位波形条样式。"""
    return """
    QFrame#InputCard[recording="true"] {
        background: #fff8f8;
        border: 1px solid #f2a6a6;
    }
    QPushButton#MicBtn {
        background: transparent; color: #64748B;
        border: none; border-radius: 8px;
        padding: 0;
    }
    QPushButton#MicBtn:hover { background: rgba(15, 23, 42, 0.06); }
    QPushButton#MicBtn:pressed { background: rgba(15, 23, 42, 0.10); }
    QPushButton#MicBtn[recording="true"] {
        background: rgba(239, 68, 68, 0.14);
        border: 1px solid rgba(239, 68, 68, 0.35);
    }
    QPushButton#MicBtn[recording="true"]:hover {
        background: rgba(239, 68, 68, 0.22);
    }
    QLabel#PttDot { color: #e85d5d; font-size: 12px; background: transparent; }
    QLabel#PttHint { color: #7a4242; font-size: 12px; background: transparent; }
    QPushButton#PttCancelBtn {
        background: #f7e4e4; color: #9c3a3a; border: none;
        border-radius: 11px; font-size: 11.5px; padding: 0 10px;
    }
    QPushButton#PttCancelBtn:hover { background: #f2cfcf; }
    QPushButton#RoomModeBtn {
        background: rgba(100, 116, 139, 0.09); color: #475569;
        border: 1px solid rgba(100, 116, 139, 0.22); border-radius: 10px;
        font-size: 12px; font-weight: 600; padding: 0 11px;
    }
    QPushButton#RoomModeBtn:hover {
        background: rgba(79, 125, 243, 0.12); color: #4F7DF3;
        border-color: rgba(79, 125, 243, 0.30);
    }
    QPushButton#RoomModeBtn[active="true"] {
        background: rgba(79, 125, 243, 0.14); color: #4F7DF3;
        border-color: rgba(79, 125, 243, 0.36);
    }
    QPushButton#CallModeBtn {
        background: rgba(79, 125, 243, 0.10); color: #4F7DF3;
        border: 1px solid rgba(79, 125, 243, 0.22); border-radius: 10px;
        font-size: 12px; font-weight: 600; padding: 0 11px;
    }
    QPushButton#CallModeBtn:hover {
        background: rgba(79, 125, 243, 0.16); border-color: rgba(79, 125, 243, 0.35);
    }
    QPushButton#CallModeBtn[calling="true"] {
        background: #14b8a6; color: #ffffff; border-color: #14b8a6;
    }
    QFrame#VoiceCallPanel {
        background: #f5f9ff; border-bottom: 1px solid #dde7f8;
    }
    QLabel#CallStatusLabel {
        color: #1e293b; font-size: 13px; font-weight: 600; background: transparent;
    }
    QLabel#CallSubLabel {
        color: #64748b; font-size: 11.5px; background: transparent;
    }
    QPushButton#CallScreenBtn, QPushButton#CallMuteBtn, QPushButton#CallCutBtn {
        background: #ffffff; color: #334155;
        border: 1px solid #d5dfef; border-radius: 14px;
        font-size: 11.5px; padding: 0 10px;
    }
    QPushButton#CallScreenBtn:hover, QPushButton#CallMuteBtn:hover, QPushButton#CallCutBtn:hover {
        background: #eaf1fc;
    }
    QPushButton#CallScreenBtn[active="true"] {
        background: #14b8a6; color: #ffffff; border-color: #14b8a6;
    }
    QPushButton#CallHangBtn {
        background: #e85d5d; color: #ffffff; border: none;
        border-radius: 14px; font-size: 11.5px; font-weight: 600; padding: 0 12px;
    }
    QPushButton#CallHangBtn:hover { background: #d64545; }
    """


def _plan_b_qss(t):
    """方案 B 极简顶栏、Sticky 任务条、技能胶囊与 `/` 指令浮层样式。"""
    return """
    QLabel#TopBarDot { font-size: 9px; background: transparent; color: #22c55e; }
    QLabel#TopBarDot[state="loading"] { color: #f59e0b; }
    QLabel#TopBarDot[state="offline"] { color: #ef4444; }
    QPushButton#TopBarMoreBtn {
        background: transparent; color: #64748B;
        border: 1px solid rgba(15, 23, 42, 0.08); border-radius: 8px;
        padding: 0;
    }
    QPushButton#TopBarMoreBtn:hover {
        background: rgba(15, 23, 42, 0.06); border-color: rgba(15, 23, 42, 0.12);
    }
    QFrame#TaskBanner {
        background: #f4f7ff; border-bottom: 1px solid #dbe5fb;
    }
    QFrame#TaskBanner[mode="failed"] {
        background: #fff5f5; border-bottom: 1px solid #f7d4d4;
    }
    QLabel#TaskBannerDot { color: #3b82f6; font-size: 10px; background: transparent; }
    QLabel#TaskBannerTitle {
        color: #1e293b; font-size: 12px; font-weight: 600; background: transparent;
    }
    QLabel#TaskBannerMeta {
        color: #64748b; font-size: 11px; background: transparent;
    }
    QPushButton#TaskExpandBtn, QPushButton#TaskCancelBtn {
        background: transparent; color: #475569;
        border: none; border-radius: 11px; font-size: 12px; padding: 0;
    }
    QPushButton#TaskExpandBtn:hover { background: #e2e8f0; color: #0f172a; }
    QPushButton#TaskCancelBtn:hover { background: #fee2e2; color: #b91c1c; }
    QPushButton#TaskRetryBtn {
        background: #fee2e2; color: #b91c1c; border: 1px solid #fca5a5;
        border-radius: 11px; font-size: 11px; padding: 0 8px;
    }
    QPushButton#TaskRetryBtn:hover { background: #fecaca; }
    QLabel#TaskStagePill {
        background: #e9eef8; color: #64748b;
        border-radius: 9px; padding: 2px 7px; font-size: 10.5px;
    }
    QLabel#TaskStagePill[state="active"] {
        background: #3b82f6; color: #ffffff; font-weight: 600;
    }
    QLabel#TaskStagePill[state="done"] {
        background: #dcfce7; color: #15803d;
    }
    QLabel#TaskStageArrow { color: #94a3b8; font-size: 11px; background: transparent; }
    QLabel#TaskEngineBadge {
        background: #ede9fe; color: #6d28d9;
        border-radius: 8px; padding: 1px 6px; font-size: 10px; font-weight: 600;
    }
    QPushButton#TaskQueueBtn {
        background: #eef2ff; color: #3730a3; border: 1px solid #c7d2fe;
        border-radius: 10px; font-size: 10.5px; padding: 0 7px;
    }
    QPushButton#SkillCapsuleBtn {
        background: #FFFFFF; color: #1E293B;
        border: 1px solid rgba(15, 23, 42, 0.08); border-radius: 10px;
        font-size: 12px; font-weight: 500; padding: 0 11px;
    }
    QPushButton#SkillCapsuleBtn:hover {
        background: rgba(79, 125, 243, 0.10); color: #4F7DF3;
        border-color: rgba(79, 125, 243, 0.35);
    }
    QFrame#SlashCommandPopup {
        background: %(menu_bg)s; border: 1px solid %(menu_border)s;
        border-radius: 10px;
    }
    QListWidget#SlashCommandList {
        background: transparent; border: none; outline: none;
        font-size: 12px; color: %(menu_item_fg)s;
    }
    QListWidget#SlashCommandList::item {
        padding: 5px 10px; border-radius: 6px;
    }
    QListWidget#SlashCommandList::item:selected {
        background: %(menu_item_hover)s; color: %(fg)s;
    }
    """ % {
        "fg": t["fg"], "sub": t["sub"], "btn_bg": t["btn_bg"],
        "border": t["border"], "accent": t["accent"], "accent_fg": t["accent_fg"],
        "menu_bg": t["menu_bg"], "menu_border": t["menu_border"],
        "menu_item_fg": t["menu_item_fg"], "menu_item_hover": t["menu_item_hover"],
    }


def _phase2_qss(t):
    """方案 B Phase 2：MiniPlayerBar 与翻唱 MusicCard 样式。"""
    return """
    QFrame#MiniPlayerBar {
        background: %(card)s; border-top: 1px solid %(border)s;
        border-bottom: 1px solid %(border)s;
    }
    QPushButton#MiniPlayBtn {
        background: %(accent)s; color: %(accent_fg)s;
        border: none; border-radius: 14px; font-size: 12px; padding: 0;
    }
    QLabel#MiniPlayerTitle {
        color: %(fg)s; font-size: 12px; font-weight: 600; background: transparent;
    }
    QLabel#MiniPlayerTime {
        color: %(sub)s; font-size: 11px; background: transparent;
    }
    QPushButton#MiniLoopBtn, QPushButton#MiniCloseBtn {
        background: transparent; color: %(sub)s;
        border: 1px solid transparent; border-radius: 12px; padding: 0; font-size: 12px;
    }
    QPushButton#MiniLoopBtn:hover, QPushButton#MiniCloseBtn:hover {
        background: %(btn_bg)s; color: %(fg)s;
    }
    QPushButton#MiniLoopBtn[active="true"] {
        background: #eef4ff; color: #2b5ce6; border-color: #cddcfb;
    }
    QFrame#MusicCard {
        background: %(card)s; border: 1px solid %(border)s;
        border-radius: 14px;
    }
    QLabel#MusicCardTitle {
        color: %(fg)s; font-size: 13px; font-weight: 600; background: transparent;
    }
    QLabel#MusicEngineBadge {
        background: #ede9fe; color: #6d28d9;
        border-radius: 8px; padding: 1px 6px; font-size: 10px; font-weight: 600;
    }
    QLabel#MusicCardDur {
        color: %(sub)s; font-size: 11px; background: transparent;
    }
    QPushButton#MusicPlayBtn {
        background: %(accent)s; color: %(accent_fg)s;
        border: none; border-radius: 13px; font-size: 12px; padding: 0;
    }
    QPushButton#MusicActionBtn {
        background: transparent; color: %(sub)s;
        border: 1px solid %(border)s; border-radius: 12px; padding: 0; font-size: 12px;
    }
    QPushButton#MusicActionBtn:hover {
        background: %(btn_bg)s; color: %(fg)s;
    }
    QPushButton#MusicActionBtn[active="true"] {
        background: #eef4ff; color: #2b5ce6; border-color: #cddcfb;
    }
    QLabel#MusicLyricsLabel {
        color: %(sub)s; font-size: 11.5px; padding-top: 4px; background: transparent;
    }
    """ % {
        "card": t["card"], "border": t["border"], "fg": t["fg"],
        "sub": t["sub"], "btn_bg": t["btn_bg"],
        "accent": t["accent"], "accent_fg": t["accent_fg"],
    }


def _phase3_qss(t):
    """方案 B Phase 3：轻曲库覆盖层与点歌弹窗样式。"""
    return """
    QFrame#SongLibraryOverlay { background: %(window)s; }
    QLabel#LibTitle { color: %(fg)s; font-size: 13.5px; font-weight: 600; background: transparent; }
    QLabel#LibCount, QLabel#LibEmptyLabel { color: %(sub)s; font-size: 12px; background: transparent; }
    QPushButton#LibBackBtn, QPushButton#LibPlayAllBtn, QPushButton#LibActionBtn {
        background: %(btn_bg)s; color: %(fg)s;
        border: 1px solid %(border)s; border-radius: 12px;
        font-size: 11.5px; padding: 0 10px;
    }
    QPushButton#LibBackBtn:hover, QPushButton#LibPlayAllBtn:hover, QPushButton#LibActionBtn:hover {
        background: %(accent)s; color: %(accent_fg)s; border-color: %(accent)s;
    }
    QPushButton#LibDeleteBtn {
        background: transparent; color: %(danger_fg)s;
        border: 1px solid %(border)s; border-radius: 12px;
        font-size: 11.5px; padding: 0 10px;
    }
    QPushButton#LibDeleteBtn:hover { background: #fee2e2; border-color: #fca5a5; }
    QLineEdit#LibSearchInput, QLineEdit#SingQueryInput {
        background: %(input_bg)s; color: %(fg)s;
        border: 1px solid %(input_border)s; border-radius: 9px;
        padding: 0 10px; font-size: 12px;
    }
    QListWidget#LibTrackList {
        background: %(card)s; color: %(fg)s;
        border: 1px solid %(border)s; border-radius: 10px;
        outline: none; font-size: 12.5px;
    }
    QListWidget#LibTrackList::item { padding: 7px 10px; border-radius: 6px; }
    QListWidget#LibTrackList::item:selected { background: %(sidebar_sel)s; color: %(accent)s; }
    QLabel#SingDialogHeading { color: %(fg)s; font-size: 14px; font-weight: 600; }
    QLabel#SingEtaHint { color: %(sub)s; font-size: 11.5px; }
    QPushButton#SingSubmitBtn {
        background: %(accent)s; color: %(accent_fg)s; border: none;
        border-radius: 9px; padding: 6px 14px; font-weight: 600;
    }
    """ % {
        "window": t["window"], "fg": t["fg"], "sub": t["sub"],
        "btn_bg": t["btn_bg"], "border": t["border"], "card": t["card"],
        "accent": t["accent"], "accent_fg": t["accent_fg"],
        "danger_fg": t["danger_fg"], "input_bg": t["input_bg"],
        "input_border": t["input_border"], "sidebar_sel": t["sidebar_sel"],
    }


def chat_qss(t):
    """聊天窗口整体样式表（颜色/字体集中在这里）"""
    c = _consts()
    return """
    QWidget#ChatRoot { background: %(window)s; }
    /* 柔润双层输入卡片：纯白底 + 微描边，聚焦显品牌蓝边 */
    QFrame#InputCard {
        background: #FFFFFF;
        border: 1px solid rgba(15, 23, 42, 0.09);
        border-radius: 16px;
    }
    QFrame#InputCard[focused="true"] {
        background: #FFFFFF;
        border: 1px solid #4F7DF3;
    }
    QScrollArea { border: none; background: transparent; }
    QWidget#ChatBody { background: transparent; }
    QLabel#BubbleText { background: transparent; padding: 1px 0; }
    QLabel#BubbleTime { background: transparent; margin-top: 2px; }
    QTextEdit#ChatInput {
        background: transparent; color: %(fg)s;
        border: none; border-radius: 0;
        padding: 0; font-family: '%(font)s'; font-size: %(fs)dpx;
    }
    /* 输入区左侧工具按钮（+）：透明底 + 8px 圆角 + 线性 SVG */
    QPushButton#PlusBtn {
        background: transparent; color: #64748B;
        border: none; border-radius: 8px; padding: 0;
    }
    QPushButton#PlusBtn:hover { background: rgba(15, 23, 42, 0.06); }
    QPushButton#PlusBtn:pressed { background: rgba(15, 23, 42, 0.10); }
    /* 输入区左侧工具按钮（👁 看屏）：与 + 同款透明底线性图标 */
    QPushButton#InputLookBtn {
        background: transparent; color: #64748B;
        border: none; border-radius: 8px; padding: 0;
    }
    QPushButton#InputLookBtn:hover { background: rgba(15, 23, 42, 0.06); }
    QPushButton#InputLookBtn:pressed { background: rgba(15, 23, 42, 0.10); }
    QPushButton {
        background: %(btn_bg)s; color: %(btn_fg)s;
        border: 1px solid %(btn_border)s; border-radius: 9px;
        padding: 6px 12px; font-family: '%(font)s'; font-size: 12px;
    }
    QPushButton:hover { background: %(accent)s; color: %(accent_fg)s; border-color: %(accent)s; }
    QPushButton:disabled { color: %(sub)s; }
    /* 发送键：浅蓝圆底 + 白箭头，hover 加深 */
    QPushButton#SendBtn {
        background: #b3c8f5; color: #ffffff; border: none;
        border-radius: 14px; font-size: 15px; font-weight: 600; padding: 0;
        font-family: 'Segoe UI Symbol', 'Microsoft YaHei UI';
    }
    QPushButton#SendBtn:hover { background: #9db8f0; }
    QPushButton#SendBtn:pressed { background: #8aaaf0; }
    QPushButton#SendBtn:disabled {
        background: #eef0f3; color: #c2c7cf;
    }
    QLabel#ModelLabel {
        color: %(sub)s; font-size: 11.5px; font-family: '%(font)s';
        background: transparent; padding: 0 2px;
    }
    /* 底部工具行的模型按钮：柔润浅灰胶囊 + 右侧线性下箭头 */
    QPushButton#ModelBtn {
        background: rgba(15, 23, 42, 0.045); color: #64748B;
        border: none; border-radius: 9px;
        font-size: 12px; font-family: '%(font)s';
        padding: 0 10px;
    }
    QPushButton#ModelBtn:hover {
        background: rgba(15, 23, 42, 0.08); color: #1E293B;
    }
    QPushButton#ModelBtn:pressed { background: rgba(15, 23, 42, 0.12); }
    QLabel#UsageLabel {
        color: %(sub)s; font-size: %(usage)dpx; font-family: '%(font)s';
        padding: 2px 2px 0 2px;
    }
    QComboBox {
        background: %(input_bg)s; color: %(fg)s;
        border: 1px solid %(input_border)s; border-radius: 9px;
        padding: 5px 10px; font-family: '%(font)s'; font-size: %(fs)dpx;
    }
    QComboBox::drop-down { border: none; width: 20px; }
    QComboBox QAbstractItemView {
        background: %(card)s; color: %(fg)s;
        selection-background-color: %(accent)s; selection-color: %(accent_fg)s;
        border: 1px solid %(border)s;
    }
    QToolButton {
        background: %(btn_bg)s; color: %(btn_fg)s;
        border: 1px solid %(btn_border)s; border-radius: 9px;
        padding: 6px 10px; font-family: '%(font)s'; font-size: 12px;
    }
    QToolButton:hover { background: %(accent)s; color: %(accent_fg)s; }
    /* ---- 下拉菜单（设置）---- */
    QMenu {
        background: %(menu_bg)s; color: %(menu_item_fg)s;
        border: 1px solid %(menu_border)s; border-radius: 12px;
        padding: 6px; font-family: '%(font)s'; font-size: 13px;
    }
    QMenu::item {
        background: transparent; color: %(menu_item_fg)s;
        padding: 0 10px; margin: 1px 0;
        height: 32px; border-radius: 8px;
    }
    QMenu::item:selected { background: %(menu_item_hover)s; color: %(menu_item_fg)s; }
    QMenu::item:disabled { color: %(sub)s; }
    QMenu::separator {
        height: 1px; background: %(menu_sep)s; margin: 4px 6px;
    }
    QMenu::item#DangerAction { color: %(menu_danger_fg)s; }
    QMenu::item#DangerAction:selected {
        background: %(menu_danger_hover)s; color: %(menu_danger_fg)s;
    }

    /* ---- 左侧会话栏 ---- */
    QWidget#ChatSidebar { background: %(sidebar)s; border-right: 1px solid #e8edf6; }
    QWidget#ChatSidebarCollapsed { background: %(sidebar)s; border-right: 1px solid %(border)s; }
    /* 侧栏拖拽条：4px，hover 变蓝可提示可拖 */
    QWidget#SidebarDragHandle {
        background: transparent; border: none;
    }
    QWidget#SidebarDragHandleHover {
        background: #d8e2f5; border: none;
    }
    /* 聊天顶部栏 */
    QWidget#ChatTopBar {
        background: rgba(255,255,255,0.72);
        border-bottom: 1px solid #eef1f7;
    }
    QLabel#TopBarTitle {
        font-size: 14px; font-weight: 600; color: #26304a;
        background: transparent;
    }
    QLineEdit#TopBarRename {
        font-size: 14px; font-weight: 600; color: #26304a;
        background: #ffffff; border: 1px solid %(accent)s;
        border-radius: 6px; padding: 2px 6px;
    }
    QLabel#TopBarSub {
        font-size: 11.5px; color: %(sub)s;
        background: transparent;
    }
    /* 聊天回复形式切换（顶栏）：文字/语音二选一 */
    QPushButton#ReplyModeBtn {
        font-size: 11.5px; font-weight: 600;
        border-radius: 12px; padding: 2px 8px;
        background: transparent; border: 1px solid %(border)s;
        color: %(sub)s;
    }
    QPushButton#ReplyModeBtn:hover {
        border-color: %(accent)s; color: %(accent)s;
    }
    QPushButton#ReplyModeBtn[modeVoice="true"] {
        background: %(accent)s; color: %(accent_fg)s;
        border: 1px solid %(accent)s;
    }
    QPushButton#ReplyModeBtn[modeText="true"] {
        background: transparent; color: %(sub)s;
        border: 1px solid %(border)s;
    }
    QLabel#TimeDividerLabel {
        color: %(sub)s; font-size: 11px;
        background: transparent;
    }
    QFrame#TimeDividerLine {
        background: %(border)s; border: none;
    }
    QPushButton#NewChatBtn {
        background: %(accent)s; color: %(accent_fg)s; border: 1px solid %(accent)s;
        font-weight: bold; border-radius: 9px; padding: 7px 8px;
    }
    QPushButton#NewChatBtn:hover { background: %(accent)s; }
    /* 底部按钮（记忆 / 设置）：高 36、圆角 10、透明底 */
    /* 侧栏底部图标按钮（记忆 / 设置）*/
    QPushButton#SideIconBtn {
        background: transparent; color: %(side_btn_fg)s;
        border: none; border-radius: %(radius_sm)dpx;
        font-size: 15px; padding: 0; outline: none;
    }
    QPushButton#SideIconBtn:hover { background: %(side_btn_hover)s; }
    /* 侧栏底部「设置」文字按钮 */
    QPushButton#SideTextBtn {
        background: transparent; color: %(side_btn_fg)s;
        border: none; border-radius: 8px;
        font-size: 12.5px; padding: 0 10px; outline: none;
        text-align: left;
    }
    QPushButton#SideTextBtn:hover { background: %(side_btn_hover)s; }
    QPushButton#SideTextBtn:pressed { background: %(side_btn_hover)s; }
    QPushButton#SideTextBtnActive {
        background: %(side_btn_hover)s; color: %(accent)s;
        border: none; border-radius: 8px;
        font-size: 12.5px; padding: 0 10px; outline: none;
        text-align: left;
    }
    QPushButton#SideIconBtn:pressed { background: %(side_btn_hover)s; }
    QPushButton#SideIconBtnActive {
        background: %(side_btn_hover)s; color: %(side_btn_fg)s;
        border: none; border-radius: %(radius_sm)dpx;
        font-size: 15px; padding: 0; outline: none;
    }
    QPushButton#SideSmallBtn {
        background: transparent; color: %(side_btn_fg)s;
        border: none; border-radius: 10px;
        min-height: 36px; max-height: 36px;
        padding: 0 6px; font-size: 13px;
        outline: none;
    }
    QPushButton#SideSmallBtn:hover { background: %(side_btn_hover)s; }
    QPushButton#SideSmallBtn:pressed { background: %(side_btn_hover)s; }
    /* 键盘焦点：浅蓝底，不用系统蓝框 */
    QPushButton#SideSmallBtn:focus {
        background: %(focus_bg)s; outline: none; border: none;
    }
    /* 「设置」展开菜单时保持高亮（动态 objectName = SideSmallBtnActive）*/
    QPushButton#SideSmallBtnActive {
        background: %(side_btn_hover)s; color: %(side_btn_fg)s;
        border: none; border-radius: 10px;
        min-height: 36px; max-height: 36px;
        padding: 0 6px; font-size: 13px; outline: none;
    }
    QPushButton#CollapseBtn {
        background: transparent; color: %(sub)s; border: none; font-size: 14px;
        padding: 2px;
    }
    QPushButton#CollapseBtn:hover { color: %(accent)s; }
    QListWidget#SessionList {
        background: transparent; border: none; outline: none;
        font-family: '%(font)s'; font-size: %(fs)dpx;
    }
    QListWidget#SessionList::item {
        color: %(fg)s; padding: 9px 11px; border-radius: %(radius_sm)dpx;
        margin: 2px 4px;
    }
    QListWidget#SessionList::item:hover { background: %(sidebar_sel)s; }
    QListWidget#SessionList::item:selected {
        background: %(sidebar_sel)s; color: %(accent)s; font-weight: bold;
    }
    /* 滚动条：滑块 10px，轨道可点击跳转，悬停变深 */
    QScrollBar:vertical {
        background: transparent;
        width: 10px;
        margin: 0px;
        border: none;
    }
    QScrollBar::handle:vertical {
        background: %(scroll)s;
        border-radius: 5px;
        min-height: 32px;
        margin: 2px 1px;
    }
    QScrollBar::handle:vertical:hover {
        background: %(scroll_hover)s;
    }
    QScrollBar::handle:vertical:pressed {
        background: %(scroll_pressed)s;
    }
    /* 轨道：透明但可点击（点空白处翻页） */
    QScrollBar::add-page:vertical,
    QScrollBar::sub-page:vertical {
        background: transparent;
    }
    QScrollBar::add-line:vertical,
    QScrollBar::sub-line:vertical {
        height: 0px;
        background: transparent;
        border: none;
    }
    QScrollBar:horizontal {
        background: transparent;
        height: 10px;
        margin: 0px;
        border: none;
    }
    QScrollBar::handle:horizontal {
        background: %(scroll)s;
        border-radius: 5px;
        min-width: 32px;
        margin: 1px 2px;
    }
    QScrollBar::handle:horizontal:hover { background: %(scroll_hover)s; }
    QScrollBar::handle:horizontal:pressed { background: %(scroll_pressed)s; }
    QScrollBar::add-page:horizontal,
    QScrollBar::sub-page:horizontal { background: transparent; }
    QScrollBar::add-line:horizontal,
    QScrollBar::sub-line:horizontal {
        width: 0px; background: transparent; border: none;
    }
    """ % {
        "window": t["window"], "fg": t["fg"], "sub": t["sub"],
        "input_bg": t["input_bg"], "input_border": t["input_border"],
        "btn_bg": t["btn_bg"], "btn_fg": t["btn_fg"], "btn_border": t["btn_border"],
        "accent": t["accent"], "accent_fg": t["accent_fg"],
        "accent_hover": t.get("accent_hover", t["accent"]),
        "card": t["card"], "border": t["border"], "scroll": t["scroll"],
        "scroll_hover": t.get("scroll_hover", t["scroll"]),
        "scroll_pressed": t.get("scroll_pressed", t["scroll"]),
        "sidebar": t["sidebar"], "sidebar_sel": t["sidebar_sel"],
        "secondary_bg": t["secondary_bg"], "secondary_fg": t["secondary_fg"],
        "secondary_border": t["secondary_border"], "danger_fg": t["danger_fg"],
        "font": c.CHAT_FONT_FAMILY, "fs": c.CHAT_FONT_SIZE, "small": c.CHAT_SMALL_SIZE,
        "radius_sm": c.CHAT_RADIUS_SM, "radius_md": c.CHAT_RADIUS_MD,
        "radius_lg": c.CHAT_RADIUS_LG, "usage": c.CHAT_USAGE_SIZE,
        # ---- 新增：底部按钮 / 菜单 ----
        "side_btn_fg": t["side_btn_fg"], "side_btn_hover": t["side_btn_hover"],
        "menu_bg": t["menu_bg"], "menu_border": t["menu_border"],
        "menu_item_fg": t["menu_item_fg"], "menu_item_hover": t["menu_item_hover"],
        "menu_sep": t["menu_sep"], "menu_danger_fg": t["menu_danger_fg"],
        "menu_danger_hover": t["menu_danger_hover"], "focus_bg": t["focus_bg"],
        "vc_error_fg": t["vc_error_fg"],
    } + _ptt_qss() + _plan_b_qss(t) + _phase2_qss(t) + _phase3_qss(t)
