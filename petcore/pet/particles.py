# -*- coding: utf-8 -*-
"""桌宠情绪粒子特效（爱心 / 星星 / 音符 / 睡眠 Zzz）：轻量自绘，零外部素材。"""
import math
import random

_KIND_GLYPHS = {
    "heart": ("♥", "#ff7aa2"),
    "star": ("✦", "#ffbe3b"),
    "note": ("♪", "#6b8afd"),
    "zzz": ("Z", "#8e99b3"),
}
_NOTE_ALTS = ("♪", "♫")
_MAX_PARTICLES = 28


class EmotionParticleSystem:
    """轻量粒子状态机 + QPainter 绘制，单帧开销极低。"""

    def __init__(self):
        self.particles: list[dict] = []

    def emit(self, kind: str, cx: float, cy: float, count: int = 1):
        """在 (cx, cy) 附近发射 count 颗指定类型粒子。"""
        if kind not in _KIND_GLYPHS or count <= 0:
            return
        base_glyph, color = _KIND_GLYPHS[kind]
        for _ in range(int(count)):
            if len(self.particles) >= _MAX_PARTICLES:
                self.particles.pop(0)
            glyph = random.choice(_NOTE_ALTS) if kind == "note" else base_glyph
            life = random.uniform(1.15, 1.75) if kind in ("note", "zzz") else random.uniform(0.95, 1.45)
            self.particles.append({
                "kind": kind,
                "glyph": glyph,
                "color": color,
                "x": float(cx) + random.uniform(-24.0, 24.0),
                "y": float(cy) + random.uniform(-10.0, 10.0),
                "vx": random.uniform(-10.0, 10.0) if kind != "zzz" else random.uniform(4.0, 11.0),
                "vy": random.uniform(-34.0, -20.0),
                "age": 0.0,
                "life": life,
                "phase": random.uniform(0.0, math.tau),
                "size": random.randint(12, 16) if kind != "zzz" else random.randint(11, 15),
            })

    def step(self, dt: float) -> bool:
        """推进所有粒子一步；返回是否仍有活跃粒子。"""
        if not self.particles or dt <= 0:
            return bool(self.particles)
        alive = []
        for pt in self.particles:
            pt["age"] += dt
            if pt["age"] >= pt["life"]:
                continue
            pt["x"] += (pt["vx"] + math.sin(pt["age"] * 4.5 + pt["phase"]) * 12.0) * dt
            pt["y"] += pt["vy"] * dt
            alive.append(pt)
        self.particles = alive
        return bool(self.particles)

    def paint(self, painter):
        """用 QPainter 绘制当前所有活跃粒子（平滑淡入淡出）。"""
        if not self.particles:
            return
        from PySide6.QtCore import QRectF, Qt
        from PySide6.QtGui import QColor, QFont

        painter.save()
        for pt in self.particles:
            t = pt["age"] / max(0.01, pt["life"])
            if t < 0.18:
                alpha = t / 0.18
            elif t > 0.65:
                alpha = max(0.0, (1.0 - t) / 0.35)
            else:
                alpha = 1.0
            c = QColor(pt["color"])
            c.setAlpha(int(max(0, min(255, alpha * 235))))
            f = QFont("Microsoft YaHei UI")
            f.setPixelSize(int(pt["size"]))
            f.setBold(pt["kind"] in ("heart", "zzz"))
            painter.setFont(f)
            painter.setPen(c)
            s = pt["size"] + 6
            painter.drawText(
                QRectF(pt["x"] - s / 2.0, pt["y"] - s / 2.0, s, s),
                Qt.AlignmentFlag.AlignCenter,
                pt["glyph"],
            )
        painter.restore()
