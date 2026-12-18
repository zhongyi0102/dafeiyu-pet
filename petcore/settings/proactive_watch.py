# -*- coding: utf-8 -*-
"""proactive_watch.py — 主动看屏（Schema 声明式表单）与情绪状态面板组件。

采用组合组件（非 Mixin）由 ProactiveSettingsPage 委托调用，
将看屏开关/模式（basic）与 4 项频控参数（advanced 折叠区）收进 SchemaFormBinder。
"""
from petcore import ui_style
from petcore.settings.schema import SchemaField, SchemaPage
from petcore.settings.schema_binder import SchemaFormBinder

SCREEN_WATCH_SCHEMA = SchemaPage(
    page_id="proactive_screen_watch",
    title="主动看屏",
    advanced_title="高级频控参数（冷却 / 上限 / 门限）",
    fields=(
        SchemaField(
            "enabled", "启用主动看屏", "toggle", tier="basic", default=False,
            hint="默认关闭。开启后她会在你停手时自己看一眼屏幕，变化够大才说话。会消耗视觉模型 token（每天上限封顶）。",
        ),
        SchemaField(
            "mode", "感知模式", "combo", tier="basic", default="passive",
            choices=(
                ("被动（只存不看）", "passive"),
                ("主动（变化就说话）", "active"),
                ("安静（完全不看）", "quiet"),
            ),
            hint="被动：截图先存着，不自动触发；主动：检测到变化就自动看并说话；安静：完全不看，只记录历史。模型取「视觉」页配置。",
        ),
        SchemaField(
            "cooldown_sec_min", "冷却时间", "spin", tier="advanced",
            default=5, min_val=1, max_val=120, suffix=" 分钟",
            hint="两次自动看屏之间至少隔多久",
        ),
        SchemaField(
            "daily_cap", "每日上限", "spin", tier="advanced",
            default=15, min_val=1, max_val=100, suffix=" 次",
            hint="一天最多自动看几次，跨天自动重置",
        ),
        SchemaField(
            "dwell_sec", "停留门限", "spin", tier="advanced",
            default=60, min_val=5, max_val=600, suffix=" 秒",
            hint="同一个窗口连续停留多久才看（切窗口太频繁不看）",
        ),
        SchemaField(
            "min_idle_sec", "闲置门限", "spin", tier="advanced",
            default=30, min_val=5, max_val=600, suffix=" 秒",
            hint="你多久没动键鼠才看（正在打字时别打扰）",
        ),
    ),
)


