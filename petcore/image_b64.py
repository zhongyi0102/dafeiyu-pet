# -*- coding: utf-8 -*-
r"""image_b64.py — 图片统一转 data URL（唯一入口）。

为什么不再硬编码 MIME：
    旧代码有两处直接拼 "data:image/jpeg;base64," / "data:image/png;base64,"，
    靠上游"恰好"转成了对应格式才没出错；一旦上游改了输出格式（PNG/WEBP 直传、
    或者压缩失败回退原图），发出去的 MIME 就和实际字节不符，
    部分视觉服务会 400 或静默失败。这里一律按真实字节头嗅探。

用法::

    from petcore import image_b64

    url, mime = image_b64.to_data_url(b"...")        # 原始字节（原样嵌，不重编码）
    url, mime = image_b64.to_data_url("a.jpg")       # 本地文件
    url, mime = image_b64.to_data_url(pil_img)       # PIL.Image（编码 JPEG，quality 生效）
    url, mime = image_b64.to_data_url(existing_url)  # 已有 data URL 原样返回

    image_b64.sniff_mime(data) -> "image/png" / "" ...

只依赖标准库 + Pillow（Pillow 缺失时仅支持 bytes / 文件 / data URL 的直通）。
"""

import base64
import io
import os

try:
    from PIL import Image as _PILImage
except Exception:  # Pillow 缺失：PIL.Image 输入会走明确异常
    _PILImage = None


class ImageFormatError(ValueError):
    """无法识别/无法处理的图片格式（不静默猜成 png）。"""


# 字节头 → MIME。顺序敏感：image/jpeg 的 FFD8FF 不能排在任何以 FF 开头的签名之后。
_MAGIC = (
    (b"\x89PNG\r\n\x1a\n", "image/png"),
    (b"\xff\xd8\xff", "image/jpeg"),
    (b"GIF87a", "image/gif"),
    (b"GIF89a", "image/gif"),
    (b"BM", "image/bmp"),
)

# 嗅探只看头部，避免为判断格式读整个文件
SNIFF_HEAD = 32


def sniff_mime(data):
    """从字节头嗅探 MIME。认不出返回 ""（绝不返回一个猜的值）。"""
    if not isinstance(data, (bytes, bytearray, memoryview)):
        return ""
    head = bytes(data[:SNIFF_HEAD])
    if not head:
        return ""
    for sig, mime in _MAGIC:
        if head.startswith(sig):
            return mime
    # WEBP：RIFF....WEBP
    if len(head) >= 12 and head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "image/webp"
    return ""


def is_data_url(value):
    """判断是不是 data: URL（只看前缀，不解析内容）。"""
    return isinstance(value, str) and value.strip()[:5].lower() == "data:"


def _declared_mime(url):
    """从 data URL 抽出声明里的 MIME（不含 ;base64），没有就返回 ""。"""
    try:
        head = url.strip().split(",", 1)[0]
    except Exception:
        return ""
    if head[:5].lower() != "data:":
        return ""
    return head[5:].split(";")[0].strip().lower()


def _fit(img, max_side):
    """最长边等比缩到 max_side 以内（不放大）。"""
    w, h = img.size
    longest = max(w, h)
    if longest <= max_side:
        return img
    scale = float(max_side) / float(longest)
    nw = max(1, int(round(w * scale)))
    nh = max(1, int(round(h * scale)))
    return img.resize((nw, nh), _PILImage.Resampling.LANCZOS)


def _encode(img, fmt, quality):
    """PIL.Image → 字节。fmt 取 "JPEG" / "PNG"。"""
    buf = io.BytesIO()
    if fmt == "PNG":
        if img.mode not in ("RGB", "RGBA", "L", "LA", "P"):
            img = img.convert("RGBA")
        img.save(buf, "PNG")
    else:
        if img.mode != "RGB":
            img = img.convert("RGB")
        q = max(40, min(95, int(quality)))
        img.save(buf, "JPEG", quality=q)
    return buf.getvalue()


def _open_bytes(data):
    if _PILImage is None:
        raise ImageFormatError("Pillow 不可用，无法解码图片字节")
    try:
        im = _PILImage.open(io.BytesIO(data))
        im.load()
        return im
    except Exception as ex:
        raise ImageFormatError("无法解码图片字节（头部 %r）：%s"
                               % (bytes(data[:8]), ex))


def to_data_url(source, mime="", max_side=0, quality=85):
    """统一入口：任意图片来源 → (data_url, mime)。

    source 可以是：
      - bytes / bytearray / memoryview：原始图片字节
      - PIL.Image.Image：PIL 对象
      - str：本地文件路径；或已经就是 data URL（原样返回，不重编码）
    mime：调用方的已知/期望 MIME（如 "image/png" 表示"按 PNG 编码"），
          为空时一律按实际字节判断。
    max_side>0：按最长边等比缩放后再编码（默认 0 = 不动尺寸）。
    quality：JPEG 输出质量（默认 85，与历史行为一致）。

    返回 (data_url, mime)。认不出的格式抛 ImageFormatError，不猜成 png。
    """
    hint = (mime or "").strip().lower()

    # ---- 1) 已是 data URL：原样返回 ----
    if isinstance(source, str) and is_data_url(source):
        s = source.strip()
        declared = _declared_mime(s)
        return s, (declared if declared.startswith("image/") else hint)

    img = None
    data = b""

    # ---- 2) 取材 ----
    if isinstance(source, (bytes, bytearray, memoryview)):
        data = bytes(source)
        if not data:
            raise ImageFormatError("图片字节为空")
    elif isinstance(source, str):
        path = source.strip()
        if not path:
            raise ImageFormatError("图片路径为空")
        if not os.path.isfile(path):
            raise ImageFormatError("图片文件不存在：%s" % path)
        try:
            with open(path, "rb") as f:
                data = f.read()
        except Exception as ex:
            raise ImageFormatError("读图片文件失败 %s：%s" % (path, ex))
        if not data:
            raise ImageFormatError("图片文件为空：%s" % path)
    elif _PILImage is not None and isinstance(source, _PILImage.Image):
        img = source
    else:
        raise ImageFormatError("不支持的 source 类型：%s" % type(source).__name__)

    # ---- 3) 不需要重编码：原样嵌入，MIME 按真实字节 ----
    if img is None and max_side <= 0:
        out_mime = sniff_mime(data) or hint
        if not out_mime:
            raise ImageFormatError(
                "无法识别的图片格式（头部字节 %r），请显式传入 mime"
                % bytes(data[:8]))
        return ("data:%s;base64,%s"
                % (out_mime, base64.b64encode(data).decode("ascii"))), out_mime

    # ---- 4) 需要重编码（PIL 对象 / max_side>0 / 未知格式字节）----
    if img is None:
        img = _open_bytes(data)
    fmt = "PNG" if hint in ("image/png", "png") else "JPEG"
    if max_side > 0:
        img = _fit(img, max_side)
    payload = _encode(img, fmt, quality)
    fallback = "image/png" if fmt == "PNG" else "image/jpeg"
    out_mime = sniff_mime(payload) or fallback
    return ("data:%s;base64,%s"
            % (out_mime, base64.b64encode(payload).decode("ascii"))), out_mime
