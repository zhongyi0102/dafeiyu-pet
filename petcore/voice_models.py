# -*- coding: utf-8 -*-
"""voice_models.py — 音色模型（GPT-SoVITS s1/s2）的扫描、配对与校验。

设置页「音色」下拉框用它列出可选音色；切换音色时用它把 s1/s2 配对好，
避免只换 s2 导致语调与音色不匹配（这是实际踩过的坑）。

目录约定（项目内）：
    voice-server\\refs\\models\\<组>\\s2\\*.pth     SoVITS 音色模型
    voice-server\\refs\\models\\<组>\\s1\\*.ckpt    GPT 语调模型

配对规则：同一 <组> 下，s2 与 s1 各自取「文件名里带相同组名前缀」的那个。
组名匹配不上时退回同目录下唯一的 s1；再不行就让用户手动指定。
"""
import os

# 音色模型合理体积区间（MB）。128MB 是当前所有 s2 的实测值，
# 放宽到 30~600 以兼容后续新训练的模型，超出就提示可疑。
PTH_MIN_MB = 30
PTH_MAX_MB = 600
CKPT_MIN_MB = 30
CKPT_MAX_MB = 600

# 扫描深度：refs\models\<组>\s2\*.pth 已是两层，
# 再留两层余量给未来的 <组>\<子版本>\s2\ 结构。
SCAN_MAX_DEPTH = 4


def models_root(app_dir):
    """音色模型根目录。

    模型是**素材**不是用户数据，跟随素材根目录（BUNDLE_DIR）；
    测试隔离时 APP_DIR 是临时目录、模型仍在正式目录，所以要优先取
    BUNDLE_DIR，否则测试环境扫不到任何音色。
    """
    try:
        import petcore.consts as _C
        bundle = getattr(_C, "BUNDLE_DIR", "") or ""
    except Exception:
        bundle = ""
    for base in (bundle, app_dir):
        if not base:
            continue
        cand = os.path.join(base, "voice-server", "refs", "models")
        if os.path.isdir(cand):
            return cand
    return os.path.join(app_dir, "voice-server", "refs", "models")


def _mb(path):
    try:
        return os.path.getsize(path) / (1024.0 * 1024.0)
    except Exception:
        return 0.0


def _walk_limited(root, max_depth=SCAN_MAX_DEPTH):
    """限深遍历，避免扫到巨大目录树卡住。产出 (dirpath, filenames)。"""
    root = os.path.abspath(root)
    base_depth = root.rstrip(os.sep).count(os.sep)
    for dirpath, dirnames, filenames in os.walk(root):
        depth = dirpath.rstrip(os.sep).count(os.sep) - base_depth
        if depth >= max_depth:
            dirnames[:] = []
        # 跳过明显无关的重型目录
        dirnames[:] = [d for d in dirnames
                       if d not in ("__pycache__", "pretrained_models", "GPT_SoVITS")]
        yield dirpath, filenames


def _group_of(pth_path, root):
    """从路径推断「组名」：models 下第一层目录名。

    ...\\refs\\models\\lisy_v2\\s2\\x.pth  ->  lisy_v2
    ...\\refs\\models\\merged-s2\\y.pth    ->  merged-s2
    """
    try:
        rel = os.path.relpath(os.path.abspath(pth_path), os.path.abspath(root))
    except Exception:
        return ""
    parts = rel.split(os.sep)
    return parts[0] if len(parts) > 1 else ""


def _stem(path):
    return os.path.splitext(os.path.basename(path))[0].lower()


def _epoch_of(path):
    """从文件名里抽 epoch 数字（-e20 / _e40 / e150 之类），抽不到返回 None。

    s1/s2 是同一组训练的不同 epoch，没有严格一一对应关系；
    优先挑 epoch 最接近的那个，通常音色最匹配。
    """
    import re
    stem = _stem(path)
    m = re.search(r"[_\-]e(\d+)", stem)
    if m:
        return int(m.group(1))
    return None


