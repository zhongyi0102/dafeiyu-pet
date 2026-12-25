# -*- coding: utf-8 -*-
"""app_dream.py — 睡眠整合与层级摘要的应用层（DreamDomain）

职责：
  - 编排 Dream 后台线程（调模型 → 解析动作 → 应用）
  - 定时触发（QTimer，每 30 分钟检查 + 启动后按日补跑成长日志）
  - 层级摘要的生成与落盘

业务算法全在 petcore.memory_dream / memory_digest，本文件只做调度。

触发方式（三种，用户选的是「两者都有」）：
  1. 手动：托盘菜单 / 聊天里说「去睡吧」
  2. 定时：QTimer 周期性检查 should_dream()
  3. 犯困提示：条件满足时给主动搭话注入一句「有点困」
"""
import datetime as _dt
import json
import logging
import os
import threading
import time

from PySide6.QtCore import QThread, QTimer, Signal
from petcore import json_store
from petcore.timeouts import DREAM_GEN

_log = logging.getLogger("dafeiyu")

# 多久检查一次是否该整理（毫秒）
CHECK_INTERVAL_MS = 30 * 60 * 1000
# 两次整理之间至少隔多久（秒）
DREAM_MIN_GAP = 3 * 3600
# 启动后延迟多久补跑成长日志（毫秒）
GROWTH_CATCHUP_DELAY_MS = 90_000
# 晚间补跑起点小时
GROWTH_CATCHUP_EVENING_HOUR = 20
GROWTH_CATCHUP_FILENAME = "growth_catchup.json"


class DreamWorker(QThread):
    """后台跑一次睡眠整合。"""

    done = Signal(dict)      # {"actions": [...], "stats": {...}, "raw": "..."}
    failed = Signal(str)

    def __init__(self, prompt, cfg):
        super().__init__()
        self.prompt = prompt
        self.base_url, self.api_key, self.model = cfg
        self._stop = False

    def request_stop(self):
        self._stop = True

    def run(self):
        try:
            if self._stop:
                return
            from petcore import http_client
            url = (self.base_url or "").rstrip("/") + "/chat/completions"
            body = {
                "model": self.model,
                "messages": [{"role": "user", "content": self.prompt}],
                "temperature": 0.4,
                "max_tokens": 1500,
                "stream": False,
            }
            r = http_client.post_json(url, body, key=(self.api_key or ""),
                                      timeout=DREAM_GEN)
            if r.status_code != 200:
                self.failed.emit("HTTP %s" % r.status_code)
                return
            data = r.json()
            choices = data.get("choices") or []
            if not choices:
                self.failed.emit("无 choices")
                return
            content = ((choices[0].get("message") or {}).get("content") or "")
            self.done.emit({"raw": content})
        except Exception as ex:
            self.failed.emit("%s: %s" % (type(ex).__name__, str(ex)[:80]))


