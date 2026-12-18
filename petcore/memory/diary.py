# -*- coding: utf-8 -*-
"""按天沉淀的日记摘要；纯文件 I/O，不依赖 Qt、不调模型、不发网络。

设计取舍：
  - 由程序拼接，不让模型生成 —— 素材本身就是记忆原文，过一遍模型只会
    引入幻觉，还白烧 token。
  - 素材只取 memory_store 里 time 落在同一天的条目，按 kind 分成
    「片段（fact）」与「心事（mood）」两节，顺序按时间正序。
  - 不主动触发：只提供 write_today()，何时写由调用方决定。
  - 保留最近 30 天，更旧的交给 cleanup()。今天没有内容就不落文件。
"""
import datetime
import logging
import os

_logger = logging.getLogger("dafeiyu")

KIND_FACT = "fact"          # 长期事实（与 MemoryStore.KIND_FACT 一致）
KIND_MOOD = "mood"          # 短期心事（与 MemoryStore.KIND_MOOD 一致）
DAY_FMT = "%Y-%m-%d"
KEEP_DAYS = 30              # 日记保留天数

FACT_HEAD = "## 今天的片段"
MOOD_HEAD = "## 留下的心事"


def _log(msg, level=logging.WARNING):
    try:
        _logger.log(level, msg)
    except Exception:
        pass


def _valid_day(day):
    """'YYYY-MM-DD' 且是真实日期 → 返回它本身，否则返回空串。

    先判类型：`len(None)` / `len(123)` 会抛 TypeError，
    而调用方（日记读盘）拿到的可能是任意脏值。
    """
    if not isinstance(day, str):
        return ""
    if len(day) != 10 or day[4] != "-" or day[7] != "-":
        return ""
    try:
        datetime.date.fromisoformat(day)
        return day
    except (TypeError, ValueError):
        return ""


