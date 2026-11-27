"""screen_dedup.py —「这一屏值不值得再送给视觉模型」的纯逻辑判断。

设计原则（刻意保持纯粹）：
  · 只 import 标准库（hashlib / time / logging）
  · 不依赖 Qt、不发网络请求、不读配置文件
  · 只做判断，不做请求；调用方（screen_vision.analyze_screen）负责截图与调用模型

三件事：
  1. 指纹去重：同一窗口同一画面，ttl 内不重复送视觉模型
  2. 质量评分：从 OCR 结果估信息量（quality_from_ocr）
  3. 指数退避：连续低质量 → 冷却 60s → 120s → 240s → 300s（封顶）

参考思路（不复制代码）：常见的屏幕监听类项目用「内容哈希去重 + Q-score
质量门控 + 指数退避」三层，避免把静止画面反复喂给视觉模型烧钱。
"""

import hashlib
import logging
import time

log = logging.getLogger(__name__)

# 质量低于此值视为「这次白跑了」，累计进退避计数
QUALITY_FAIL = 0.1
# 质量高于此值视为「恢复正常」，退避计数清零
QUALITY_OK = 0.3
# 指纹长度（十六进制位数）
FP_LEN = 16


def _norm(text):
    """把 None / 非字符串 / 空白统一成去空白的字符串。"""
    if not text:
        return ""
    if not isinstance(text, str):
        try:
            text = str(text)
        except Exception:
            return ""
    return " ".join(text.split())


def quality_from_ocr(ocr_text):
    """从 OCR 结果估算信息量（0.0~1.0）。

    参考「Q-score」思路：词汇多样性 + 信息密度 + 重复惩罚。

    · 空文本 / 非字符串        → 0.0
    · 极短（<10 字）           → 按字数线性压低（1 字≈0.03，9 字≈0.22）
    · 偏短（10~19 字）         → 封顶 0.55
    · 全是符号/无意义字符      → 按有意义字符占比重罚
    · 重复词 / 同一字刷屏      → 按重复率扣分
    · 正常文本（≥40 字且多样） → 0.7~1.0

    run_ocr() 的返回是 " | ".join(...)，所以按 | 切段来算多样性。

    注意：调用方只有在 OCR **真的取到文字**时才该用这个分数喂退避——
    OCR 抽不到字（纯图片/视频屏、或 OCR 不可用）不等于「质量差」，
    那种情况应该不记分，否则会误触发冷却。
    """
    try:
        text = _norm(ocr_text)
        if not text:
            return 0.0

        # 1) 切段（OCR 用 " | " 连接；顺手兼容全角竖线、换行、分号）
        raw = text.replace("｜", "|").replace("\n", "|").replace(";", "|")
        segs = [s.strip() for s in raw.split("|")]
        segs = [s for s in segs if s]
        if not segs:
            return 0.0

        chars = sum(len(s) for s in segs)          # 有效字符数（不含分隔符）
        if chars <= 0:
            return 0.0

        # 2) 长度分：40 字左右到顶（再长不再加分，OCR 本身有 max_chars 截断）
        length_score = min(1.0, chars / 40.0)

        # 3) 段多样性：唯一段 / 总段。全是「确定 | 确定 | 确定」→ 低分
        diversity = len(set(segs)) / float(len(segs))

        # 4) 字符多样性：去重字符数 / 总字符数
        compact = text.replace(" ", "")
        if not compact:
            return 0.0
        char_diversity = len(set(compact)) / float(len(compact))

        score = 0.55 * length_score + 0.25 * diversity + 0.20 * char_diversity

        # 5) 重复惩罚：最高频字符占比过高（「哈哈哈哈」刷屏）→ 重罚
        freq = {}
        for ch in compact:
            freq[ch] = freq.get(ch, 0) + 1
        max_ratio = max(freq.values()) / float(len(compact))
        if max_ratio > 0.2:
            score *= max(0.3, 1.0 - (max_ratio - 0.2) * 1.5)

        # 6) 有意义字符占比：纯符号/乱码（「···」「︿︿」）→ 重罚
        meaningful = 0
        for ch in compact:
            if ch.isalnum() or ord(ch) > 0x2E80:      # 字母数字 / CJK
                meaningful += 1
        meaningful_ratio = meaningful / float(len(compact))
        if meaningful_ratio < 0.5:
            score *= max(0.05, meaningful_ratio)

        # 7) 短文本封顶：极短按字数线性压低。
        #    曲线刻意压在 QUALITY_FAIL(0.1) 两侧：1~4 字（OCR 基本没抽到东西）
        #    判为低质量；5 字起（如「晴天 | 周杰伦」这类只有歌名/标题的屏）
        #    刚好回到 0.1 之上，不会被误判进冷却。
        #    1字0.02 / 2字0.04 / 4字0.08 / 5字0.10 / 6字0.13 / 9字0.25 / 10字起0.55
        if chars < 6:
            score = min(score, 0.02 * chars)
        elif chars < 10:
            score = min(score, 0.13 + 0.04 * (chars - 6))
        elif chars < 20:
            score = min(score, 0.55)

        return max(0.0, min(1.0, round(score, 4)))
    except Exception:
        return 0.0