class DreamDomain:
    """睡眠整合 + 层级摘要的领域方法（混入 PetApp）。"""

    # ---------- 状态 ----------

    def _dream_cfg(self):
        """取 Dream 用的 (base, key, model)。

        优先级：
          1. memory_dream_* 独立配置（用户显式指定）
          2. 当前聊天服务
          3. 第一个有 Key 的可用服务（兜底，避免聊天服务挂了 Dream 也废）
        """
        try:
            want = (self.cfg.get("memory_dream_model") or "").strip()
            # 1) 独立配置
            _b = (self.cfg.get("memory_embed_base") or "").strip()
            _k = (self.cfg.get("memory_embed_key") or "").strip()
            if _b and _k and want:
                return _b, _k, want
            # 2) 当前聊天服务
            _b, _k, _m = self._chat_cfg()
            if _b and _k and _m:
                return _b, _k, (want or _m)
            # 3) 兜底：第一个有 Key 的服务
            for svc in (self.cfg.get("chat_services") or []):
                if not isinstance(svc, dict):
                    continue
                keys = svc.get("keys") or []
                models = svc.get("models") or []
                if not keys or not models:
                    continue
                k0 = keys[0]
                kk = k0 if isinstance(k0, str) else (k0.get("key") or "")
                bb = (svc.get("base") or "").strip()
                mm = want or (models[0] if models else "")
                if bb and kk and mm:
                    return bb, kk, mm
            return "", "", ""
        except Exception:
            return "", "", ""

    def dream_enabled(self):
        try:
            return bool((self.cfg.get("features") or {}).get("memory_dream"))
        except Exception:
            return False

    # ---------- 定时检查 ----------

    def start_dream_timer(self):
        """启动周期性检查（应用启动时调一次）。"""
        try:
            if getattr(self, "_dream_timer", None) is not None:
                return
            t = QTimer(self.main_pet) if hasattr(self, "main_pet") else QTimer()
            t.setInterval(CHECK_INTERVAL_MS)
            t.timeout.connect(self._dream_tick)
            t.start()
            self._dream_timer = t
            rt = getattr(self, "_app_runtime", None)
            test_mode = bool(isinstance(rt, dict) and rt.get("TEST_MODE")) or (
                os.environ.get("DFY_TEST_MODE") == "1"
            )
            if test_mode:
                self._daily_growth_catchup()
            else:
                QTimer.singleShot(GROWTH_CATCHUP_DELAY_MS, self._daily_growth_catchup)
            _log.info("[梦境] 定时检查已启动（每 %d 分钟，含成长日志补跑）",
                      CHECK_INTERVAL_MS // 60000)
        except Exception as ex:
            _log.warning("[梦境] 启动定时失败: %s", ex)

    def _dream_tick(self):
        """定时回调：条件满足且不在跑，就整理一次。"""
        try:
            self._daily_growth_catchup()
            if not self.dream_enabled():
                return
            if getattr(self, "_dream_worker", None) is not None:
                return
            now = time.time()
            if now - getattr(self, "_dream_last_ts", 0.0) < DREAM_MIN_GAP:
                return
            from petcore.memory import dream as MD
            mem = getattr(self, "memory", None)
            if mem is None:
                return
            last = (self.cfg.get("memory_last_dream") or "").strip()
            need, reason = MD.should_dream(mem, last)
            if not need:
                return
            _log.info("[梦境] 触发整理：%s", reason)
            self.run_dream(auto=True)
        except Exception as ex:
            _log.warning("[梦境] 定时检查失败: %s: %s", type(ex).__name__, ex)

    # ---------- 成长日志按日补跑 ----------

    def _growth_catchup_path(self, app_dir):
        return os.path.join(app_dir, "data", "state", GROWTH_CATCHUP_FILENAME)

    def _growth_now_parts(self):
        """返回 (ts, today_str, hour)，优先宿主 time 模块以便测试注入。"""
        rt = getattr(self, "_app_runtime", None)
        tm = rt.get("time") if isinstance(rt, dict) else None
        ts = None
        override = getattr(self, "_growth_now_ts", None)
        if override is not None:
            try:
                ts = float(override)
            except (TypeError, ValueError):
                ts = None
        if ts is None and tm is not None and callable(getattr(tm, "time", None)):
            try:
                ts = float(tm.time())
            except (TypeError, ValueError, OSError):
                ts = None
        if ts is None:
            ts = time.time()
        dt = _dt.datetime.fromtimestamp(ts)
        today, hour = dt.strftime("%Y-%m-%d"), dt.hour
        lt = None
        if tm is not None and callable(getattr(tm, "localtime", None)):
            try:
                lt = tm.localtime(ts)
            except TypeError:
                try:
                    lt = tm.localtime()
                except (TypeError, ValueError, OSError):
                    lt = None
            except (ValueError, OSError, OverflowError):
                lt = None
        if lt is not None and all(hasattr(lt, a) for a in ("tm_year", "tm_mon", "tm_mday", "tm_hour")):
            today = "%04d-%02d-%02d" % (int(lt.tm_year), int(lt.tm_mon), int(lt.tm_mday))
            hour = int(lt.tm_hour)
        elif lt is not None and hasattr(lt, "tm_hour"):
            hour = int(lt.tm_hour)
        return ts, today, hour

    def _collect_growth_episodes(self, app_dir, limit=60):
        """从本地聊天记录读取近期对话文本，供人设演化规则提取。"""
        path = os.path.join(app_dir, "data", "chat", "chats.json")
        try:
            with open(path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, ValueError) as exc:
            _log.debug("[成长补跑] 读取聊天记录失败: %s", exc)
            return []
        out = []
        sessions = data.get("sessions") if isinstance(data, dict) else []
        for sess in sessions or []:
            if not isinstance(sess, dict):
                continue
            for msg in sess.get("messages") or []:
                if isinstance(msg, dict):
                    text = str(msg.get("content") or "").strip()
                    if text:
                        out.append(text)
        return out[-limit:]

    def _run_daily_growth_jobs(self, app_dir, ts, today):
        """静默执行自我体检 / 人设演化 / 仪式汇总，只写成长日志不弹气泡。"""
        episodes = self._collect_growth_episodes(app_dir)
        results = {"self_checkup": 0, "persona_evolution": 0, "ritual_digests": {}}
        try:
            from petcore.memory.self_checkup import run_self_checkup
            res = run_self_checkup(
                app_dir, signals={"messages": episodes}, date_str=today, now=ts
            )
            results["self_checkup"] = len((res or {}).get("suggestions") or ())
        except Exception as exc:
            _log.warning("[成长补跑] 自我体检异常（已隔离）: %s: %s", type(exc).__name__, exc)
        try:
            from petcore.memory.growth_journal import GrowthJournal
            from petcore.memory.persona_evolution import (
                evolve_persona_from_episodes,
                format_evolution_journal_notice,
            )
            traits = evolve_persona_from_episodes(app_dir, episodes, now=ts)
            results["persona_evolution"] = len(traits or [])
            if traits:
                notice = format_evolution_journal_notice(traits, date_str=today)
                if notice:
                    GrowthJournal(app_dir).post_message(
                        notice, kind="persona_evolution", ts=ts
                    )
        except Exception as exc:
            _log.warning("[成长补跑] 人设演化异常（已隔离）: %s: %s", type(exc).__name__, exc)
        try:
            from petcore.memory.ritual_digest import run_ritual_digests_safe
            results["ritual_digests"] = run_ritual_digests_safe(
                app_dir, date_str=today, now_ts=ts
            )
        except Exception as exc:
            _log.warning("[成长补跑] 仪式汇总异常（已隔离）: %s: %s", type(exc).__name__, exc)
        return results

    def _run_daily_growth_catchup_worker(self, app_dir, ts, today):
        try:
            self._run_daily_growth_jobs(app_dir, ts, today)
            path = self._growth_catchup_path(app_dir)
            if not json_store.save(path, {"last_date": today, "last_ts": ts}):
                _log.warning("[成长补跑] 写入状态失败: %s", path)
        except Exception as exc:
            _log.warning("[成长补跑] 后台任务异常（已隔离）: %s: %s", type(exc).__name__, exc)
        finally:
            self._growth_catchup_running = False

    def _daily_growth_catchup(self):
        """每日成长日志补跑：跨日或 20 点后首次检查时静默执行，同日不重复。"""
        try:
            if getattr(self, "_growth_catchup_running", False):
                return False
            rt = getattr(self, "_app_runtime", None)
            app_dir = str(rt.get("APP_DIR") or "") if isinstance(rt, dict) else ""
            if not app_dir:
                return False
            ts, today, hour = self._growth_now_parts()
            path = self._growth_catchup_path(app_dir)
            state = json_store.load(path, {})
            if not isinstance(state, dict):
                state = {}
            last_date = str(state.get("last_date") or "").strip()
            if last_date == today:
                return False
            missed_prev = bool(last_date) and last_date < today
            if hour < GROWTH_CATCHUP_EVENING_HOUR and not missed_prev:
                return False
            self._growth_catchup_running = True
            test_mode = bool(isinstance(rt, dict) and rt.get("TEST_MODE")) or (
                os.environ.get("DFY_TEST_MODE") == "1"
            )
            if test_mode:
                self._run_daily_growth_catchup_worker(app_dir, ts, today)
            else:
                th = threading.Thread(
                    target=self._run_daily_growth_catchup_worker,
                    args=(app_dir, ts, today),
                    name="growth-catchup",
                    daemon=True,
                )
                th.start()
            return True
        except Exception as exc:
            self._growth_catchup_running = False
            _log.warning("[成长补跑] 检查失败: %s: %s", type(exc).__name__, exc)
            return False

    # ---------- 手动触发 ----------

    def run_dream(self, auto=False):
        """跑一次睡眠整合。返回是否成功启动。"""
        try:
            if getattr(self, "_dream_worker", None) is not None:
                _log.info("[梦境] 已在整理中，跳过")
                return False
            mem = getattr(self, "memory", None)
            if mem is None:
                return False
            items = [m for m in mem.active_items()
                     if m.get("source") == "auto"]
            if not items:
                _log.info("[梦境] 没有需要整理的自动记忆")
                if not auto:
                    self.say_main("脑子里没什么要整理的～")
                return False

            base, key, model = self._dream_cfg()
            if not (base and key and model):
                _log.info("[梦境] 没有可用模型，跳过")
                return False

            from petcore.memory import dream as MD
            prompt = MD.build_prompt(items)
            w = DreamWorker(prompt, (base, key, model))
            w.done.connect(self._dream_on_done)
            w.failed.connect(self._dream_on_fail)
            self._dream_worker = w
            self._dream_last_ts = time.time()
            w.start()
            if not auto:
                self.say_main("我去睡一会儿…")
            return True
        except Exception as ex:
            _log.warning("[梦境] 启动失败: %s: %s", type(ex).__name__, ex)
            return False

    # ---------- 结果处理 ----------

    def _dream_on_done(self, payload):
        try:
            self._dream_worker = None
            raw = (payload or {}).get("raw") or ""
            from petcore.memory import dream as MD
            actions, err = MD.parse_actions(raw)
            if err:
                _log.info("[梦境] 解析失败（忽略）: %s", err)
                return
            if not actions:
                _log.info("[梦境] 没有需要整理的内容")
                self._mark_dream_done()
                return
            stats = MD.apply_actions(self.memory, actions)
            _log.info("[梦境] 完成：%s", json.dumps(stats, ensure_ascii=False))
            self._mark_dream_done()
            self._dream_after_actions(stats)
        except Exception as ex:
            _log.warning("[梦境] 处理结果失败: %s: %s", type(ex).__name__, ex)

    def _dream_on_fail(self, msg):
        self._dream_worker = None
        _log.info("[梦境] 失败（忽略）: %s", msg)

    def _mark_dream_done(self):
        try:
            self.cfg["memory_last_dream"] = _dt.date.today().isoformat()
            self.save_cfg()
        except Exception:
            pass

    def _dream_after_actions(self, stats):
        """整理完成后：更新层级摘要 + 给用户一句反馈。"""
        try:
            n = sum(int(v) for v in (stats or {}).values())
            if n <= 0:
                return
            self.build_digests()
            bits = []
            if stats.get("merged"):
                bits.append("合并了 %d 组" % stats["merged"])
            if stats.get("deleted"):
                bits.append("淡忘了 %d 条" % stats["deleted"])
            if stats.get("softened"):
                bits.append("模糊了 %d 条" % stats["softened"])
            if stats.get("promoted"):
                bits.append("记住了 %d 条重要的" % stats["promoted"])
            if bits:
                msg = "睡醒了…" + "，".join(bits)
                self.say_main(msg)
                self._maybe_speak_dream(msg)
        except Exception as ex:
            _log.warning("[梦境] 后续处理失败: %s", ex)

    def _maybe_speak_dream(self, msg):
        """梦境睡醒轻声反馈（受免打扰、语音自动播与翻唱互斥保护）。"""
        if not msg or self._app_runtime.get("TEST_MODE"):
            return
        try:
            in_dnd = getattr(self, "_in_dnd", None)
            if callable(in_dnd) and in_dnd():
                return
            vcfg = self.voice_cfg()
            if not (vcfg.get("enabled") and vcfg.get("chat_voice_autoplay", True)):
                return
            cw = getattr(self, "chat_window", None) or getattr(self, "chat_win", None)
            if cw is not None and getattr(cw, "_cover_session_id", None):
                return
            self.speak_voice(msg)
        except Exception:
            pass

    # ---------- 层级摘要 ----------

    def build_digests(self):
        """生成日/周/月三层摘要（不调模型，纯本地归并）。

        说明：真正的模型压缩留给 Dream 流程；这里做的是「把整理后的记忆
        按时间归组，取每组的代表文本」，保证 prompt 里能有一份稳定印象。
        """
        try:
            from petcore.memory import digest as DG
            mem = getattr(self, "memory", None)
            if mem is None:
                return False
            app_dir = self._app_runtime["APP_DIR"]
            data = DG.load(app_dir)
            items = mem.active_items()

            # 日层：每组取前 8 条文本
            for key, group in DG.group_items(items, "day").items():
                texts = [m.get("text") or "" for m in group[:8]]
                DG.upsert(data, "day", key, "\n".join(
                    t for t in texts if t), refs=[m.get("id") for m in group])

            # 周层：由日层拼
            week_groups = DG.group_items(items, "week")
            for key, group in week_groups.items():
                texts = [m.get("text") or "" for m in group[:12]]
                DG.upsert(data, "week", key, "\n".join(
                    t for t in texts if t), refs=[m.get("id") for m in group])

            # 月层：由周层拼（最上层，进 prompt）
            month_groups = DG.group_items(items, "month")
            for key, group in month_groups.items():
                texts = [m.get("text") or "" for m in group[:15]]
                DG.upsert(data, "month", key, "\n".join(
                    t for t in texts if t), refs=[m.get("id") for m in group])

            DG.prune(data)
            DG.save(app_dir, data)
            _log.info("[摘要] 已更新：日%d 周%d 月%d",
                      len(data.get("day") or {}), len(data.get("week") or {}),
                      len(data.get("month") or {}))
            return True
        except Exception as ex:
            _log.warning("[摘要] 生成失败: %s: %s", type(ex).__name__, ex)
            return False

    def digest_text(self):
        """取可注入 prompt 的长期印象文本（空串 = 没有）。"""
        try:
            from petcore.memory import digest as DG
            app_dir = self._app_runtime["APP_DIR"]
            return DG.render(DG.load(app_dir))
        except Exception:
            return ""

    # ---------- 犯困提示 ----------
