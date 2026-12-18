# -*- coding: utf-8 -*-
"""proactive_test.py — 主动搭话实时测试与状态刷新组合控制器。"""
import threading

from petcore import ui_style
from petcore.timeouts import LOOK_VISION, PROACTIVE_TEST


class ProactiveTestRunner:
    """封装主动搭话设置页的测试调用、截屏观察与状态摘要刷新。"""

    def __init__(self, host):
        self.host = host

    def set_test_real(self, on):
        host = self.host
        if not host._save_settings({"proactive_test_real": bool(on)}):
            host._pro_sync_values()
            host._pro_save_error()
            return False
        self.refresh_status()
        return True

    def set_test_out(self, text, color="#2f3542"):
        host = self.host
        try:
            host._pro_test_out.setText(text)
            host._pro_test_out.setStyleSheet(
                "color:%s;font-size:11px;background:#f5f7fb;"
                "border-radius:6px;padding:8px;" % color)
            host._pro_test_out.setVisible(bool(text))
        except Exception:
            pass

    def run_test(self, welcome=False):
        host = self.host
        if getattr(host, "_pro_testing", False):
            return
        cfg = host.app.proactive_cfg()
        ready, base, key, model = host.app._proactive_chat_ready()
        if not ready:
            self.set_test_out(
                "✗ 聊天 Key / 地址 / 模型还没配好，先去「聊天」页配置并点「测试」。",
                "#c0392b")
            return
        req = self.build_test_messages(cfg, welcome)
        self.test_begin(req["info"])
        shot_img = self.test_shot()
        host._pro_test_seq = getattr(host, "_pro_test_seq", 0) + 1
        seq = host._pro_test_seq
        threading.Thread(
            target=lambda: self.test_work(seq, req, shot_img, base, key, model),
            daemon=True,
        ).start()

    def build_test_messages(self, cfg, welcome):
        from petcore.proactive import engine as _P
        try:
            _h, _proc, _title = _P.foreground_window()
            info = {"proc": _proc, "title": _title, "hwnd": _h}
        except Exception:
            info = {"proc": "", "title": "", "hwnd": 0}
        idle_sec = max(60, int(cfg.get("idle_min") or 10) * 60)
        recent = []
        try:
            recent = list(getattr(self.host.app._pro_state, "recent", []) or [])
        except Exception:
            pass
        if welcome:
            system, user = _P.build_welcome_messages(cfg, info, recent)
        else:
            system, user = _P.build_messages(cfg, info, idle_sec, recent)
        preview = user if len(user) <= 300 else user[:300] + "…"
        return {"info": info, "system": system, "user": user,
                "preview": preview, "welcome": welcome}

    def test_begin(self, info):
        host = self.host
        host._pro_testing = True
        host._pro_test_btn.setEnabled(False)
        host._pro_test_welcome_btn.setEnabled(False)
        host._pro_test_cancel_btn.show()
        host._pro_test_cancel_btn.setEnabled(True)
        self.set_test_out(
            "…正在调用模型（前台：%s）" % (info.get("proc") or "未知"), "#8a8f9c")

    def test_shot(self):
        shot_img = None
        try:
            from PySide6.QtCore import QBuffer, QIODevice
            from PySide6.QtWidgets import QApplication as _QA
            screen = _QA.screenAt(_QA.primaryScreen().geometry().center()) or _QA.primaryScreen()
            pix = screen.grabWindow(0)
            if pix and not pix.isNull():
                buf = QBuffer()
                buf.open(QIODevice.OpenModeFlag.WriteOnly)
                pix.save(buf, "PNG")
                from PIL import Image as _PIL
                shot_img = _PIL.open(
                    self.host._settings_runtime["io"].BytesIO(bytes(buf.data()))
                ).convert("RGB")
                buf.close()
        except Exception:
            shot_img = None
        return shot_img

    def test_work(self, seq, req, shot_img, base, key, model):
        host = self.host
        from petcore.proactive import engine as _P
        t0 = host._settings_runtime["time"].time()
        observe_text = self.test_observe(shot_img, req["info"], _P)
        user2 = req["user"] + ("\n\n【屏幕观察】\n" + observe_text if observe_text else "")
        text, err = _P.call_chat(base, key, model, req["system"], user2, timeout=PROACTIVE_TEST)
        dt = host._settings_runtime["time"].time() - t0
        if seq != getattr(host, "_pro_test_seq", 0):
            return
        host._pro_test_done.emit(
            seq, text, err, dt, req["preview"], req["welcome"],
            bool(host._pro_test_real.isChecked()),
        )

    def test_observe(self, shot_img, info, _P):
        if shot_img is None:
            return ""
        try:
            ls = self.host.app.cfg.get("look_screen") or {}
            vb = (ls.get("vision_base") or "").strip()
            vk = (ls.get("vision_key") or "").strip()
            vm = (ls.get("vision_model") or "").strip()
            if not (vb and vk and vm):
                return ""
            from petcore.consts import LOOK_SCREEN_QUALITY_DEFAULT
            du = _P.shrink_for_vision(
                shot_img, max_side=1024,
                quality=int(ls.get("quality") or LOOK_SCREEN_QUALITY_DEFAULT),
            )
            omsg = _P.build_observe_messages(info, du)
            if not omsg:
                return ""
            obs, _oerr = _P.call_chat(
                vb, vk, vm, "", omsg, timeout=LOOK_VISION, max_tokens=200, temperature=0.2)
            return obs.strip() if obs else ""
        except Exception:
            return ""

    def cancel_test(self):
        host = self.host
        host._pro_test_seq = getattr(host, "_pro_test_seq", 0) + 1
        host._pro_testing = False
        host._pro_test_btn.setEnabled(True)
        host._pro_test_welcome_btn.setEnabled(True)
        host._pro_test_cancel_btn.hide()
        self.set_test_out("已取消（已发出的请求无法中断，结果会被丢弃）", "#8a8f9c")

    def refresh_status(self):
        host = self.host
        try:
            cfg = host.app.proactive_cfg()
            if not cfg.get("enabled"):
                host._pro_status.setText("已关闭")
                host._pro_status.setStyleSheet(ui_style.HINT)
                return
            inside = False
            try:
                from petcore.proactive import engine as _P
                inside, _seg = _P.in_work_session(cfg)
            except Exception:
                pass
            if not inside:
                host._pro_status.setText("当前不在工作时间段")
                host._pro_status.setStyleSheet(ui_style.HINT)
                return
            st = getattr(host.app, "_pro_state", None)
            used = int(getattr(st, "used", 0) or 0)
            mx = int(cfg.get("daily_max") or 0)
            host._pro_status.setText("工作时间内 · 今日 %d/%d 次" % (used, mx))
            host._pro_status.setStyleSheet(ui_style.OK)
        except Exception:
            pass
