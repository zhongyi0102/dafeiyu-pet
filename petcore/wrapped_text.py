"""长纯文本完整换行；绘制和测量共用同一QTextDocument。"""
import math
from PySide6.QtCore import QSize, QPointF
from PySide6.QtGui import QTextDocument, QTextOption, QPainter, QPalette
from PySide6.QtWidgets import QLabel, QFrame, QStyledItemDelegate, QStyleOptionViewItem, QStyle, QApplication


def text_document(text, font, width):
    document = QTextDocument()
    document.setDocumentMargin(0)
    document.setDefaultFont(font)
    option = QTextOption()
    option.setWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
    document.setDefaultTextOption(option)
    document.setPlainText(text)
    document.setTextWidth(max(1, width))
    return document


class WrappedPlainLabel(QLabel):
    """保留原文本/样式/tooltip，超长词也完整换行而非横向裁切。"""
    def heightForWidth(self, width):
        margins = self.contentsMargins()
        document = text_document(self.text(), self.font(), width - margins.left() - margins.right())
        return math.ceil(document.size().height()) + margins.top() + margins.bottom()

    def sizeHint(self):
        width = min(460, max(80, super().sizeHint().width()))
        return QSize(width, self.heightForWidth(width))

    def minimumSizeHint(self):
        return QSize(1, self.fontMetrics().height() + self.contentsMargins().top() + self.contentsMargins().bottom())

    def paintEvent(self, event):
        QFrame.paintEvent(self, event)
        painter = QPainter(self)
        rect = self.contentsRect()
        painter.setClipRect(rect)
        painter.translate(rect.topLeft())
        document = text_document(self.text(), self.font(), rect.width())
        context = document.documentLayout().PaintContext()
        context.palette.setColor(QPalette.ColorRole.Text, self.palette().color(QPalette.ColorRole.WindowText))
        document.documentLayout().draw(painter, context)


class WrappedListDelegate(QStyledItemDelegate):
    """列表选择/焦点仍由原Qt样式绘制，行高与全文绘制统一。"""
    def _document(self, option, index, width):
        style_option = QStyleOptionViewItem(option)
        self.initStyleOption(style_option, index)
        return text_document(style_option.text, style_option.font, width - 8)

    def sizeHint(self, option, index):
        view = self.parent()
        document = self._document(option, index, view.viewport().width())
        return QSize(1, math.ceil(document.size().height()) + 8)

    def paint(self, painter, option, index):
        style_option = QStyleOptionViewItem(option)
        self.initStyleOption(style_option, index)
        style_option.text = ""
        style = option.widget.style() if option.widget else QApplication.style()
        style.drawControl(QStyle.ControlElement.CE_ItemViewItem, style_option, painter, option.widget)
        document = self._document(option, index, option.rect.width())
        context = document.documentLayout().PaintContext()
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        role = QPalette.ColorRole.HighlightedText if selected else QPalette.ColorRole.Text
        context.palette = style_option.palette
        context.palette.setColor(QPalette.ColorRole.Text, style_option.palette.color(role))
        painter.save()
        painter.setClipRect(option.rect)
        painter.translate(QPointF(option.rect.left() + 4, option.rect.top() + 4))
        document.documentLayout().draw(painter, context)
        painter.restore()