class ScreenWatchPanel:
    """主动看屏 + 情绪状态面板的组合控制器（显式持有宿主设置页引用）。"""

    def __init__(self, host):
        self.host = host
        self.binder = None

    def build_section(self, lay):
        host = self.host
        try:
            cfg = host.app.screen_watch_cfg()
        except Exception:
            cfg = host._settings_runtime["PS"].normalize_cfg(None)

        sec = host._pro_section(lay, "主动看屏", expanded=False)
        self.binder = SchemaFormBinder(
            SCREEN_WATCH_SCHEMA,
            parent=sec.body,
            on_change=lambda k, v: self.save({k: v}),
            app=host.app,
        )
        self.binder.build_into(sec.body_layout)
        view_cfg = dict(cfg)
        view_cfg["cooldown_sec_min"] = max(1, int(cfg.get("cooldown_sec", 300) // 60))
        self.binder.load_from_cfg(view_cfg)

        # 保持宿主原有控件引用名，确保外部与测试 100% 兼容
        w = self.binder._widgets
        host._sw_enable = w["enabled"]
        host._sw_mode = w["mode"]
        host._sw_cool = w["cooldown_sec_min"]
        host._sw_daily = w["daily_cap"]
        host._sw_dwell = w["dwell_sec"]
        host._sw_idle = w["min_idle_sec"]
        sec.body_add(host._sub_hint(
            "注意：以上是「主动看屏」独立的频控，与上方「主动搭话」的冷却/每日上限互不影响。"))

        self._build_whitelist(sec, cfg)
        host._sw_status = host._settings_runtime["QLabel"]("")
        host._sw_status.setStyleSheet(ui_style.HINT)
        sec.body_add(host._sw_status)
        self.refresh_status()

    def _build_whitelist(self, sec, cfg):
        host = self.host
        R = host._settings_runtime
        wlrow = R["QHBoxLayout"]()
        wlrow.setSpacing(8)
        wlrow.addWidget(R["QLabel"]("只看这些窗口"))
        host._sw_white = R["QLineEdit"](", ".join(cfg.get("whitelist") or []))
        host._sw_white.setPlaceholderText("留空 = 不限制；例如 code.exe, *bilibili*")
        host._sw_white.editingFinished.connect(self.save_whitelist)
        wlrow.addWidget(host._sw_white, 1)
        sec.body_add_layout(wlrow)
        sec.body_add(host._sub_hint(
            "逗号分隔。支持通配符 * 和 ?；写「标题:关键词」可只匹配窗口标题。"))
        bl = cfg.get("blacklist") or []
        if bl:
            sec.body_add(host._sub_hint(
                "已自动跳过这些窗口：" + "、".join(str(x) for x in bl[:8])))

    def build_mood_panel(self, lay):
        host = self.host
        R = host._settings_runtime
        host._pro_line(lay)
        msec = host._pro_section(lay, "她现在的状态", expanded=False)
        msec.body_add(host._sub_hint("仅展示当前状态，不可修改。"))
        host._pro_mood = R["QLabel"]("")
        host._pro_mood.setTextFormat(R["Qt"].TextFormat.RichText)
        host._pro_mood.setWordWrap(True)
        host._pro_mood.setStyleSheet(
            "background:#fafbfc;border:1px solid #eef1f6;"
            "border-radius:8px;padding:10px;")
        msec.body_add(host._pro_mood)
        mbtn = R["QPushButton"]("刷新")
        mbtn.setFixedWidth(64)
        mbtn.clicked.connect(self.refresh_mood)
        msec.body_add(mbtn)
        msec.body_add(host._sub_hint(
            "想念 / 社交 / 好奇 是驱动她开口的三个需求，随时间累积；"
            "你和她互动会降低。冲动值超过阈值她才会考虑说话。"))
        self.refresh_mood()

    def refresh_status(self):
        host = self.host
        try:
            cfg = host.app.screen_watch_cfg()
            st = getattr(host.app, "_sw_state", None)
            if not cfg.get("enabled"):
                host._sw_status.setText("已关闭")
                host._sw_status.setStyleSheet(ui_style.HINT)
                return
            used = int(getattr(st, "used_today", 0) or 0)
            mx = int(cfg.get("daily_cap") or 0)
            mode = cfg.get("mode", "passive")
            mname = {"passive": "被动", "active": "主动", "quiet": "安静"}.get(mode, mode)
            if mode == "quiet":
                host._sw_status.setText("安静模式 · 不会自动看屏")
                host._sw_status.setStyleSheet(ui_style.HINT)
                return
            host._sw_status.setText("模式：%s · 今日 %d/%d 次" % (mname, used, mx))
            host._sw_status.setStyleSheet(ui_style.OK)
        except Exception:
            pass

    def save(self, patch):
        host = self.host
        try:
            cur = host.app.screen_watch_cfg()
            if "cooldown_sec_min" in patch:
                patch = dict(patch)
                patch["cooldown_sec"] = int(patch.pop("cooldown_sec_min")) * 60
            cur.update(patch)
            host.app.cfg["proactive_screen"] = host._settings_runtime["PS"].normalize_cfg(cur)
            host.app.save_cfg()
            self.refresh_status()
            self.sync_timer()
            return True
        except Exception as ex:
            try:
                host._settings_runtime["log"](
                    "[主动看屏] 保存失败: %s: %s" % (type(ex).__name__, ex))
            except Exception:
                pass
            return False

    def save_whitelist(self):
        try:
            raw = (self.host._sw_white.text() or "").strip()
            items = [x.strip() for x in raw.replace("，", ",").split(",") if x.strip()]
            self.save({"whitelist": items})
        except Exception:
            pass

    def sync_timer(self):
        try:
            timer = getattr(self.host.app, "_screen_watch_timer", None)
            if timer is None:
                return
            on = bool(self.host.app.screen_watch_cfg().get("enabled"))
            if on and not timer.isActive():
                timer.start(8000)
            elif not on and timer.isActive():
                timer.stop()
        except Exception:
            pass

    def refresh_mood(self):
        host = self.host
        try:
            from petcore.proactive import mood_panel as MP
            snap, impulse, desire, used, dmax, cooldown = {}, None, None, None, None, None
            try:
                eng = getattr(host.app, "_pro_needs_engine", None)
                if eng is not None:
                    snap = eng.snapshot()
            except Exception:
                snap = {}
            try:
                st = getattr(host.app, "_pro_state", None)
                if st is not None:
                    desire = float(getattr(st, "desire", 0.0) or 0.0)
            except Exception:
                pass
            try:
                if getattr(host.app, "_care", None) is not None:
                    used = host.app._care.used_today("chat")
            except Exception:
                pass
            try:
                cfg = host.app.proactive_cfg()
                dmax = int(cfg.get("daily_max") or 0)
                cooldown = host.app._proactive_cooldown_left(cfg)
            except Exception:
                pass
            try:
                info = getattr(host.app, "_pro_last_impulse", None)
                if info is not None:
                    impulse = float(info)
            except Exception:
                pass
            html = MP.render(snap, impulse=impulse, desire=desire,
                             cooldown_left=cooldown, used_today=used, daily_max=dmax)
            if not html:
                html = (('<span style="color:%s;font-size:11px;">' % ui_style.theme_colors()["sub"])
                        + '暂无数据（她还没开始计时，或主动搭话未启用）</span>')
            host._pro_mood.setText(html)
        except Exception as ex:
            try:
                host._settings_runtime["log"](
                    "[主动] 刷新情绪面板失败: %s: %s" % (type(ex).__name__, ex),
                    host._settings_runtime["logging"].DEBUG)
            except Exception:
                pass
