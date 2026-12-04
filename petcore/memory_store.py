# -*- coding: utf-8 -*-
"""长期记忆存储、相关性与稳定提示词拼接；不依赖 Qt 窗口或主入口。"""
import json
import logging
import os
import re
import shutil
import time

from petcore import json_store
from petcore.consts import log


class MemoryStore:
    """长期记忆：memory.json，按 id 顺序稳定拼接进 system 消息（改了才会让前缀缓存失效）

    每条记忆字段：
      id / text / time             —— 原有字段
      source                       —— manual（用户手动）/ auto（模型自动提取）
      strength                     —— 固定 1.0（保留字段，衰减不再依赖它）
      last_access                  —— 衰减基准（写入时间或最后一次被提到的时间）
      mention_count                —— 被再次提到的次数，用来延长半衰期
      origin_session / origin_time —— 自动记忆的来源会话与时间
    """

    MAX_AUTO = 200              # 自动记忆条数上限
    BASE_HALFLIFE_DAYS = 7.0    # 基础半衰期（天）
    MAX_HALFLIFE_DAYS = 28.0    # 半衰期上限（天）
    DECAY_THRESHOLD = 0.15      # 保留率低于此值不再注入（但不删除）
    MAX_INJECT = 15             # 每次最多注入多少条（旧逻辑，保留兼容）
    MAX_RELEVANT = 5            # 每轮按相关性最多追加几条

    # ---------- 短期心事（kind="mood"）----------
    KIND_FACT = "fact"          # 长期事实（默认）
    KIND_MOOD = "mood"          # 短期心事：短半衰期、限时注入
    MOOD_HALFLIFE_DAYS = 0.167  # 4 小时 = 0.167 天，情绪残留远短于事实
    MOOD_MAX_KEEP = 5           # 最多保留几条（超出删最旧）
    MOOD_INJECT_WINDOW_MS = 6 * 3600 * 1000.0   # 只在最近 6 小时内注入
    MOOD_MAX_INJECT = 2         # 每次最多注入 2 条，避免刷屏

    def __init__(self, path):
        self.path = path
        self.items = []
        self.next_id = 1
        self._save_blocked = False
        self._block_cache_day = None
        self._block_cache = ""
        self.load()

    # ---------- 时间工具 ----------

    @staticmethod
    def now_str():
        return time.strftime("%Y-%m-%d %H:%M:%S")

    @staticmethod
    def parse_ts(s):
        """把 'YYYY-MM-DD HH:MM:SS' 解析成 time.struct_time；失败返回 None。"""
        try:
            return time.strptime(str(s or "").strip(), "%Y-%m-%d %H:%M:%S")
        except Exception:
            return None

    @classmethod
    def day_index(cls, ts):
        """把 struct_time 折成「自然日序号」，用于按天取整。"""
        return int(time.mktime((ts.tm_year, ts.tm_mon, ts.tm_mday,
                                0, 0, 0, 0, 0, -1)) // 86400)

    # ---------- 读写 ----------

    @classmethod
    def normalize(cls, m):
        """补齐缺失字段（兼容老数据），返回规范化 dict。"""
        text = str(m.get("text") or "").strip()
        src = str(m.get("source") or "manual").strip().lower()
        if src not in ("manual", "auto"):
            src = "manual"
        t0 = str(m.get("time") or "").strip() or cls.now_str()
        last = str(m.get("last_access") or "").strip() or t0
        try:
            mc = int(m.get("mention_count") or 0)
        except Exception:
            mc = 0
        # event_date：有明确日期的事件（YYYY-MM-DD），记忆回访用
        ed = str(m.get("event_date") or "").strip()
        if len(ed) != 10 or ed[4] != "-" or ed[7] != "-":
            ed = ""
        # kind：fact（长期事实，默认）/ mood（短期心事）；老数据无此字段 → fact
        kind = str(m.get("kind") or cls.KIND_FACT).strip().lower()
        if kind not in (cls.KIND_FACT, cls.KIND_MOOD):
            kind = cls.KIND_FACT
        # embedding：语义检索用，惰性计算并缓存；老数据没有此字段
        emb = m.get("embedding")
        if not isinstance(emb, list):
            emb = None
        # superseded_by：被哪条新记忆取代（冲突处理，保留历史可查）
        try:
            sb = int(m.get("superseded_by") or 0) or None
        except Exception:
            sb = None
        return {
            "id": int(m.get("id") or 0),
            "text": text,
            "time": t0,
            "source": src,
            "kind": kind,
            "strength": 1.0,
            "last_access": last,
            "mention_count": max(0, mc),
            "origin_session": m.get("origin_session") or None,
            "origin_time": m.get("origin_time") or None,
            "event_date": ed,
            "revisit_done": bool(m.get("revisit_done", False)),
            "pinned": bool(m.get("pinned", False)),
            "embedding": emb,
            "superseded_by": sb,
            "digest_level": str(m.get("digest_level") or "").strip(),
        }

    def load(self):
        self._save_blocked = False
        try:
            if os.path.exists(self.path):
                with open(self.path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                if not isinstance(data, dict):
                    raise ValueError("memory.json 顶层不是对象")
                items = data.get("memories", [])
                if items is None:
                    items = []
                if not isinstance(items, list):
                    raise ValueError("memory.json memories 不是列表")
                self.items = [self.normalize(m) for m in items
                              if isinstance(m, dict)
                              and (m.get("text") or "").strip()]
                for m in self.items:
                    m["id"] = int(m.get("id") or 0)
                max_id = max([m["id"] for m in self.items] or [0])
                self.next_id = max(int(data.get("next_id") or 1), max_id + 1)
        except Exception as ex:
            log("读取 memory.json 失败: %s" % type(ex).__name__, logging.WARNING)
            self._save_blocked = True
            try:
                bak = "%s.corrupt.%s.%s" % (
                    self.path, time.strftime("%Y%m%d_%H%M%S"), time.time_ns())
                with open(self.path, "rb") as src, open(bak, "xb") as dst:
                    shutil.copyfileobj(src, dst)
                self._save_blocked = False
                log("memory.json 损坏，已备份到 %s" % bak, logging.WARNING)
            except Exception as backup_ex:
                log("备份 memory.json 失败，已阻止覆盖保存: %s"
                    % type(backup_ex).__name__, logging.ERROR)
            self.items, self.next_id = [], 1
        self.invalidate_block()

    def save(self):
        if self._save_blocked:
            log("memory.json 原文件尚未备份，跳过保存", logging.ERROR)
            return
        try:
            data = {
                "memories": self.sorted_items(),
                "next_id": self.next_id,
                "version": 2,
                "updated": self.now_str(),
            }
            json_store.save(self.path, data)
        except Exception as ex:
            log("保存 memory.json 失败: %s" % ex, logging.ERROR)
        self.invalidate_block()

    def sorted_items(self):
        return sorted(self.items, key=lambda m: m.get("id", 0))

    def get(self, mem_id):
        for m in self.items:
            if m.get("id") == mem_id:
                return m
        return None

    def auto_items(self):
        """自动提取的长期事实（不含短期心事，心事有自己的容量与清理）。"""
        return [m for m in self.items
                if m.get("source") == "auto" and m.get("kind") != self.KIND_MOOD]

    # ---------- 短期心事（kind="mood"） ----------

    def mood_items(self, now=None):
        """返回当前有效的心事条目（按时间倒序）。

        「有效」= 仍在 6 小时注入窗口内。now 可注入（测试模拟时间推进），
        默认取当前本地时间；也接受 struct_time（便于和 retention 共用）。
        """
        try:
            cur = self._now_ms(now)
            out = []
            for m in self.items:
                if m.get("kind") != self.KIND_MOOD:
                    continue
                ts = self._ts_ms(m)
                if ts is None:
                    continue
                if cur - ts > self.MOOD_INJECT_WINDOW_MS:
                    continue
                out.append(m)
            out.sort(key=lambda m: (-(self._ts_ms(m) or 0), -int(m.get("id") or 0)))
            return out
        except Exception as ex:
            log("[记忆] 计算当前心事失败: %s: %s"
                % (type(ex).__name__, ex), logging.WARNING)
            return []

    def add_mood(self, text, origin_session=None):
        """记一条短期心事（4 小时半衰期，最多保留 5 条，超出删最旧）。"""
        item = self.add(text, source="auto", origin_session=origin_session,
                        kind=self.KIND_MOOD)
        return item

    def _trim_mood(self):
        """心事超过 MOOD_MAX_KEEP 条时删最旧的（按写入时间 / id）。"""
        moods = [m for m in self.items if m.get("kind") == self.KIND_MOOD]
        over = len(moods) - self.MOOD_MAX_KEEP
        if over <= 0:
            return 0
        moods.sort(key=lambda m: (str(m.get("time") or ""), int(m.get("id") or 0)))
        drop = {m.get("id") for m in moods[:over]}
        self.items = [m for m in self.items if m.get("id") not in drop]
        log("[记忆] 短期心事超过 %d 条，清理最旧的 %d 条（id=%s）"
            % (self.MOOD_MAX_KEEP, len(drop), sorted(drop)))
        return len(drop)

    def _ts_ms(self, m):
        """条目的写入时刻（毫秒时间戳）；解析失败返回 None。"""
        ts = self.parse_ts(m.get("time")) or self.parse_ts(m.get("last_access"))
        if ts is None:
            return None
        try:
            return time.mktime(ts) * 1000.0
        except Exception:
            return None

    def _now_ms(self, now=None):
        """now 可传 None / struct_time / 秒级时间戳，统一折成毫秒。"""
        if now is None:
            return time.time() * 1000.0
        if isinstance(now, (int, float)):
            return float(now) * 1000.0
        try:
            return time.mktime(now) * 1000.0
        except Exception:
            return time.time() * 1000.0

    # ---------- 增删改 ----------

    def add(self, text, source="manual", origin_session=None,
            origin_time=None, event_date=None, pinned=False, kind=None,
            cfg=None, dedup=True):
        """新增一条记忆。source: manual（默认）/ auto（自动提取）。

        pinned=True 表示「核心记忆」：每轮必定注入，不看相关性、不衰减。
        kind: fact（默认，长期事实）/ mood（短期心事）；短期心事请优先用 add_mood()。

        cfg：传了才做语义去重（需要 embedding 配置）。不传则跳过，行为与旧版一致。
        dedup：语义去重开关。命中同义记忆时不新增，改为强化那条（mention_count+1）。
        """
        text = (text or "").strip()
        if not text:
            return None

        # ---- 精确去重：完全相同的文本不重复存 ----
        # 语义去重（下面那段）需要 cfg + embedding，没配时整段跳过，
        # 于是「用户喜欢猫」连存三次会得到三条一字不差的记录——
        # 既让 system 提示词膨胀，又浪费 token。
        # 这里用零成本的字符串比对兜底。
        # 注意 reinforce() 只对 source="auto" 生效（手动记忆不参与强化），
        # 所以手动记忆命中时直接返回原条目、不新增即可。
        if dedup:
            try:
                for _it in self.items:
                    if (_it.get("text") or "").strip() != text:
                        continue
                    if _it.get("source") == "auto":
                        self.reinforce(_it.get("id"), text=None)
                    log("[记忆] 文本完全相同（id=%s），跳过新增"
                        % _it.get("id"))
                    return self.get(_it.get("id"))
            except Exception as ex:
                log("[记忆] 精确去重失败（继续新增）: %s: %s"
                    % (type(ex).__name__, ex), logging.WARNING)

        # ---- 语义去重：同一件事只留一条，重复出现算强化 ----
        if dedup and cfg:
            try:
                dup_id = self._find_duplicate(text, cfg)
                if dup_id is not None:
                    self.reinforce(dup_id, text=None)
                    log("[记忆] 语义重复（id=%s），已改为强化而非新增" % dup_id)
                    return self.get(dup_id)
            except Exception as ex:
                log("[记忆] 去重检查失败（继续新增）: %s: %s"
                    % (type(ex).__name__, ex), logging.WARNING)

        now = self.now_str()
        src = "auto" if source == "auto" else "manual"
        ed = str(event_date or "").strip()
        if len(ed) != 10 or ed[4] != "-" or ed[7] != "-":
            ed = ""
        kd = str(kind or self.KIND_FACT).strip().lower()
        if kd not in (self.KIND_FACT, self.KIND_MOOD):
            kd = self.KIND_FACT
        item = {
            "id": self.next_id,
            "text": text,
            "time": now,
            "source": src,
            "kind": kd,
            "strength": 1.0,
            "last_access": now,
            "mention_count": 0,
            "origin_session": origin_session,
            "origin_time": (origin_time or now) if src == "auto" else None,
            "event_date": ed,
            "revisit_done": False,
            "pinned": bool(pinned),
            "embedding": None,
            "superseded_by": None,
            "digest_level": "",
        }
        # 新条目立即算一次向量（异步性由调用方决定；这里失败不阻塞）
        if cfg:
            try:
                from petcore import memory_vector as MV
                v = MV.embed_one(cfg, text)
                if v:
                    item["embedding"] = v
            except Exception:
                pass
        self.next_id += 1
        self.items.append(item)
        if src == "auto":
            self.trim_auto()
        if kd == self.KIND_MOOD:
            self._trim_mood()
        self.save()
        return item

    def update(self, mem_id, text):
        text = (text or "").strip()
        if not text:
            return False
        for m in self.items:
            if m.get("id") == mem_id:
                m["text"] = text
                self.save()
                return True
        return False

    def set_pinned(self, mem_id, pinned=True):
        """切换「核心记忆」标记：pinned=True 每轮必带，不看相关性。"""
        try:
            for m in self.items:
                if m.get("id") == mem_id:
                    m["pinned"] = bool(pinned)
                    self.invalidate_block()
                    self.save()
                    return True
        except Exception as ex:
            log("[记忆] 切换核心标记失败: %s: %s"
                % (type(ex).__name__, ex), logging.WARNING)
        return False

    def pending_revisits(self, today_str=None):
        """返回今天该回访的记忆（每条最多回访一次）。

        规则：
          - 只取 source=auto 且 event_date 非空、revisit_done=False
          - 事件当天 或 事件第二天（问「昨天怎么样」）
        """
        import datetime as _dt
        try:
            today = today_str or _dt.date.today().isoformat()
            d0 = _dt.date.fromisoformat(today)
        except Exception:
            return []
        out = []
        for m in self.sorted_items():
            if m.get("source") != "auto":
                continue
            if m.get("revisit_done"):
                continue
            ed = (m.get("event_date") or "").strip()
            if not ed:
                continue
            try:
                d = _dt.date.fromisoformat(ed)
            except Exception:
                continue
            delta = (d0 - d).days
            if delta in (0, 1):
                out.append(m)
        return out

    def mark_revisited(self, mem_id):
        """标记已回访（每条最多一次）。"""
        m = self.get(mem_id)
        if m is None:
            return False
        m["revisit_done"] = True
        self.save()
        return True

    # ---------- 语义能力（方案 A） ----------

    def _candidates_with_vec(self, cfg, exclude_id=None, ensure=True):
        """取出 [(id, text, embedding)]，必要时补齐缺失的向量。

        ensure=True 时会为没有向量的条目补算（一次批量请求）。
        """
        out = []
        need = []
        for m in self.sorted_items():
            mid = m.get("id")
            if exclude_id is not None and mid == exclude_id:
                continue
            v = m.get("embedding")
            if isinstance(v, list) and v:
                out.append((mid, m.get("text") or "", v))
            elif ensure:
                need.append(m)
        if need and cfg:
            try:
                from petcore import memory_vector as MV
                vecs = MV.embed_texts(cfg, [m.get("text") or "" for m in need])
                for m, v in zip(need, vecs):
                    if v:
                        m["embedding"] = v
                        out.append((m.get("id"), m.get("text") or "", v))
                if any(v for v in vecs):
                    self.save()
            except Exception as ex:
                log("[记忆] 补算向量失败: %s: %s"
                    % (type(ex).__name__, ex), logging.WARNING)
        return out

    def _find_duplicate(self, text, cfg):
        """语义查重：返回最相似的已有记忆 id，无则 None。"""
        try:
            from petcore import memory_vector as MV
            if not MV.available(cfg):
                return None
            cands = self._candidates_with_vec(cfg, ensure=True)
            if not cands:
                return None
            did, score = MV.best_match(cfg, text, cands)
            if did is not None:
                log("[记忆] 语义查重命中 id=%s 相似度=%.3f" % (did, score))
            return did
        except Exception:
            return None

    def semantic_relevant(self, query, cfg, limit=5):
        """语义相关检索：返回按相似度降序的 [记忆 dict]。

        与 relevant_items 的区别：这个走向量，能命中「换个说法」的内容。
        两者都不排除 core（由调用方去重）。
        """
        try:
            from petcore import memory_vector as MV
            if not MV.available(cfg):
                return []
            cands = self._candidates_with_vec(cfg, ensure=True)
            if not cands:
                return []
            ranked = MV.rank_by_similarity(cfg, query, cands)
            out = []
            for mid, score in ranked:
                if score < MV.RELEVANT_THRESHOLD:
                    break
                m = self.get(mid)
                if m and not m.get("superseded_by"):
                    out.append(m)
                if len(out) >= limit:
                    break
            return out
        except Exception as ex:
            log("[记忆] 语义检索失败: %s: %s"
                % (type(ex).__name__, ex), logging.WARNING)
            return []

    def supersede(self, old_id, new_id):
        """冲突处理：旧记忆标记为「已被新记忆取代」，保留可查但不注入。"""
        m = self.get(old_id)
        if m is None or old_id == new_id:
            return False
        m["superseded_by"] = int(new_id)
        m["last_access"] = self.now_str()
        self.save()
        log("[记忆] #%s 已被 #%s 取代（保留历史）" % (old_id, new_id))
        return True

    def active_items(self):
        """未被取代的记忆（注入与检索都只该用这些）。"""
        return [m for m in self.sorted_items() if not m.get("superseded_by")]

    def reinforce(self, mem_id, text=None):
        """自动记忆被再次提到：mention_count +1、last_access 刷新。

        只对 source == "auto" 的条目生效；手动记忆不参与强化。
        """
        m = self.get(mem_id)
        if m is None or m.get("source") != "auto":
            return False
        t = (text or "").strip()
        if t:
            m["text"] = t
        m["mention_count"] = int(m.get("mention_count") or 0) + 1
        m["last_access"] = self.now_str()
        self.save()
        return True

    def remove(self, mem_id):
        before = len(self.items)
        self.items = [m for m in self.items if m.get("id") != mem_id]
        if len(self.items) != before:
            self.save()
            return True
        return False

    # ---------- 自动记忆容量 ----------

    def trim_auto(self):
        """自动记忆超过上限时，先清理最淡（保留率最低）的条目。"""
        autos = self.auto_items()
        over = len(autos) - self.MAX_AUTO
        if over <= 0:
            return 0
        autos.sort(key=lambda m: self.retention(m))
        drop = {m.get("id") for m in autos[:over]}
        self.items = [m for m in self.items if m.get("id") not in drop]
        log("[记忆] 自动记忆超过 %d 条，清理最淡的 %d 条（id=%s）"
            % (self.MAX_AUTO, len(drop), sorted(drop)))
        return len(drop)

    # ---------- 遗忘曲线 ----------

    def halflife_days(self, m):
        """半衰期：7 × (1 + 0.5 × mention_count)，上限 28 天。

        例外：kind="mood" 的短期心事走固定 4 小时（0.167 天），
        情绪残留不会像事实那样按天级衰减，也不再被 mention_count 延长。
        """
        if m.get("kind") == self.KIND_MOOD:
            return self.MOOD_HALFLIFE_DAYS
        if m.get("source") != "auto":
            return float("inf")
        try:
            mc = int(m.get("mention_count") or 0)
        except Exception:
            mc = 0
        return min(self.MAX_HALFLIFE_DAYS,
                   self.BASE_HALFLIFE_DAYS * (1.0 + 0.5 * mc))

    def retention(self, m, now=None):
        """保留率 R ∈ (0, 1]。手动记忆恒为 1.0（永不衰减）。

        now 可注入（测试用），默认取当前本地时间。
        按自然日取整，因此同一天内结果恒定。
        例外：kind="mood" 的短期心事按**连续时间**算（半衰期只有 4 小时，
        按天取整会让它在当天内恒为 1.0，短半衰期就没意义了）。
        """
        if m.get("kind") == self.KIND_MOOD:
            ts = self.parse_ts(m.get("time")) or self.parse_ts(m.get("last_access"))
            if ts is None:
                return 1.0
            try:
                days = max(0.0, (self._now_ms(now) - self._ts_ms(m)) / 86400000.0)
                hl = self.MOOD_HALFLIFE_DAYS
                if hl <= 0:
                    return 1.0
                return 0.5 ** (days / hl)
            except Exception:
                return 1.0
        if m.get("source") != "auto":
            return 1.0
        ts = self.parse_ts(m.get("last_access")) or self.parse_ts(m.get("time"))
        if ts is None:
            return 1.0
        try:
            cur = now or time.localtime()
            days = max(0, self.day_index(cur) - self.day_index(ts))
            hl = self.halflife_days(m)
            if hl <= 0 or hl == float("inf"):
                return 1.0
            return 0.5 ** (days / hl)
        except Exception:
            return 1.0

    def invalidate_block(self):
        self._block_cache_day = None
        self._block_cache = ""

    def inject_items(self, now=None):
        """挑出本轮要注入的记忆，按保留率降序。

        - 手动记忆永不衰减，恒为 1.0，排在最前（按 id）
        - 自动记忆低于 DECAY_THRESHOLD 不注入（但不删除）
        - 最多 MAX_INJECT 条
        - kind="mood" 的短期心事单独处理：只在最近 6 小时内、最多 2 条，
          并且**排在 fact 之后**（避免心事挤掉长期事实、也不刷屏）
        """
        try:
            now = now or time.localtime()
            cur_ms = self._now_ms(now)
            scored = []
            for m in self.sorted_items():
                if m.get("kind") == self.KIND_MOOD:
                    continue        # 心事走下面独立通道
                r = self.retention(m, now)
                if r < self.DECAY_THRESHOLD:
                    continue
                scored.append((r, m))
            # 保留率降序；同率时手动优先、再按 id 稳定排序
            scored.sort(key=lambda x: (-x[0],
                                      0 if x[1].get("source") == "manual" else 1,
                                      x[1].get("id", 0)))
            facts = [m for _r, m in scored[:self.MAX_INJECT]]
            return facts + self._mood_inject_pick(cur_ms, self.MOOD_MAX_INJECT)
        except Exception as ex:
            log("[记忆] 计算注入列表失败: %s: %s"
                % (type(ex).__name__, ex), logging.WARNING)
            return [m for m in self.sorted_items()
                    if m.get("kind") != self.KIND_MOOD]

    def _mood_inject_pick(self, cur_ms, limit):
        """近期心事：最近 6 小时内、按时间倒序取前 limit 条。"""
        out = []
        try:
            for m in self.items:
                if m.get("kind") != self.KIND_MOOD:
                    continue
                ts = self._ts_ms(m)
                if ts is None:
                    continue
                if cur_ms - ts > self.MOOD_INJECT_WINDOW_MS:
                    continue
                out.append((ts, int(m.get("id") or 0), m))
            out.sort(key=lambda x: (-x[0], -x[1]))
            return [m for _ts, _id, m in out[:max(0, int(limit))]]
        except Exception as ex:
            log("[记忆] 计算近期心事失败: %s: %s"
                % (type(ex).__name__, ex), logging.WARNING)
            return []

    # ---------- 相关性打分（方案 B） ----------

    # 中文虚词/高频字，不参与相关性（否则「的」「了」会命中一切）
    _STOP_CHARS = set(
        "的了是在我有和就不人都一个上也很到说要去你会着没有看好自己这"
        "里么什么那为与但而或及等被把从对向让给还又再已经过")
    _STOP_WORDS = (
        "什么", "怎么", "为什么", "可以", "这个", "那个", "一下", "现在",
        "还是", "就是", "但是", "因为", "所以", "然后", "如果", "虽然",
        "我们", "你们", "他们", "自己", "时候", "东西", "事情")

    @classmethod
    def _tokens(cls, text):
        """把文本切成相关性候选词（子串匹配用）。

        策略：去停用词 → 只留中文/字母/数字 → 按空白切段。
        每段保留：整段 + 所有 2~4 字滑窗。
        滑窗只用于「查询侧」，记忆侧用整段匹配即可（见 relevance）。
        """
        try:
            s = str(text or "")
            for w in cls._STOP_WORDS:
                s = s.replace(w, " ")
            s = re.sub(r"[^\u4e00-\u9fa5A-Za-z0-9]+", " ", s)
            out = set()
            for chunk in s.split():
                low = chunk.lower()
                if len(low) < 2:
                    continue
                out.add(low)
                # 中文段：滑窗切 2~4 字，覆盖「白屏」这类词
                if re.search(r"[\u4e00-\u9fa5]", chunk):
                    n = len(chunk)
                    for size in (2, 3, 4):
                        for i in range(n - size + 1):
                            out.add(chunk[i:i + size].lower())
            return out
        except Exception:
            return set()

    @classmethod
    def relevance(cls, m, query_tokens):
        """记忆与当前问题的相关性 ∈ [0, 1]。

        记忆侧用**整段子串匹配**：
        查询里的每个候选词，只要作为子串出现在记忆原文里就算命中。
        分数 = 命中词数 / 查询词数。
        """
        if not query_tokens:
            return 0.0
        try:
            raw = str(m.get("text") or "").lower()
            if not raw:
                return 0.0
            hit = sum(1 for t in query_tokens if t and t in raw)
            return hit / float(len(query_tokens))
        except Exception:
            return 0.0

    @classmethod
    def query_tokens(cls, text):
        """查询侧词表：整段 + 2 字滑窗，去掉纯虚词组合。

        比 _tokens 窄：只取 2 字和整段，避免「屏怎」「怎么解」这类跨词噪音
        稀释命中率。
        """
        try:
            s = str(text or "")
            for w in cls._STOP_WORDS:
                s = s.replace(w, " ")
            s = re.sub(r"[^\u4e00-\u9fa5A-Za-z0-9]+", " ", s)
            out = set()
            for chunk in s.split():
                low = chunk.lower()
                if len(low) < 2:
                    continue
                out.add(low)
                if re.search(r"[\u4e00-\u9fa5]", chunk) and len(chunk) >= 3:
                    for i in range(len(chunk) - 1):
                        bg = chunk[i:i + 2]
                        # 两字都非虚词才算有效词
                        if not (set(bg) & cls._STOP_CHARS):
                            out.add(bg.lower())
            return out
        except Exception:
            return set()

    def core_items(self, now=None):
        """核心记忆：手动记忆 + pinned 标记，按 id 稳定排序（前缀缓存稳定）。

        短期心事（kind="mood"）不参与核心块，走 block() 末尾的【此刻的心情】。
        """
        try:
            out = []
            for m in self.sorted_items():
                if m.get("kind") == self.KIND_MOOD:
                    continue
                if m.get("source") != "auto" or m.get("pinned"):
                    out.append(m)
            return out
        except Exception:
            return []

    def relevant_items(self, query, now=None, limit=None):
        """相关记忆：按 (相关性 × 保留率) 排序，排除已在核心里的。

        短期心事不参与（走 inject/block 的心事通道），避免与事实混排。
        """
        try:
            limit = limit if limit is not None else self.MAX_RELEVANT
            now = now or time.localtime()
            qt = self.query_tokens(query)
            if not qt:
                return []
            core_ids = {m.get("id") for m in self.core_items(now)}
            scored = []
            for m in self.sorted_items():
                if m.get("kind") == self.KIND_MOOD:
                    continue
                if m.get("id") in core_ids:
                    continue
                r = self.retention(m, now)
                if r < self.DECAY_THRESHOLD:
                    continue
                rel = self.relevance(m, qt)
                if rel <= 0:
                    continue
                scored.append((rel * r, rel, m))
            scored.sort(key=lambda x: (-x[0], -x[1], x[2].get("id", 0)))
            return [m for _s, _r, m in scored[:limit]]
        except Exception as ex:
            log("[记忆] 计算相关记忆失败: %s: %s"
                % (type(ex).__name__, ex), logging.WARNING)
            return []

    def block(self, now=None, query="", cfg=None, digest_text=""):
        """拼到 system 消息尾部（方案 B：固定块 + 相关块）。

        结构：
          固定块【请长期记住的事】 —— 核心记忆，按 id 排序，同日缓存（前缀稳定）
          相关块【可能相关的旧事】 —— 按 query 相关性重排，追加在末尾（前缀变动）

        前面的固定块保持恒定 → DeepSeek 前缀缓存仍能命中，只有末尾新增部分重算。
        """
        if not self.items:
            return ""
        try:
            cur = now or time.localtime()
            parts = []

            # ---- 长期印象：层级摘要（最稳定，放最前面）----
            _dg = (digest_text or "").strip()
            if _dg:
                parts.append("\n\n" + _dg)

            # ---- 固定块：核心记忆（同日缓存，前缀稳定）----
            core = self.core_items(cur)
            if core:
                lines = "\n".join("- " + (m.get("text") or "").strip()
                                  for m in core)
                parts.append("\n\n【请长期记住的事】\n" + lines)

            # ---- 相关块：按当前问题重排（不缓存，追加在末尾）----
            # 优先语义检索（能命中换个说法），无向量能力时回落到字符串匹配
            if query:
                rel = []
                if cfg:
                    try:
                        from petcore import memory_vector as MV
                        if MV.available(cfg):
                            rel = self.semantic_relevant(
                                query, cfg, limit=self.MAX_RELEVANT)
                    except Exception:
                        rel = []
                if not rel:
                    rel = self.relevant_items(query, cur)
                if rel:
                    lines = "\n".join("- " + (m.get("text") or "").strip()
                                      for m in rel)
                    parts.append("\n\n【可能相关的旧事】\n" + lines)

            # ---- 心事块：短期情绪残留（最多 2 条、只取 6 小时内），排在 fact 之后----
            moods = self._mood_inject_pick(self._now_ms(cur), self.MOOD_MAX_INJECT)
            if moods:
                lines = "\n".join("- " + (m.get("text") or "").strip()
                                  for m in moods)
                parts.append("\n\n【此刻的心情】\n" + lines)

            return "".join(parts)
        except Exception as ex:
            log("[记忆] 生成 block 失败: %s: %s"
                % (type(ex).__name__, ex), logging.WARNING)
            lines = "\n".join("- " + (m.get("text") or "").strip()
                              for m in self.sorted_items())
            return "\n\n【请长期记住的事】\n" + lines

    def system_content(self, base, query="", cfg=None, digest_text=""):
        return base + self.block(query=query, cfg=cfg,
                                 digest_text=digest_text)
