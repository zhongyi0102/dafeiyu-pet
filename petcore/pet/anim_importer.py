# -*- coding: utf-8 -*-
"""驱动动作素材导出与套装动画导入核心（严格零 Qt，纯 cv2 / Pillow / numpy）。

能力：
- 扫描 `sprites/anim/` 下所有含有效图片帧的动作名；
- 将动作帧按最大画布底部居中合成到纯色背景并导出 MP4（供图生视频当驱动素材）；
- 抠透明底：chroma（四角采背景色 + 边缘连通域 Flood-Fill，保护角色内部白色）
  与 rembg（延迟导入，未安装自动降级 chroma）；
- 按全体非透明包围盒统一缩放并脚底基线对齐居中；
- 从 mp4/webm/mov（cv2）或 gif/webp（PIL）抽帧、抠底、对齐后写入
  `sprites/outfits/<outfit_id>/anim/<action_name>/0001.webp ...`。
"""
import os
import re

import cv2
import numpy as np
from PIL import Image

from petcore.pet.outfit_importer import sanitize_outfit_id

IMAGE_EXTS = (".png", ".webp", ".jpg", ".jpeg", ".bmp")
PIL_ANIM_EXTS = (".gif", ".webp", ".apng")
_SOFT_EDGE_RANGE = 24
_GREEN_DOMINANCE = 30


def _natural_key(name: str) -> list:
    """文件名自然排序键（保证 2 排在 10 前，且混合 token 可比较）。"""
    key = []
    for tok in re.split(r"(\d+)", name.lower()):
        if tok.isdigit():
            key.append((1, int(tok), tok))
        elif tok:
            key.append((0, 0, tok))
    return key


def _safe_name(name: str) -> str:
    s = re.sub(r"[^0-9A-Za-z_\-\u4e00-\u9fff]+", "_", str(name or "").strip()).strip("_")
    return s[:40]


def _image_files(directory: str) -> list[str]:
    """列出目录内全部有效图片帧（按自然序排序）；目录不存在返回空列表。"""
    if not os.path.isdir(directory):
        return []
    try:
        names = [
            n for n in os.listdir(directory)
            if os.path.splitext(n)[1].lower() in IMAGE_EXTS
            and os.path.isfile(os.path.join(directory, n))
        ]
    except OSError:
        return []
    names.sort(key=_natural_key)
    return [os.path.join(directory, n) for n in names]


def list_available_driving_actions(sprite_dir: str) -> list[str]:
    """扫描 `sprites/anim/` 返回全部含有效图片帧的有序动作名。"""
    anim_dir = os.path.join(sprite_dir, "anim")
    if not os.path.isdir(anim_dir):
        return []
    try:
        entries = sorted(os.scandir(anim_dir), key=lambda e: _natural_key(e.name))
    except OSError:
        return []
    return [e.name for e in entries if e.is_dir() and _image_files(e.path)]


def _load_rgba(path: str) -> Image.Image:
    with Image.open(path) as im:
        return im.convert("RGBA")


def _clamp_rgb(bg_rgb) -> tuple[int, int, int]:
    vals = []
    for i in range(3):
        try:
            v = int(bg_rgb[i])
        except (TypeError, ValueError, IndexError):
            v = 0
        vals.append(max(0, min(255, v)))
    return vals[0], vals[1], vals[2]


def _compose_frame(rgba: Image.Image, canvas_w: int, canvas_h: int, bg_rgb) -> np.ndarray:
    """单帧按底部居中合成到纯色 RGB 画布，返回 RGB ndarray。"""
    rgb_bg = _clamp_rgb(bg_rgb)
    canvas = Image.new("RGBA", (canvas_w, canvas_h), (rgb_bg[0], rgb_bg[1], rgb_bg[2], 255))
    x = (canvas_w - rgba.width) // 2
    y = canvas_h - rgba.height
    canvas.alpha_composite(rgba, (max(0, x), max(0, y)))
    return np.asarray(canvas.convert("RGB"), dtype=np.uint8)


