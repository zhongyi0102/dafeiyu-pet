# -*- coding: utf-8 -*-
"""chat_tester.py — 聊天连通性探测与模型列表测试模块（从 settings/chat.py 拆出）。"""
from petcore import ui_style
from petcore.consts import *  # noqa: F401,F403
from petcore.timeouts import PROBE_VISION

def _reset_chat_test_ui(self):
    """复位聊天识别界面状态（完成/失败/取消/隐藏/关闭/超时都走这里）。"""
    self._chat_testing = False
    try:
        self._chat_deadline_timer.stop()
    except Exception as ex:
        self._settings_runtime['log']("[%s] %s 失败: %s: %s"
            % (__name__, "_reset_chat_test_ui", type(ex).__name__, ex),
            self._settings_runtime['logging'].WARNING)
    self._chat_token = getattr(self, "_chat_token", 0) + 1
    try:
        self._chat_test_btn.setEnabled(True)
        _lb = getattr(self, "_chat_list_btn", None)
        if _lb is not None:
            _lb.setEnabled(True)
        self._chat_cancel_btn.hide()
    except Exception as ex:
        self._settings_runtime['log']("[设置] 复位聊天识别 UI 失败: %s: %s"
            % (type(ex).__name__, ex), self._settings_runtime['logging'].WARNING)

def _cancel_chat_test(self):
    """取消聊天识别：立刻复位，旧线程结果会被丢弃。"""
    self._reset_chat_test_ui()
    self._set_chat_status("已取消识别", "info")

def _list_chat_models(self):
    """只列模型，不验证：仅调 /models 和 /models/{id}（都免费，0 token）。

    与 _test_chat 的区别：不发 chat/completions。
    适合「先看看服务商有哪些模型」的场景。
    """
    if getattr(self, "_chat_testing", False):
        return
    key = (self.chat_key.text() or "").strip()
    if not key:
        self._set_chat_status("✗ 请先填写聊天 Key", "err")
        return
    _cur = (self.chat_base.text() or "").strip()
    if not _cur:
        self._set_chat_status(
            "✗ 请先填写接口地址再测试（不自动探测服务商）", "err")
        return

    self._chat_testing = True
    self._chat_token = getattr(self, "_chat_token", 0) + 1
    token = self._chat_token
    self._chat_list_btn.setEnabled(False)
    self._chat_test_btn.setEnabled(False)
    self._set_chat_status("读取模型列表…（不验证，0 token）", "info")

    def stale():
        return getattr(self, "_chat_token", 0) != token

    def log2(m):
        self._settings_runtime['log']("[只列模型] " + str(m))

    def work():
        from petcore import vision as V
        try:
            base = _cur
            ok, models, err2 = V.list_models(base, key, timeout=PROBE_VISION)
            if stale():
                return
            if not ok:
                _why = str(err2 or "").strip()[:90]
                self._cbus.test_done.emit(
                    stale, False,
                    _why or "取不到模型列表（检查接口地址和 Key）",
                    base, [], 0)
                return

            EXCLUDE = ("embed", "rerank", "whisper", "tts", "asr", "audio",
                       "moderation", "dall", "flux", "video", "image",
                       "speech", "transcri")
            cand = [m for m in (models or [])
                    if not any(w in m.lower() for w in EXCLUDE)]
            try:
                cand = V.filter_and_rank(cand, for_chat=True)
            except Exception:
                pass

            if not cand:
                self._cbus.test_done.emit(
                    stale, False, "服务商没返回可用的聊天模型",
                    base, [], 0)
                return

            _show_max = self._settings_runtime.get('CHAT_META_SHOW_MAX', 8)
            ranked = cand[:_show_max]
            log2("共 %d 个候选，展示前 %d 个（未验证）：%s"
                 % (len(cand), len(ranked), ", ".join(ranked)))
            if stale():
                return
            self._cbus.test_done.emit(
                stale, True, "", base, ranked, len(ranked))
        except Exception as ex:
            self._cbus.test_done.emit(
                stale, False, str(ex)[:80], "", [], None)

    import threading
    threading.Thread(target=work, daemon=True).start()

def _test_chat(self):
    """点「测试」才识别：服务商/地址 + 可用模型（子线程，硬性总超时 30 秒）。

    流程分五段：前置检查 → 状态与定时器 → 线程主体（取列表 / 选模型 /
    并发验证 / 收尾）。
    """
    if getattr(self, "_chat_testing", False):
        return
    key = (self.chat_key.text() or "").strip()
    if not key:
        self._set_chat_status("✗ 请先填写聊天 Key", "err")
        return

    ctx = self._chat_test_begin()
    import threading
    threading.Thread(target=lambda: self._chat_test_work(ctx), daemon=True).start()