def _token_overlap(a, b):
    """两个文件名词干的分词重合度，用于在多个 s1 里挑最像的那个。"""
    ta = set(t for t in a.replace("-", "_").split("_") if t)
    tb = set(t for t in b.replace("-", "_").split("_") if t)
    if not ta or not tb:
        return 0
    return len(ta & tb) / float(len(ta | tb))


def scan_voices(app_dir):
    """扫描所有可用音色（s2 的 .pth）。返回列表，按组名+文件名排序。

    每项：{"pth","name","group","s1","size_mb","ok","reason"}
      s1      配对到的 .ckpt 路径（可能为空）
      ok      体积是否在合理区间
      reason  不合规原因
    """
    root = models_root(app_dir)
    if not os.path.isdir(root):
        return []

    # 先收齐所有 s1（.ckpt），供配对用
    ckpts = []
    pths = []
    for dirpath, filenames in _walk_limited(root):
        for fn in filenames:
            low = fn.lower()
            full = os.path.join(dirpath, fn)
            if low.endswith(".pth"):
                pths.append(full)
            elif low.endswith(".ckpt"):
                ckpts.append(full)

    out = []
    for pth in pths:
        group = _group_of(pth, root)
        size = _mb(pth)
        s1 = _pick_ckpt(pth, group, ckpts)
        ok = PTH_MIN_MB <= size <= PTH_MAX_MB
        reason = ""
        if size <= 0:
            ok, reason = False, "读不到文件"
        elif not ok:
            reason = "体积异常 %.0fMB（正常 %d~%dMB）" % (
                size, PTH_MIN_MB, PTH_MAX_MB)
        elif not s1:
            reason = "没找到配套的 s1 语调模型（可手动指定）"
        out.append({
            "pth": pth,
            "name": os.path.splitext(os.path.basename(pth))[0],
            "group": group,
            "s1": s1 or "",
            "size_mb": size,
            "ok": ok,
            "reason": reason,
        })
    out.sort(key=lambda d: (d["group"].lower(), d["name"].lower()))
    return out


def _pick_ckpt(pth, group, ckpts):
    """为某个 s2 挑配套的 s1。

    优先级：
      1) 同组目录内的 ckpt（最可靠：<组>\\s1\\x.ckpt）
         同组多个时，先按 epoch 最接近挑，再按文件名相似度
      2) 全库只有一个 ckpt 时直接用它
      3) 跨组按文件名相似度，相似度太低就留空让用户手动指定
    """
    if not ckpts:
        return ""
    group_low = (group or "").lower()
    same_group = [c for c in ckpts
                  if group_low and group_low in c.lower()]
    if same_group:
        if len(same_group) == 1:
            return same_group[0]
        # 同组多个：先看 epoch 接近程度，再看名字相似度
        want = _epoch_of(pth)
        if want is not None:
            with_epoch = [(c, _epoch_of(c)) for c in same_group]
            with_epoch = [(c, e) for c, e in with_epoch if e is not None]
            if with_epoch:
                # 差最小的胜出；并列时按名字相似度
                best = min(with_epoch,
                           key=lambda ce: (abs(ce[1] - want),
                                           -_token_overlap(_stem(pth), _stem(ce[0]))))
                return best[0]
        return max(same_group, key=lambda c: _token_overlap(_stem(pth), _stem(c)))
    if len(ckpts) == 1:
        return ckpts[0]
    stem = _stem(pth)
    best = max(ckpts, key=lambda c: _token_overlap(stem, _stem(c)))
    # 相似度太低就别硬配，宁可留空让用户手动指定
    return best if _token_overlap(stem, _stem(best)) >= 0.34 else ""