def export_driving_video(
    sprite_dir: str,
    action_name: str,
    out_mp4: str,
    *,
    fps: int = 16,
    bg_rgb: tuple[int, int, int] = (0, 255, 0),
) -> dict:
    """将 `sprites/anim/<action_name>/` 帧按最大画布底部居中合成到纯色背景并输出 MP4。"""
    action = str(action_name or "").strip()
    if not action:
        raise ValueError("动作名不能为空")
    paths = _image_files(os.path.join(sprite_dir, "anim", action))
    if not paths:
        raise FileNotFoundError("未找到动作帧: sprites/anim/%s" % action)
    frames = [_load_rgba(p) for p in paths]
    canvas_w = max(im.width for im in frames)
    canvas_h = max(im.height for im in frames)
    rate = max(1.0, float(fps))
    parent = os.path.dirname(os.path.abspath(out_mp4))
    if parent:
        os.makedirs(parent, exist_ok=True)
    fourcc = cv2.VideoWriter_fourcc(*"mp4v")
    writer = cv2.VideoWriter(out_mp4, fourcc, rate, (canvas_w, canvas_h))
    if not writer.isOpened():
        raise OSError("无法创建视频文件: %s" % out_mp4)
    try:
        for im in frames:
            rgb = _compose_frame(im, canvas_w, canvas_h, bg_rgb)
            writer.write(cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR))
    finally:
        writer.release()
    return {
        "action": action,
        "out": out_mp4,
        "frames": len(frames),
        "fps": rate,
        "width": int(canvas_w),
        "height": int(canvas_h),
        "bg_rgb": list(_clamp_rgb(bg_rgb)),
    }


