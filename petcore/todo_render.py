# -*- coding: utf-8 -*-
"""待办文本的 QTextDocument 构造与绘制；管理列表与岛预览共用。

只做排版与绘制，不改内容、不做测量、不读配置。调用方自己算好字号与
可用宽度；文档边距恒为 0，换行策略由 wrap_words 选择。
"""
from PySide6.QtGui import QColor, QFont, QTextDocument, QTextOption

from petcore import consts


def document_for_text(text, size, width, bold=False, wrap_words=False):
    """构造 QTextDocument。

    text: 要显示的纯文本
    size: 字号（像素）
    width: 文本宽度（已由调用方算好，含或不含边距都行）
    bold: 是否 DemiBold
    wrap_words: True 时用 WrapAtWordBoundaryOrAnywhere（岛需要长词也换行），
                False 时保持默认（管理列表现状）
    """
    document = QTextDocument()
    document.setDocumentMargin(0)
    font = QFont(consts.CHAT_FONT_FAMILY)
    font.setPixelSize(size)
    font.setWeight(QFont.Weight.DemiBold if bold else QFont.Weight.Normal)
    document.setDefaultFont(font)
    if wrap_words:
        option = document.defaultTextOption()
        option.setWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        document.setDefaultTextOption(option)
    document.setPlainText(text)
    document.setTextWidth(max(1, width))
    return document


def draw_layout(painter, document, x, y, color, translated=False):
    """绘制文档。

    translated=True 时认为调用方已 translate 过，内部不再 translate/restore
    （岛的用法：外面还有一层 save/restore 与裁剪）；
    False 时内部 save/translate/restore（管理列表现状）。
    """
    context = document.documentLayout().PaintContext()
    context.palette.setColor(context.palette.ColorRole.Text, QColor(color))
    if translated:
        document.documentLayout().draw(painter, context)
        return
    painter.save()
    painter.translate(x, y)
    document.documentLayout().draw(painter, context)
    painter.restore()