def _chat_test_begin(self):
    """置测试态、起超时定时器。返回本次测试的上下文 dict。"""
    self._chat_testing = True
    self._chat_token = getattr(self, "_chat_token", 0) + 1
    token = self._chat_token
    # 记住用户当前选中的模型：测试只验证它一个（每个模型验证都要发一次
    # 真实 chat/completions 请求，遍历全部候选会烧掉十几次额度）
    keep_model = (self.chat_model.currentText() or "").strip()
    # 记开始时间，测完算耗时
    try:
        import time as _t
        self._chat_test_t0 = _t.time()
    except Exception:
        self._chat_test_t0 = 0
    self._chat_test_btn.setEnabled(False)
    self._chat_cancel_btn.show()
    self._set_chat_status("识别中…（正在取模型列表）", "info")

    # 硬性总超时：到点直接复位 UI 并提示，不等线程 join
    self._chat_deadline_timer = self._settings_runtime['QTimer'](self)
    self._chat_deadline_timer.setSingleShot(True)
    self._chat_deadline_timer.timeout.connect(
        lambda t=token: self._on_chat_timeout(t))
    self._chat_deadline_timer.start(30000)

    return {
        "token": token,
        "key": (self.chat_key.text() or "").strip(),
        "keep_model": keep_model,
    }

def _chat_test_work(self, ctx):
    """线程主体：取模型列表 → 选模型 → 并发验证 → 报结果。"""
    import time as _t
    t0 = _t.time()
    token = ctx["token"]
    key = ctx["key"]
    keep_model = ctx["keep_model"]

    def stale():
        return getattr(self, "_chat_token", 0) != token

    def log2(m):
        self._settings_runtime['log']("[聊天识别] " + str(m))

    try:
        base = self._chat_test_resolve_base(stale)
        if base is None:
            return
        models = self._chat_test_fetch_models(base, key, stale)
        if models is None:
            return
        cand = self._chat_test_pick_model(models, keep_model, base, stale, log2)
        if cand is None:
            return
        found = self._chat_test_verify(base, key, cand, stale, t0, log2)
        if found is None:
            return
        self._cbus.test_done.emit(stale, True, "", base, list(found),
                                  len(cand))
    except Exception as ex:
        self._cbus.test_done.emit(stale, False, str(ex)[:80], "", [], None)

def _chat_test_resolve_base(self, stale):
    """确认已填接口地址并报服务商。返回 base；None 表示已报错结束。"""
    from petcore import vision as V
    # 必须已填接口地址：不自动探测服务商（探测会连发多次请求，
    # 且容易撞到不认识的中转站）。让用户明确填好再测。
    _cur = (self.chat_base.text() or "").strip()
    if not _cur:
        self._cbus.test_done.emit(
            stale, False,
            "请先填写接口地址再测试（不自动探测服务商）",
            "", [], 0)
        return None
    base = _cur
    provider = V._provider_name(_cur)
    self._settings_runtime['log']("[聊天识别] 使用已填地址：%s（服务商：%s）"
                                  % (_cur, provider or "未知"))
    if stale():
        return None
    self._cbus.base_found.emit(base, provider, stale)
    return base

def _chat_test_fetch_models(self, base, key, stale):
    """取模型列表。返回 list；None 表示已报错结束。"""
    from petcore import vision as V
    ok, models, err2 = V.list_models(base, key, timeout=PROBE_VISION)
    if stale():
        return None
    if not ok:
        # 取模型列表失败 → 把真实原因报出去。
        # 原来只写 models = []，下游会显示「没有可验证的对话模型」，
        # 把「连不上 / Key 无效」这种真实原因吞掉，用户无法判断。
        _why = str(err2 or "").strip()
        # 截短，避免把整段异常栈塞进状态行
        if len(_why) > 90:
            _why = _why[:88] + "…"
        self._cbus.test_done.emit(
            stale, False,
            _why or "取不到模型列表（检查接口地址和 Key）",
            base, [], 0)
        return None
    return models or []

