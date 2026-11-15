"""纯文本折行：按真实字宽测量，显式换行和超宽词均有边界处理。"""
import re


def wrap_plain_text(text, metrics, width, protected=()):
    width = max(1, width)
    words = sorted(set(protected), key=len, reverse=True)
    pattern = "|".join(re.escape(word) for word in words if word)
    tokens = re.findall(pattern + r"|[\s\S]" if pattern else r"[\s\S]", text or "")
    lines, current = [], ""
    for token in tokens:
        if token == "\n":
            lines.append(current)
            current = ""
            continue
        # 词本身超出列宽时才拆字，不能用占位符的窄宽度欺骗布局。
        parts = list(token) if metrics.horizontalAdvance(token) > width else [token]
        for part in parts:
            if current and metrics.horizontalAdvance(current + part) > width:
                carry = current[-1] + part
                if (part in "。，、；：？！）】》」』…—·.,;:?!)]}>" and len(current) > 1
                        and metrics.horizontalAdvance(carry) <= width):
                    lines.append(current[:-1])
                    current = carry
                else:
                    lines.append(current)
                    current = part
            else:
                current += part
    lines.append(current)
    return lines