def check_pth(path):
    """校验单个 .pth 是否可用。返回 (ok, reason)。"""
    if not path:
        return False, "路径为空"
    if not os.path.isfile(path):
        return False, "文件不存在"
    if not path.lower().endswith(".pth"):
        return False, "不是 .pth 文件"
    size = _mb(path)
    if size <= 0:
        return False, "读不到文件"
    if not (PTH_MIN_MB <= size <= PTH_MAX_MB):
        return False, "体积异常 %.0fMB（正常 %d~%dMB）" % (
            size, PTH_MIN_MB, PTH_MAX_MB)
    return True, ""


def check_ckpt(path):
    """校验单个 .ckpt 是否可用。返回 (ok, reason)。"""
    if not path:
        return False, "路径为空"
    if not os.path.isfile(path):
        return False, "文件不存在"
    if not path.lower().endswith(".ckpt"):
        return False, "不是 .ckpt 文件"
    size = _mb(path)
    if size <= 0:
        return False, "读不到文件"
    if not (CKPT_MIN_MB <= size <= CKPT_MAX_MB):
        return False, "体积异常 %.0fMB（正常 %d~%dMB）" % (
            size, CKPT_MIN_MB, CKPT_MAX_MB)
    return True, ""


def find_ckpt_for(pth_path, app_dir):
    """给一个 .pth 找配套 .ckpt（供「浏览…」选任意路径时用）。

    先在同组目录（同级/上级）里找——同组内的 ckpt 一定配套，
    此时不再用相似度过滤（lisy_v2_e80_s4800 与 lisy_v2_s1-e25 的
    词干重叠只有 0.33，用阈值会把正确结果误杀）。
    同组找不到才跨组按相似度挑，且要求较高相似度。
    """
    root = models_root(app_dir)
    ckpts = []
    if os.path.isdir(root):
        for dirpath, filenames in _walk_limited(root):
            for fn in filenames:
                if fn.lower().endswith(".ckpt"):
                    ckpts.append(os.path.join(dirpath, fn))
    if not ckpts:
        return ""

    parent = os.path.dirname(os.path.abspath(pth_path))
    near = [c for c in ckpts
            if os.path.dirname(os.path.abspath(c)).startswith(
                os.path.dirname(parent))]
    if near:
        if len(near) == 1:
            return near[0]
        # 同组多个：按 epoch 最接近挑
        want = _epoch_of(pth_path)
        if want is not None:
            with_epoch = [(c, _epoch_of(c)) for c in near]
            with_epoch = [(c, e) for c, e in with_epoch if e is not None]
            if with_epoch:
                return min(with_epoch, key=lambda ce: abs(ce[1] - want))[0]
        return max(near, key=lambda c: _token_overlap(_stem(pth_path), _stem(c)))

    if len(ckpts) == 1:
        return ckpts[0]
    stem = _stem(pth_path)
    best = max(ckpts, key=lambda c: _token_overlap(stem, _stem(c)))
    return best if _token_overlap(stem, _stem(best)) >= 0.5 else ""


def list_emotion_dirs(app_dir):
    """列出可用的情绪参考音频目录（含 ref_*.wav 的目录）。"""
    root = os.path.join(app_dir, "voice-server", "refs")
    out = []
    if not os.path.isdir(root):
        return out
    try:
        for name in sorted(os.listdir(root)):
            d = os.path.join(root, name)
            if not os.path.isdir(d):
                continue
            if not name.lower().startswith("emotion-refs"):
                continue
            wavs = [f for f in os.listdir(d) if f.lower().endswith(".wav")]
            if wavs:
                out.append({"dir": d, "name": name, "count": len(wavs)})
    except Exception:
        pass
    return out


def display_path(path, app_dir):
    """把绝对路径缩成相对项目根的短路径，便于界面显示。"""
    if not path:
        return ""
    try:
        rel = os.path.relpath(os.path.abspath(path), os.path.abspath(app_dir))
        if not rel.startswith(".."):
            return rel
    except Exception:
        pass
    return path