def _chat_test_pick_model(self, models, keep_model, base, stale, log2):
    """过滤 + 排序 + 锁定用户选中的那一个。返回 [keep_model]；None 表示已报错。"""
    from petcore import vision as V
    EXCLUDE = ("embed", "rerank", "whisper", "tts", "asr", "audio",
               "moderation", "dall", "flux", "video", "image",
               "speech", "transcri")
    cand = [m for m in models
            if not any(w in m.lower() for w in EXCLUDE)]
    try:
        # for_chat=True：保留纯文本 GLM（glm-4.7/5.3 等），
        # 它们才是最适合聊天的。视觉场景才需要剔除。
        cand = V.filter_and_rank(cand, for_chat=True)
    except Exception as ex:
        self._settings_runtime['log']("[聊天识别] 排序失败: %s: %s"
            % (type(ex).__name__, ex), self._settings_runtime['logging'].WARNING)

    # 测试只验证用户已选中的那一个（省额度）：每个验证都要发一次
    # 真实 chat/completions。未选中就直接提示，不自动挑、不遍历。
    if not keep_model:
        self._cbus.test_done.emit(
            stale, False,
            "请先在「模型」下拉里选中一个再测试"
            "（不自动挑选，避免消耗额度）",
            base, [], 0)
        return None
    if cand and keep_model not in cand:
        self._cbus.test_done.emit(
            stale, False,
            "选中的模型 %s 不在服务商返回的列表里，无法验证"
            "（可用：%s）" % (keep_model, ", ".join(cand[:5])),
            base, [], 0)
        return None
    log2("只验证选中的模型：%s（跳过其余候选）" % keep_model)
    self._cbus.progress.emit(1, stale)
    return [keep_model]

def _chat_test_verify(self, base, key, cand, stale, t0, log2):
    """并发验证候选模型。返回 found 列表；None 表示被取消。"""
    import threading as _th
    import time as _t
    found = []
    lock = _th.Lock()
    q = list(cand)
    qi = [0]

    def worker():
        while True:
            with lock:
                if qi[0] >= len(q):
                    return
                m = q[qi[0]]
                qi[0] += 1
            if stale() or _t.time() - t0 > 60:
                return
            if self._chat_probe_model(base, key, m, stale, log2):
                with lock:
                    if m not in found:
                        found.append(m)
                if not stale():
                    self._cbus.model_found.emit(m, stale)

    # 线程数按候选数决定：只测 1-2 个模型时开 4 个线程纯属空转
    _n_worker = max(1, min(len(q), 4))
    ths = [_th.Thread(target=worker, daemon=True) for _ in range(_n_worker)]
    for th in ths:
        th.start()
    for th in ths:
        th.join()
    if stale():
        return None
    return found

def _chat_probe_model(self, base, key, m, stale, log2):
    """探一个模型是否真的可用。返回 True 表示可用。"""
    import requests as _rq
    from petcore.consts import vision_join
    try:
        r = _rq.post(
            vision_join(base, "chat/completions"),
            headers={"Authorization": "Bearer " + key,
                     "Content-Type": "application/json"},
            json={"model": m,
                  "messages": [{"role": "user", "content": "ok"}],
                  "max_tokens": 16},
            timeout=CHAT_PROBE)
        if r.status_code != 200:
            return False
        # 不能只看 200 —— thinking 模型会把 16 个 token
        # 全花在思考上，content 返回空串但 HTTP 仍是 200。
        # 实测（智谱）：
        #   glm-4.7        content='ok'  completion=13
        #   glm-5.3-flash  content=''    completion=16  ← 空
        #   glm-4.6v       content=''    completion=16  ← 空
        # 这种模型选了也用不了，不该判为「可用」。
        try:
            _d = r.json()
            _msg = ((_d.get("choices") or [{}])[0]
                    .get("message") or {})
            _txt = (_msg.get("content") or "").strip()
            _reason = (_msg.get("reasoning_content")
                       or _msg.get("reasoning") or "")
            if not _txt:
                # content 空：要么被思考吃光，要么真不产出
                log2("跳过 %s：返回空内容（%s）" % (
                    m,
                    "思考占满 max_tokens"
                    if str(_reason).strip()
                    else "无 content"))
                return False
        except Exception:
            # 解析不了就按旧逻辑当可用
            pass
        return True
    except Exception:
        return False

def _on_chat_timeout(self, token):
    """硬性总超时：保留已找到的模型，提示验证被中断。"""
    if getattr(self, "_chat_token", 0) != token:
        return
    found = [self.chat_model.itemText(i) for i in range(self.chat_model.count())]
    found = [m for m in found if m]
    self._reset_chat_test_ui()
    if found:
        self._set_chat_status(
            "⚠ 已找到 %d 个，验证被超时中断" % len(found), "err")
        # 已找到的保留在下拉框，并保存
        try:
            self._save_chat_cfg()
        except Exception as ex:
            self._settings_runtime['log']("[聊天识别] 超时后保存失败: %s: %s"
                % (type(ex).__name__, ex), self._settings_runtime['logging'].WARNING)
    else:
        self._set_chat_status("✗ 识别超时（30 秒），未找到可用模型", "err")
    self._settings_runtime['log']("[聊天识别] 硬性总超时，保留 %d 个已找到的模型" % len(found))

