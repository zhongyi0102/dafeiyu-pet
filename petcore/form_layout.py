"""基础表单的尺寸规则：仅几何，不覆盖现有主题颜色和字体。"""

def form_sizing_qss():
    """文字区随字体变；复合控件内部框不重复继承外框内边距。"""
    return """
        QLineEdit, QComboBox { min-height: 1.25em; }
        QComboBox QLineEdit, QAbstractSpinBox QLineEdit {
            background: transparent;
            border: none;
            border-radius: 0;
            padding: 0;
            margin: 0;
            min-height: 0;
        }
        QComboBox QLineEdit:focus, QAbstractSpinBox QLineEdit:focus,
        QComboBox QLineEdit:hover, QAbstractSpinBox QLineEdit:hover {
            border: none;
        }
    """