class Diary:
    """按天沉淀的记忆摘要。纯文件 I/O，不依赖 Qt、不调模型。

    文件落在 <app_dir>/memory/diary/YYYY-MM-DD.md，人可读的 Markdown。
    """

    def __init__(self, app_dir):
        """日记目录：<app_dir>/memory/diary/"""
        root = str(app_dir or "").strip()
        if not root:
            raise ValueError("Diary 需要 app_dir，不能为空")
        self.dir = os.path.join(root, "memory", "diary")

    # ---------- 日期 ----------

    @classmethod
    def _norm_day(cls, day):
        """date / datetime / 'YYYY-MM-DD' / 'YYYY-MM-DD HH:MM:SS' → 日期串。

        缺省或解析失败都退回本地时间的今天（桌宠不因参数脏而崩）。
        """
        if day is None:
            return datetime.date.today().strftime(DAY_FMT)
        if isinstance(day, datetime.datetime):
            return day.strftime(DAY_FMT)
        if isinstance(day, datetime.date):
            return day.strftime(DAY_FMT)
        try:
            got = _valid_day(str(day).strip()[:10])
        except Exception:
            got = ""
        if got:
            return got
        _log("[日记] 日期参数无法识别（%r），按今天处理" % (day,), logging.DEBUG)
        return datetime.date.today().strftime(DAY_FMT)

    @staticmethod
    def _hhmm(stamp):
        """从 'YYYY-MM-DD HH:MM:SS' 里取 'HH:MM'；没有时间部分返回空串。"""
        if len(stamp) >= 16 and stamp[10] == " " and stamp[13] == ":":
            hm = stamp[11:16]
            if hm[:2].isdigit() and hm[3:].isdigit():
                return hm
        return ""

    # ---------- 路径与读取 ----------

    def path_for(self, day=None):
        """返回某天的日记文件路径。day 可以是 date 对象或 'YYYY-MM-DD'，缺省今天。"""
        return os.path.join(self.dir, self._norm_day(day) + ".md")

    def read_day(self, day=None):
        """读某天的日记正文。不存在返回空串。"""
        try:
            with open(self.path_for(day), "r", encoding="utf-8") as f:
                return f.read()
        except (OSError, ValueError) as ex:      # ValueError 含 UnicodeDecodeError
            if os.path.exists(self.path_for(day)):
                _log("[日记] 读取日记失败: %s: %s" % (type(ex).__name__, ex))
            return ""

    def days(self, limit=KEEP_DAYS):
        """列出已有日记的日期（倒序）。limit=None 表示不限。"""
        try:
            names = os.listdir(self.dir)
        except OSError:
            return []
        out = []
        for name in names:
            if not name.endswith(".md"):
                continue
            day = _valid_day(name[:-3])
            if day:
                out.append(day)
        out.sort(reverse=True)
        if limit is None:
            return out
        try:
            n = int(limit)
        except (TypeError, ValueError):
            return out
        return out[:n] if n > 0 else []

    # ---------- 素材 ----------

    @classmethod
    def _pick(cls, memory_store, day):
        """从 memory_store 取当天条目，返回 (片段, 心事)。

        片段 = [(HH:MM 或 '', 正文)]，心事 = [正文]；都按时间正序。
        只读 items，不调用 store 的任何写方法。
        """
        facts, moods = [], []
        try:
            items = list(getattr(memory_store, "items", None) or [])
        except Exception as ex:
            _log("[日记] 读取记忆条目失败: %s: %s" % (type(ex).__name__, ex))
            return facts, moods
        for m in items:
            if not isinstance(m, dict):
                continue
            text = " ".join(str(m.get("text") or "").split())    # 压掉换行，保住列表结构
            if not text:
                continue
            stamp = str(m.get("time") or "").strip()
            if not stamp.startswith(day):
                continue
            # 「2026-11-270 ...」这类脏数据不算当天
            if len(stamp) > 10 and stamp[10] != " ":
                continue
            try:
                mid = int(m.get("id") or 0)
            except (TypeError, ValueError):
                mid = 0
            row = (stamp, mid, text)
            kind = str(m.get("kind") or KIND_FACT).strip().lower()
            (moods if kind == KIND_MOOD else facts).append(row)
        facts.sort()
        moods.sort()
        return ([(cls._hhmm(s), t) for s, _i, t in facts],
                [t for _s, _i, t in moods])

    @classmethod
    def _render(cls, day, facts, moods):
        """拼成 Markdown。只有有内容的节才出现。"""
        lines = ["# " + day, ""]
        if facts:
            lines.append(FACT_HEAD)
            for hhmm, text in facts:
                lines.append(("- %s %s" % (hhmm, text)) if hhmm else ("- " + text))
            lines.append("")
        if moods:
            lines.append(MOOD_HEAD)
            for text in moods:
                lines.append("- " + text)
            lines.append("")
        return "\n".join(lines)

    # ---------- 写入 ----------

    def write_today(self, memory_store, now=None):
        """从 memory_store 取出当天的条目，生成当天日记。

        返回 (写入的路径, 条目数)；今天没有内容返回 (None, 0) 且不创建文件。
        now 缺省今天，也可传 date / 'YYYY-MM-DD' 补写某天。
        同一天重复调用是覆盖（幂等），不会追加。
        """
        day = self._norm_day(now)
        facts, moods = self._pick(memory_store, day)
        count = len(facts) + len(moods)
        if count == 0:
            return (None, 0)
        path = os.path.join(self.dir, day + ".md")
        tmp = path + ".tmp"
        try:
            os.makedirs(self.dir, exist_ok=True)
            with open(tmp, "w", encoding="utf-8", newline="\n") as f:
                f.write(self._render(day, facts, moods))
            os.replace(tmp, path)
        except (OSError, ValueError) as ex:
            _log("[日记] 写日记失败: %s: %s" % (type(ex).__name__, ex), logging.ERROR)
            try:
                if os.path.exists(tmp):
                    os.remove(tmp)
            except OSError:
                pass
            return (None, 0)
        return (path, count)

    # ---------- 清理 ----------

    def cleanup(self, keep_days=KEEP_DAYS):
        """删除超过 keep_days 天的日记。返回删除数量。"""
        try:
            keep = int(keep_days)
        except (TypeError, ValueError):
            return 0
        if keep < 0:
            keep = 0
        today = datetime.date.today()
        removed = 0
        for day in self.days(limit=None):
            try:
                age = (today - datetime.date.fromisoformat(day)).days
            except (TypeError, ValueError):
                continue
            if age <= keep:          # 未来的日记（age < 0）同样保留
                continue
            try:
                os.remove(os.path.join(self.dir, day + ".md"))
                removed += 1
            except OSError as ex:
                _log("[日记] 删除旧日记失败（%s）: %s" % (day, type(ex).__name__))
        if removed:
            _log("[日记] 清理超过 %d 天的日记 %d 篇" % (keep, removed), logging.INFO)
        return removed