def _on_chat_base_found(self, base, provider, stale):
    if stale():
        return
    self.chat_base.setText(base)
    self._set_chat_status("识别中…（服务商：%s，正在取模型列表）" % provider, "info")
    # 取列表完成 → 验证阶段重新计 30 秒
    try:
        self._chat_deadline_timer.start(30000)
    except Exception as ex:
        self._settings_runtime['log']("[聊天识别] 重启超时定时器失败: %s: %s"
            % (type(ex).__name__, ex), self._settings_runtime['logging'].WARNING)

def _on_chat_model_found(self, model, stale):
    if stale():
        return
    if self.chat_model.findText(model) < 0:
        self.chat_model.blockSignals(True)
        self.chat_model.addItem(model)
        self.chat_model.blockSignals(False)
    self._set_chat_status("识别中…（已验证 %d 个）" % self.chat_model.count(), "info")

def _on_chat_progress(self, n, stale):
    if stale():
        return
    self._set_chat_status("识别中…（正在验证 %d 个候选模型）" % n, "info")

def _show_last_check(self):
    """显示上次校验结果（Browser-Limit #38：存下来给下次看）。

    没有记录就不显示，不占空间。
    """
    try:
        from petcore import check_state as _CS
        key = (self.chat_key.text() or "").strip()
        rec = _CS.get(self._settings_runtime['APP_DIR'], "chat", key)
        line = _CS.summary_line(rec) if rec else ""
        if not line:
            return
        # 用 info 色显示，不覆盖「当前：…」那行
        lab = getattr(self, "_chat_last_check", None)
        if lab is None:
            # 必须给 parent：无父控件的 QLabel 是顶层窗口，
            # setVisible(True) 后会以带标题栏的迷你窗口弹到桌面上。
            lab = self._settings_runtime['QLabel']("")
            lab.setStyleSheet(ui_style.HINT)
            lab.setWordWrap(True)
            lab.hide()
            self._chat_last_check = lab
            try:
                # _ChatModelGroup 只有 body_layout（没有 body_add）；
                # 原先这里调 body_add 一直失败被吞，标签就一直是
                # 无 parent 的游离窗口，每次打开设置都会弹出来。
                self._chat_section.body_layout.addWidget(lab)
            except Exception:
                self._chat_last_check = None
                return
        lab.setText(line)
        lab.setVisible(True)
    except Exception:
        pass

def _on_chat_test_done(self, stale, ok, err, base, found, total=None):
    if stale():
        return
    self._chat_testing = False
    self._chat_test_btn.setEnabled(True)
    self._chat_cancel_btn.hide()
    # 记录校验结果（成功/失败都记），供下次打开设置时显示
    try:
        from petcore import check_state as _CS
        _elapsed = 0
        _t0 = getattr(self, "_chat_test_t0", 0)
        if _t0:
            import time as _t
            _elapsed = int((_t.time() - _t0) * 1000)
        _CS.record(
            self._settings_runtime['APP_DIR'], "chat",
            (self.chat_key.text() or "").strip(),
            bool(ok and found), _elapsed,
            len(found or []), err or "")
    except Exception:
        pass
    # 刷新「上次校验」那一行
    try:
        self._show_last_check()
    except Exception:
        pass
    if not ok:
        # 测试失败 → 清空旧列表（旧模型不代表这个 Key 能用）
        try:
            self._chat_filling = True
            self.chat_model.blockSignals(True)
            self.chat_model.clear()
            self.chat_model.setCurrentText("")
            self.chat_model.blockSignals(False)
            self._chat_filling = False
        except Exception:
            pass
        self._set_chat_status("✗ " + (err or "识别失败"), "err")
        return
    n = len(found or [])
    if n == 0:
        try:
            self._chat_filling = True
            self.chat_model.blockSignals(True)
            self.chat_model.clear()
            self.chat_model.setCurrentText("")
            self.chat_model.blockSignals(False)
            self._chat_filling = False
        except Exception:
            pass
        self._set_chat_status("✗ 没有可用的对话模型", "err")
        return
    # 排序后填入
    try:
        from petcore.vision import filter_and_rank
        ranked = filter_and_rank(list(found))
    except Exception:
        ranked = list(found)
    if len(ranked) != n:
        ranked = list(found)
    # 填入新列表：不保留旧选中（旧模型可能不属于这个 Key）
    self._chat_filling = True
    self.chat_model.blockSignals(True)
    self.chat_model.clear()
    for m in ranked:
        self.chat_model.addItem(m)
    self.chat_model.setCurrentIndex(0)      # 默认选排序第一个
    self.chat_model.blockSignals(False)
    self._chat_filling = False
    if base:
        self.chat_base.setText(base)
    chosen = (self.chat_model.currentText() or "").strip()
    self._set_chat_status("✓ 找到 %d 个可用模型，已选 %s" % (n, chosen), "ok")
    self._save_chat_cfg()
    self._settings_runtime['log']("[聊天识别] 完成：%d 个可用，已选 %s" % (n, chosen))