class ScreenDedup:
    """判断这一屏值不值得再送给视觉模型。"""

    def __init__(self, ttl_sec=120.0, cooldown_min=60.0, cooldown_max=300.0):
        """ttl_sec      同一内容多久内不重复处理
        cooldown_min 首次低质量的冷却时长
        cooldown_max 指数退避上限
        """
        self.ttl_sec = max(0.0, float(ttl_sec))
        self.cooldown_min = max(0.0, float(cooldown_min))
        self.cooldown_max = max(self.cooldown_min, float(cooldown_max))

        self._seen = {}            # fp -> 上次放行的时间
        self._fail_streak = 0      # 连续低质量次数 n
        self._cooldown_until = 0.0
        self._processed = 0
        self._skipped = 0
        self._last_reason = ""

    # ── 指纹 ──────────────────────────────────────────────
    def fingerprint(self, pixels_summary, fg_info):
        """算内容指纹。

        pixels_summary: bytes，调用方给的图片摘要（如 32x32 灰度字节）
        fg_info:        (title, proc)

        稳定性来源：
          · 不吃原始 JPEG 字节（每次压缩略有差异），只吃调用方降采样后的灰度像素
          · 只加窗口标题 + 进程名，不含时间戳/随机数
          · 同一窗口同一画面 → 同一摘要 → 同一指纹
        """
        try:
            if pixels_summary is None:
                pixels_summary = b""
            if isinstance(pixels_summary, (bytearray, memoryview)):
                pixels_summary = bytes(pixels_summary)
            if not isinstance(pixels_summary, bytes):
                pixels_summary = str(pixels_summary).encode("utf-8", "ignore")

            title = proc = ""
            try:
                if fg_info:
                    title = _norm(fg_info[0]) if len(fg_info) > 0 else ""
                    proc = _norm(fg_info[1]) if len(fg_info) > 1 else ""
            except Exception:
                title = proc = ""

            h = hashlib.sha1()
            h.update(pixels_summary)
            h.update(b"\x00")
            h.update(title.encode("utf-8", "ignore"))
            h.update(b"\x00")
            h.update(proc.encode("utf-8", "ignore"))
            return h.hexdigest()[:FP_LEN]
        except Exception:
            # 指纹失败也不该拦住主流程：返回一个恒定值，等价于「总是同一屏」
            return "0" * FP_LEN

    # ── 判断 ──────────────────────────────────────────────
    def should_process(self, fp, now=None):
        """返回 (ok, reason)。ok=False 时 reason 说明原因。"""
        try:
            if now is None:
                now = time.monotonic()

            # 1) 冷却优先：低质量退避期间一律不处理
            remain = self._cooldown_until - now
            if remain > 0:
                self._skipped += 1
                self._last_reason = "冷却中，还剩 %d 秒" % int(round(remain))
                return False, self._last_reason

            # 2) 同内容 ttl 内不重复处理
            key = fp or ""
            last = self._seen.get(key)
            if last is not None and (now - last) < self.ttl_sec:
                self._skipped += 1
                self._last_reason = "内容未变化，%d 秒前刚处理过" % int(now - last)
                return False, self._last_reason

            # 3) 放行
            self._seen[key] = now
            self._processed += 1
            self._last_reason = ""
            self._gc(now)
            return True, ""
        except Exception as ex:
            log.debug("[screen_dedup] should_process 异常，按放行处理: %s", ex)
            return True, ""

    # ── 质量反馈 ──────────────────────────────────────────
    def mark_quality(self, fp, quality, now=None):
        """记录这次的质量评分（0.0~1.0）。连续低质量触发指数退避。"""
        try:
            if now is None:
                now = time.monotonic()
            q = float(quality)
            if q != q:            # NaN
                return
            q = max(0.0, min(1.0, q))

            if q < QUALITY_FAIL:
                self._fail_streak += 1
                n = self._fail_streak
                # 60 → 120 → 240 → 300（封顶）
                wait = self.cooldown_min * (2 ** (n - 1))
                wait = min(wait, self.cooldown_max)
                self._cooldown_until = max(self._cooldown_until, now + wait)
                log.debug("[screen_dedup] 连续低质量 n=%d，冷却 %.0fs", n, wait)
            elif q > QUALITY_OK:
                if self._fail_streak or self._cooldown_until:
                    log.debug("[screen_dedup] 质量恢复 %.2f，重置退避", q)
                self._fail_streak = 0
                self._cooldown_until = 0.0
            # 0.1 ~ 0.3 之间：灰色地带，既不算失败也不重置
        except Exception as ex:
            log.debug("[screen_dedup] mark_quality 异常，忽略: %s", ex)

    # ── 统计 ──────────────────────────────────────────────
    def stats(self, now=None):
        """返回统计：处理次数、跳过次数、当前冷却剩余秒数。"""
        try:
            if now is None:
                now = time.monotonic()
            remain = max(0.0, self._cooldown_until - now)
            return {
                "processed": self._processed,
                "skipped": self._skipped,
                "cooldown_remaining": round(remain, 1),
                "cooldown_active": remain > 0,
                "fail_streak": self._fail_streak,
                "tracked": len(self._seen),
                "ttl_sec": self.ttl_sec,
                "last_reason": self._last_reason,
            }
        except Exception:
            return {"processed": 0, "skipped": 0, "cooldown_remaining": 0.0,
                    "cooldown_active": False, "fail_streak": 0,
                    "tracked": 0, "ttl_sec": 0.0, "last_reason": ""}

    def forget(self, fp):
        """撤销一次放行记录（调用方后续步骤失败时用，避免失败也被 ttl 锁住）。"""
        try:
            self._seen.pop(fp or "", None)
        except Exception:
            pass

    def reset(self):
        """清空全部状态（换靶标/换会话时用，测试也用）。"""
        self._seen.clear()
        self._fail_streak = 0
        self._cooldown_until = 0.0
        self._processed = 0
        self._skipped = 0
        self._last_reason = ""

    # ── 内部：清理过期指纹，避免字典无限增长 ──
    def _gc(self, now):
        try:
            if len(self._seen) <= 256:
                return
            dead = [k for k, t in self._seen.items()
                    if (now - t) >= self.ttl_sec]
            for k in dead:
                self._seen.pop(k, None)
        except Exception:
            pass