def _sample_bg_rgb(rgb: np.ndarray) -> np.ndarray:
    """从画面四角各取小块像素，按通道取中位数作为背景色（抗压缩噪点）。"""
    h, w = rgb.shape[:2]
    pad = max(1, min(4, min(h, w) // 32))
    patches = [
        rgb[:pad, :pad], rgb[:pad, w - pad:],
        rgb[h - pad:, :pad], rgb[h - pad:, w - pad:],
    ]
    pixels = np.concatenate([p.reshape(-1, 3) for p in patches], axis=0)
    return np.median(pixels, axis=0)


def _border_connected_mask(rgb: np.ndarray, bg: np.ndarray, tolerance: int) -> np.ndarray:
    """与背景色接近且与图像边界连通的像素掩码（类似边缘 Flood-Fill）。"""
    diff = np.abs(rgb.astype(np.int16) - bg.astype(np.int16))
    candidate = (diff.max(axis=2) <= int(tolerance)).astype(np.uint8)
    _count, labels = cv2.connectedComponents(candidate, connectivity=4)
    border = np.concatenate([
        labels[0, :], labels[-1, :], labels[:, 0], labels[:, -1],
    ])
    ids = np.unique(border)
    ids = ids[ids > 0]
    if ids.size == 0:
        return np.zeros(candidate.shape, dtype=bool)
    return np.isin(labels, ids)


def _despill_green(rgba: np.ndarray, bg: np.ndarray, edge: np.ndarray) -> None:
    """轻度绿幕去色溢：仅削弱紧邻背景边缘带上明显偏绿的溢色像素。"""
    if not (bg[1] > bg[0] + _GREEN_DOMINANCE and bg[1] > bg[2] + _GREEN_DOMINANCE):
        return
    r = rgba[..., 0].astype(np.int16)
    g = rgba[..., 1].astype(np.int16)
    b = rgba[..., 2].astype(np.int16)
    limit = np.maximum(r, b)
    spill = edge & (g > limit + 8)
    if not spill.any():
        return
    rgba[..., 1] = np.where(spill, limit, g).astype(np.uint8)


def _chroma_keyout(rgb: np.ndarray, tolerance: int) -> Image.Image:
    """四角采背景色 + 边缘连通域抠底，内部封闭白色区域完整保留。"""
    bg = _sample_bg_rgb(rgb)
    bg_mask = _border_connected_mask(rgb, bg, tolerance)
    alpha = np.where(bg_mask, 0, 255).astype(np.float32)
    edge = np.zeros(bg_mask.shape, dtype=bool)
    if bg_mask.any():
        near = cv2.dilate(bg_mask.astype(np.uint8), np.ones((3, 3), np.uint8)) > 0
        edge = near & ~bg_mask
        diff = np.abs(rgb.astype(np.int16) - bg.astype(np.int16)).max(axis=2)
        soft_tol = int(tolerance) + _SOFT_EDGE_RANGE
        span = max(1.0, float(soft_tol - int(tolerance)))
        ratio = np.clip((diff.astype(np.float32) - int(tolerance)) / span, 0.0, 1.0)
        alpha[edge] = ratio[edge] * 255.0
    rgba = np.dstack([rgb, np.clip(alpha, 0, 255).astype(np.uint8)])
    if bg_mask.any():
        _despill_green(rgba, bg, edge)
    return Image.fromarray(rgba, "RGBA")


def _rembg_keyout(rgb: np.ndarray) -> Image.Image | None:
    """延迟尝试 rembg；未安装或运行失败返回 None（由调用方降级 chroma）。"""
    try:
        from rembg import remove
    except Exception:
        return None
    try:
        out = remove(Image.fromarray(rgb, "RGB"))
        return out.convert("RGBA") if isinstance(out, Image.Image) else None
    except Exception:
        return None


def keyout_frame_rgba(
    frame_bgr: np.ndarray,
    *,
    mode: str = "auto",
    tolerance: int = 38,
) -> Image.Image:
    """双模自动抠透明底：auto/chroma 走 chroma，rembg 延迟尝试且失败自动降级。"""
    if not isinstance(frame_bgr, np.ndarray) or frame_bgr.size == 0:
        raise ValueError("空帧无法抠底")
    arr = frame_bgr
    if arr.ndim == 2:
        arr = cv2.cvtColor(arr.astype(np.uint8), cv2.COLOR_GRAY2BGR)
    elif arr.ndim == 3 and arr.shape[2] == 4:
        arr = arr[..., :3]
    elif arr.ndim == 3 and arr.shape[2] == 1:
        arr = cv2.cvtColor(arr[..., 0].astype(np.uint8), cv2.COLOR_GRAY2BGR)
    rgb = cv2.cvtColor(np.ascontiguousarray(arr, dtype=np.uint8), cv2.COLOR_BGR2RGB)
    mode_norm = str(mode or "auto").strip().lower()
    if mode_norm == "rembg":
        result = _rembg_keyout(rgb)
        if result is not None:
            return result
    return _chroma_keyout(rgb, max(0, int(tolerance)))


def align_frames_bottom_center(
    frames: list[Image.Image],
    *,
    target_h: int = 360,
) -> list[Image.Image]:
    """按全体非透明包围盒统一缩放基准，脚底基线对齐底部并水平居中到 target_h。"""
    target_h = max(1, int(target_h))
    if not frames:
        return []
    images = [im.convert("RGBA") for im in frames]
    boxes = [im.getchannel("A").getbbox() for im in images]
    heights = [b[3] - b[1] for b in boxes if b]
    content_h = max(heights) if heights else 0
    if content_h <= 0:
        blank = Image.new("RGBA", (1, target_h), (0, 0, 0, 0))
        return [blank.copy() for _ in images]
    scale = float(target_h) / float(content_h)
    crops = []
    max_w = 1
    for im, box in zip(images, boxes):
        if not box:
            crops.append(None)
            continue
        crop = im.crop(box)
        w = max(1, int(round(crop.width * scale)))
        h = max(1, min(target_h, int(round(crop.height * scale))))
        if (w, h) != crop.size:
            crop = crop.resize((w, h), Image.Resampling.LANCZOS)
        crops.append(crop)
        max_w = max(max_w, crop.width)
    result = []
    for crop in crops:
        canvas = Image.new("RGBA", (max_w, target_h), (0, 0, 0, 0))
        if crop is not None:
            x = (max_w - crop.width) // 2
            y = target_h - crop.height
            canvas.paste(crop, (x, y))
        result.append(canvas)
    return result


def _iter_cv_frames(path: str, target_fps: int, max_frames: int):
    """cv2 抽帧（mp4/webm/mov），按目标帧率跳帧并限制总帧数。"""
    cap = cv2.VideoCapture(path)
    if not cap.isOpened():
        raise ValueError("无法打开视频: %s" % path)
    try:
        src_fps = float(cap.get(cv2.CAP_PROP_FPS) or 0.0)
        if not (src_fps > 0.0) or src_fps != src_fps:
            src_fps = float(target_fps)
        step = max(1, int(round(src_fps / max(1e-6, float(target_fps)))))
        idx = 0
        emitted = 0
        while emitted < max_frames:
            ok, frame = cap.read()
            if not ok or frame is None:
                break
            if idx % step == 0:
                yield frame
                emitted += 1
            idx += 1
    finally:
        cap.release()


def _iter_pil_frames(path: str, target_fps: int, max_frames: int):
    """PIL 抽帧（gif/webp），按帧时长时间轴采样到目标帧率。"""
    with Image.open(path) as im:
        total = max(1, int(getattr(im, "n_frames", 1) or 1))
        interval_ms = 1000.0 / max(1e-6, float(target_fps))
        next_t = 0.0
        elapsed = 0.0
        emitted = 0
        for i in range(total):
            if emitted >= max_frames:
                break
            try:
                im.seek(i)
            except EOFError:
                break
            dur = float(im.info.get("duration", interval_ms) or interval_ms)
            if elapsed + 1e-6 >= next_t:
                rgb = np.asarray(im.convert("RGB"), dtype=np.uint8)
                yield cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
                emitted += 1
                next_t += interval_ms
                while next_t <= elapsed:
                    next_t += interval_ms
            elapsed += dur


def _iter_source_frames(path: str, target_fps: int, max_frames: int):
    ext = os.path.splitext(path)[1].lower()
    if ext in PIL_ANIM_EXTS:
        return _iter_pil_frames(path, target_fps, max_frames)
    return _iter_cv_frames(path, target_fps, max_frames)


def _clear_old_frames(out_dir: str) -> None:
    """清理目标动作目录内旧的帧图片，避免新动画比旧动画短时残留尾帧。"""
    try:
        for f in os.scandir(out_dir):
            if f.is_file() and f.name.lower().endswith(IMAGE_EXTS):
                try:
                    os.remove(f.path)
                except OSError:
                    pass
    except OSError:
        pass


def import_outfit_anim_video(
    sprite_dir: str,
    outfit_id: str,
    action_name: str,
    video_path: str,
    *,
    mode: str = "auto",
    target_fps: int = 16,
    target_h: int = 360,
    max_frames: int = 160,
) -> dict:
    """从视频/动图抽帧、抠底、脚底对齐后写入套装专属动画帧目录。"""
    if not video_path or not os.path.isfile(video_path):
        raise FileNotFoundError("视频文件不存在: %s" % video_path)
    oid = sanitize_outfit_id(outfit_id)
    action = _safe_name(action_name)
    if not action:
        raise ValueError("动作名不能为空")
    fps = max(1, int(target_fps))
    limit = max(1, int(max_frames))
    raw_frames = []
    for bgr in _iter_source_frames(video_path, fps, limit):
        raw_frames.append(keyout_frame_rgba(bgr, mode=mode))
    if not raw_frames:
        raise ValueError("视频未抽到任何帧: %s" % video_path)
    aligned = align_frames_bottom_center(raw_frames, target_h=target_h)
    out_dir = os.path.join(sprite_dir, "outfits", oid, "anim", action)
    os.makedirs(out_dir, exist_ok=True)
    _clear_old_frames(out_dir)
    paths = []
    for i, im in enumerate(aligned, 1):
        p = os.path.join(out_dir, "%04d.webp" % i)
        im.save(p, "WEBP", quality=92, method=4)
        paths.append(p)
    first = aligned[0]
    return {
        "ok": True,
        "outfit_id": oid,
        "action": action,
        "dir": out_dir,
        "frames": len(paths),
        "fps": fps,
        "target_h": max(1, int(target_h)),
        "width": int(first.width),
        "height": int(first.height),
        "paths": paths,
    }
