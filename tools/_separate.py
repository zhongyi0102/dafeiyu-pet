# -*- coding: utf-8 -*-
r"""_separate.py — UVR5 人声分离（命令行，供 cover.py 调用）

用法：python _separate.py <音频文件> <输出目录>

## 为什么显式指定 segment_size

HQ 模型默认 `segment_size=256`。处理 5 分钟以上的整首歌时，
中间张量会累积到几 GB，onnxruntime 直接报
`bad allocation` / `MemoryError: Unable to allocate 109 MiB`，
分离必然失败（实测 320 秒的歌 100% 挂）。

改成 128 后：分段更小、内存峰值降一半，实测 320 秒的歌
214 秒分离完成，产物正常。代价是略慢一点，但能跑完。

可用环境变量 `DFY_UVR_SEGMENT` 覆盖（机器内存很足时调回 256 更快）。
"""
import os
import sys

# 默认分段：128 是实测能稳定处理长歌的值
DEFAULT_SEGMENT = 128
DEFAULT_MODEL = "UVR-MDX-NET-Inst_HQ_3.onnx"


def _model_dir():
    """UVR 模型目录（按 __file__ 推导，不写死盘符）。"""
    base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, "voice-server", "models", "uvr")


def main():
    if len(sys.argv) < 3:
        print("用法: _separate.py <音频> <输出目录>", file=sys.stderr)
        return 2
    src = sys.argv[1]
    out_dir = sys.argv[2]
    if not os.path.exists(src):
        print("找不到文件: %s" % src, file=sys.stderr)
        return 1
    os.makedirs(out_dir, exist_ok=True)

    model_dir = _model_dir()
    model = os.environ.get("DFY_UVR_MODEL") or DEFAULT_MODEL
    try:
        segment = int(os.environ.get("DFY_UVR_SEGMENT") or DEFAULT_SEGMENT)
    except (TypeError, ValueError):
        segment = DEFAULT_SEGMENT

    model_path = os.path.join(model_dir, model)
    if not os.path.isfile(model_path):
        print("找不到模型: %s" % model_path, file=sys.stderr)
        return 1

    try:
        from audio_separator.separator import Separator
    except Exception as ex:
        print("audio-separator 未安装: %s" % ex, file=sys.stderr)
        return 1

    try:
        sep = Separator(
            model_file_dir=model_dir,
            output_dir=out_dir,
            output_format="wav",
            # segment_size 必须放在 mdx_params 里；顶层传会被拒
            mdx_params={
                "segment_size": segment,
                "batch_size": 1,
                "overlap": 0.25,
                "hop_length": 1024,
            },
        )
        sep.load_model(model_filename=model)
        outs = sep.separate(src)
    except Exception as ex:
        print("分离失败: %s: %s" % (type(ex).__name__, ex), file=sys.stderr)
        return 1

    for o in outs:
        print(os.path.basename(o))
    return 0


if __name__ == "__main__":
    sys.exit(main())
