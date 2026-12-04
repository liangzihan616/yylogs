# SPDX-License-Identifier: GPL-3.0-or-later
"""Shared native theme for the analysis workbench and its floating meter."""
from PySide6.QtCore import QRect, QRectF, QEvent, Qt
from PySide6.QtGui import QColor, QPainter, QPalette
from PySide6.QtWidgets import (
    QStyle, QStyledItemDelegate, QStyleOptionViewItem, QTableView,
    QTableWidget, QVBoxLayout, QWidget,
)


LIGHT = dict(
    bg="#f4f7fa", side="#ffffff", panel="#ffffff", raised="#f3f6fa",
    hover="#f1f6fd", tint="#e5effc", line="#d9e2ed", grid="#e2e8f0",
    divider="#e9eef4", text="#1e293b", muted="#475569", subtle="#5b6b80",
    faint="#8694a7", accent="#3b82f6", accent_text="#225995", accent_label="#225995",
    primary="#2864a8", primary_hover="#22558e", primary_text="#ffffff",
    good="#237658", good_bg="#e8f6ef", warn="#8a5418", warn_bg="#fff4e4",
    danger="#a23e54", danger_bg="#fceef2", track="#e4ebf5", white="#1e293b",
    hp="#c65370", qi="#3b82f6", hps="#468879", favorite="#a37300",
)
DARK = dict(
    bg="#15191f", side="#1a1f27", panel="#1e242d", raised="#252d38",
    hover="#273344", tint="#293c54", line="#3b485a", grid="#324157",
    divider="#2a3441", text="#e9f0fb", muted="#becbde", subtle="#a0b2cb",
    faint="#798ba4", accent="#81b1ff", accent_text="#a9cbff", accent_label="#a9cbff",
    primary="#a4c8ff", primary_hover="#c1daff", primary_text="#13233c",
    good="#80ceac", good_bg="#223f3a", warn="#f5cc9e", warn_bg="#49372c",
    danger="#ffaec0", danger_bg="#432d3a", track="#2a3b53", white="#e9f0fb",
    hp="#e687a1", qi="#3b82f6", hps="#81c4b4", favorite="#f4c649",
)

MIN_UI_FONT_POINT_SIZE = 11.0
CUSTOM_THEME_COLOR_PREFERENCE = 'custom_theme_color'


def base_theme_palette(palette):
    return DARK if palette['bg'] == DARK['bg'] else LIGHT


def normalize_theme_color(value):
    color = QColor(value) if isinstance(value, str) else QColor()
    return color.name(QColor.HexRgb).upper() if color.isValid() else None


def _blend_color(background, foreground, amount):
    return QColor.fromRgbF(
        background.redF() * (1 - amount) + foreground.redF() * amount,
        background.greenF() * (1 - amount) + foreground.greenF() * amount,
        background.blueF() * (1 - amount) + foreground.blueF() * amount,
    )


def _relative_luminance(color):
    channels = [color.redF(), color.greenF(), color.blueF()]
    linear = [v / 12.92 if v <= .04045 else ((v + .055) / 1.055) ** 2.4 for v in channels]
    return .2126 * linear[0] + .7152 * linear[1] + .0722 * linear[2]


def _contrast_ratio(foreground, background_luminance):
    luminance = _relative_luminance(foreground)
    darker, lighter = sorted((luminance, background_luminance))
    return (lighter + .05) / (darker + .05)


def _contrasting_text(background):
    luminance = _relative_luminance(QColor(background))
    dark, light = QColor('#111827'), QColor('#ffffff')
    return max((dark, light), key=lambda color: _contrast_ratio(color, luminance)).name().upper()


def _readable_accent(accent, surface, dark):
    luminance = _relative_luminance(QColor(surface))
    if _contrast_ratio(accent, luminance) >= 4.5:
        return accent.name().upper()
    neutral = QColor(Qt.white if dark else Qt.black)
    low, high = 0., 1.
    for _ in range(8):
        amount = (low + high) / 2
        candidate = QColor(_blend_color(accent, neutral, amount).name())
        if _contrast_ratio(candidate, luminance) >= 4.5:
            high = amount
        else:
            low = amount
    return _blend_color(accent, neutral, high).name().upper()


def palette_with_custom_color(palette, value):
    """Apply one user-selected accent while preserving semantic status colors."""
    color_value = normalize_theme_color(value)
    if color_value is None:
        return palette
    result = dict(palette)
    accent = QColor(color_value)
    background = QColor(palette['panel'])
    dark = palette['bg'] == DARK['bg']
    lightness = accent.lightnessF()
    # Add just enough lightness difference to keep pale fills visible. Blending
    # with a neutral avoids amplifying the chroma of a nearly white or black accent.
    tint_source = accent
    if dark and lightness < .49:
        tint_source = _blend_color(accent, QColor(Qt.white), (.49 - lightness) / (1 - lightness))
    elif not dark and lightness > .74:
        tint_source = _blend_color(accent, QColor(Qt.black), 1 - .74 / lightness)
    tint = _blend_color(background, tint_source, .24 if dark else .22)
    result['accent'] = color_value
    result['tint'] = tint.name().upper()
    result['tint_source'] = tint_source.name().upper()
    result['accent_text'] = _contrasting_text(result['tint'])
    result['accent_label'] = _readable_accent(accent, palette['panel'], dark)
    result['primary'] = color_value
    result['primary_text'] = _contrasting_text(color_value)
    result['primary_hover'] = (accent.lighter(112) if dark else accent.darker(112)).name().upper()
    return result


def apply_readable_default_font(app):
    font = app.font()
    if 0 < font.pointSizeF() < MIN_UI_FONT_POINT_SIZE:
        font.setPointSizeF(MIN_UI_FONT_POINT_SIZE)
        app.setFont(font)
    return font


def native_palette(base, p):
    result = QPalette(base)
    colors = {
        QPalette.Window: 'bg', QPalette.Base: 'panel', QPalette.AlternateBase: 'raised',
        QPalette.Text: 'text', QPalette.WindowText: 'text', QPalette.ButtonText: 'text',
        QPalette.Button: 'panel', QPalette.Highlight: 'tint', QPalette.HighlightedText: 'text',
        QPalette.Link: 'accent', QPalette.PlaceholderText: 'subtle',
        QPalette.Mid: 'line', QPalette.ToolTipBase: 'panel', QPalette.ToolTipText: 'text',
    }
    for role, token in colors.items():
        result.setColor(role, QColor(p[token]))
    for role in (QPalette.Text, QPalette.WindowText, QPalette.ButtonText):
        result.setColor(QPalette.Disabled, role, QColor(p['faint']))
    return result


def _scrollbars(p, size=9):
    return f"""
        QScrollBar {{ background:transparent; border:none; margin:0; }}
        QScrollBar:vertical {{ width:{size}px; }}
        QScrollBar:horizontal {{ height:{size}px; }}
        QScrollBar::handle {{ background:{p['line']}; border:1px solid transparent;
                             border-radius:{max(2, size // 2)}px; min-width:26px; min-height:26px; }}
        QScrollBar::handle:hover {{ background:{p['faint']}; }}
        QScrollBar::add-page, QScrollBar::sub-page {{ background:transparent; }}
        QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height:0; }}
        QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{ width:0; }}
    """


def _status(p):
    return f"""
        QLabel[tone='neutral'] {{ color:{p['muted']}; background:{p['raised']}; }}
        QLabel[tone='info'] {{ color:{p['accent_text']}; background:{p['tint']}; }}
        QLabel[tone='success'] {{ color:{p['good']}; background:{p['good_bg']}; }}
        QLabel[tone='warn'] {{ color:{p['warn']}; background:{p['warn_bg']}; }}
        QLabel[tone='danger'] {{ color:{p['danger']}; background:{p['danger_bg']}; }}
    """


def _chevron(p):
    asset = 'chevron-light.svg' if p['bg'] == LIGHT['bg'] else 'chevron-dark.svg'
    return _icon_path(asset)


def _checkbox_checkmark(p):
    asset = 'checkbox-check-light.svg' if p['bg'] == LIGHT['bg'] else 'checkbox-check-dark.svg'
    return _icon_path(asset)


def _icon_path(asset):
    from yylogs.icons import ROOT
    return (ROOT / asset).as_posix()


def _button_fills(p):
    red, green, blue, _ = QColor(p.get('tint_source', p['accent'])).getRgb()
    alpha = 61 if p['bg'] == DARK['bg'] else 56
    return tuple(f'rgba({red}, {green}, {blue}, {alpha + offset})'
                 for offset in (0, 20, 34))


def workbench_styles(p):
    button_fill, button_hover, button_pressed = _button_fills(p)
    return f"""
        QWidget {{ color:{p['text']}; }}
        QMainWindow, QDialog {{ background:{p['bg']}; }}
        #sidebar {{ background:{p['side']}; border:none; }}
        #workspaceToolbar {{ background:{p['side']}; border-bottom:1px solid {p['divider']}; }}
        #archiveWorkspace {{
            background:{p['panel']}; border:1px solid {p['divider']}; border-radius:8px;
        }}
        #metricBand {{ background:{p['raised']}; border:none; border-radius:6px; }}
        #sectionRule {{ background:{p['divider']}; }}
        #settingsWorkspace {{ background:{p['panel']}; border-radius:8px; }}
        QLabel {{ background:transparent; }}
        QLabel[kind='brand'], QLabel[kind='title'], QLabel[kind='heading'],
        QLabel[kind='recordTitle'] {{ font-weight:600; }}
        QLabel[kind='metric'] {{ font-weight:700; }}
        QLabel[kind='muted'] {{ color:{p['muted']}; }}
        QLabel[kind='emptyState'] {{ color:{p['accent']}; }}
        QLabel[kind='small'], QLabel[kind='metricLabel'] {{ color:{p['subtle']}; }}
        QLabel#sidebarCaptureStatus {{
            color:{p['muted']}; background:{p['raised']};
            border:1px solid {p['divider']}; border-radius:6px; padding:5px 7px;
        }}
        QLabel[kind='pill'], QLabel[kind='verified'] {{
            color:{p['muted']}; padding:2px 0;
        }}
        QLabel[kind='verified'] {{ color:{p['good']}; }}
        QLabel[kind='status'] {{ padding:7px 10px; border-radius:6px; }}
        QPushButton {{
            background:{p['panel']}; border:1px solid {p['line']}; border-radius:6px;
            padding:5px 9px;
        }}
        QPushButton:hover {{ background:{p['hover']}; border-color:{p['track']}; }}
        QPushButton:pressed, QPushButton:checked {{ background:{p['tint']}; color:{p['accent_text']}; }}
        QPushButton:focus, QLineEdit:focus, QComboBox:focus, QAbstractSpinBox:focus {{
            border-color:{p['accent']};
        }}
        QSlider:focus, QTableView:focus, QListWidget:focus, QListView#globalBuffChoices:focus {{
            border:1px solid {p['accent']};
        }}
        QCheckBox {{ border:none; min-width:18px; min-height:18px; }}
        QCheckBox::indicator {{
            width:14px; height:14px; border:1px solid {p['line']};
            border-radius:4px; background:{p['panel']};
        }}
        QCheckBox::indicator:hover {{ border-color:{p['accent']}; background:{p['hover']}; }}
        QCheckBox::indicator:checked {{
            background:{p['accent']}; border-color:{p['accent']};
            image:url("{_checkbox_checkmark(p)}");
        }}
        QCheckBox::indicator:focus {{ border:2px solid {p['accent']}; }}
        QCheckBox::indicator:checked:focus {{ border-color:{p['text']}; }}
        QCheckBox::indicator:disabled {{
            background:{p['raised']}; border-color:{p['divider']};
        }}
        QSlider {{ border:1px solid transparent; border-radius:4px; }}
        QPushButton:disabled {{ color:{p['faint']}; border-color:{p['divider']}; }}
        QPushButton#iconButton {{ padding:4px; }}
        QPushButton[quiet='true'] {{ border-color:transparent; background:transparent; }}
        QPushButton[quiet='true']:hover:enabled {{ background:{p['hover']}; }}
        QPushButton[quiet='true']:checked {{ background:{p['tint']}; color:{p['accent_text']}; }}
        QPushButton[quiet='true']:focus:enabled {{ border-color:{p['accent']}; }}
        QPushButton[windowControl='true'] {{ padding:0; }}
        QPushButton[windowControl='true']:pressed {{ background:{p['tint']}; }}
        QPushButton#windowClose:hover, QPushButton#windowClose:pressed {{
            background:{p['danger_bg']};
        }}
        QPushButton#primary {{
            color:{p['primary_text']}; background:{p['primary']};
            border-color:{p['primary']};
        }}
        QPushButton#primary:hover {{ background:{p['primary_hover']}; }}
        QPushButton#primary:focus {{ border-color:{p['text']}; }}
        QPushButton#primary:disabled {{ color:{p['faint']}; background:{p['raised']}; border-color:{p['divider']}; }}
        QPushButton#softPrimary:enabled, QPushButton[overlayToggle='true']:checked:enabled {{
            background:{button_fill}; border-color:{p['line']}; color:{p['text']};
        }}
        QPushButton#softPrimary:hover:enabled, QPushButton[overlayToggle='true']:checked:hover:enabled {{
            background:{button_hover};
        }}
        QPushButton#softPrimary:pressed:enabled, QPushButton[overlayToggle='true']:pressed:enabled {{
            background:{button_pressed};
        }}
        QPushButton#softPrimary:focus:enabled, QPushButton[overlayToggle='true']:checked:focus:enabled {{
            border-color:{p['accent']};
        }}
        QPushButton#softPrimary:disabled {{ background:{p['raised']}; }}
        QPushButton[variant='danger']:enabled {{ color:{p['danger']}; }}
        QPushButton[variant='danger']:enabled:hover {{ background:{p['danger_bg']}; }}
        QPushButton[sectionNav='true'] {{
            text-align:left; border:1px solid transparent; padding:8px 11px;
            color:{p['muted']}; background:transparent;
        }}
        QPushButton[sectionNav='true']:hover {{ background:{p['hover']}; }}
        QPushButton[sectionNav='true']:checked {{
            background:{p['tint']}; color:{p['accent_text']};
        }}
        QPushButton[sectionNav='true']:focus {{ border-color:{p['accent']}; }}
        QPushButton[history='true'] {{
            background:{p['panel']}; border:1px solid {p['divider']};
            border-radius:8px; padding:0;
        }}
        QPushButton[history='true']:hover:!checked {{ background:{p['hover']}; }}
        QPushButton[history='true']:checked {{
            background:{p['tint']}; border-color:{p['track']}; color:{p['accent_text']};
        }}
        QPushButton[history='true']:focus {{ border-color:{p['accent']}; }}
        QLineEdit, QComboBox, QAbstractSpinBox {{
            background:{p['panel']}; border:1px solid {p['line']};
            border-radius:6px; padding:5px 8px;
            selection-background-color:{p['tint']}; selection-color:{p['text']};
        }}
        QAbstractSpinBox {{ padding-right:22px; }}
        QAbstractSpinBox QLineEdit {{ padding:0; border:none; background:transparent; }}
        QAbstractSpinBox::up-button, QAbstractSpinBox::down-button {{
            subcontrol-origin:border; width:18px; border:none; background:{p['raised']};
        }}
        QAbstractSpinBox::up-button {{ subcontrol-position:top right; margin:2px 2px 0 0; border-top-right-radius:4px; }}
        QAbstractSpinBox::down-button {{ subcontrol-position:bottom right; margin:0 2px 2px 0; border-bottom-right-radius:4px; }}
        QAbstractSpinBox::up-button:hover, QAbstractSpinBox::down-button:hover {{ background:{p['tint']}; }}
        QAbstractSpinBox::up-arrow {{
            image:url("{_icon_path('chevron-up-muted.svg')}"); width:12px; height:12px;
        }}
        QAbstractSpinBox::down-arrow {{ image:url("{_chevron(p)}"); width:12px; height:12px; }}
        QComboBox {{ combobox-popup:0; padding-right:24px; }}
        QComboBox::drop-down {{ subcontrol-origin:padding; width:22px; border:none; }}
        QComboBox::down-arrow {{ image:url("{_chevron(p)}"); width:14px; height:14px; }}
        QComboBox QAbstractItemView, QListWidget, QListView#globalBuffChoices {{
            background:{p['panel']}; selection-background-color:{p['tint']}; selection-color:{p['text']};
            border:1px solid {p['line']}; border-radius:6px; outline:0;
        }}
        QListWidget::item, QListView#globalBuffChoices::item {{ padding:5px; }}
        QListWidget::item:hover:!selected, QListView#globalBuffChoices::item:hover:!selected {{ background:{p['hover']}; }}
        QSlider::groove:horizontal {{ height:4px; background:{p['track']}; border-radius:2px; }}
        QSlider::handle:horizontal {{ width:14px; margin:-5px 0; background:{p['accent']}; border-radius:7px; }}
        QToolTip {{ background:{p['panel']}; color:{p['text']}; border:1px solid {p['line']};
                   border-radius:6px; padding:6px 9px; }}
        QFrame[card='true'] {{ background:{p['panel']}; border:1px solid {p['divider']}; border-radius:8px; }}
        QTabWidget::pane {{ border:none; }}
        QTabBar {{ background:{p['raised']}; border:none; border-radius:6px; }}
        QTabBar::tab {{
            color:{p['muted']}; background:transparent; border:1px solid transparent;
            border-radius:4px; margin:2px 1px; padding:7px 10px;
        }}
        QTabBar::tab:selected {{ background:{p['tint']}; color:{p['accent_text']}; font-weight:600; }}
        QTabBar::tab:hover:!selected {{ color:{p['text']}; background:{p['hover']}; }}
        QTabBar:focus::tab:selected {{ border-color:{p['accent']}; }}
        QScrollArea, QScrollArea > QWidget > QWidget {{ background:transparent; border:none; }}
        QTableView {{
            background:{p['panel']}; alternate-background-color:{p['raised']};
            border:1px solid transparent; border-radius:6px; gridline-color:{p['divider']};
            selection-background-color:{p['tint']}; selection-color:{p['text']}; outline:0;
        }}
        QTableView#membersTable {{ border-radius:0; }}
        QTableView::item {{ padding:3px 8px; border-bottom:1px solid {p['divider']}; }}
        QTableView::item:hover:!selected {{ background:{p['hover']}; }}
        QHeaderView {{ background:{p['raised']}; font-weight:600; }}
        QHeaderView::section, QTableCornerButton::section {{
            background:{p['raised']}; color:{p['muted']};
            border:none; padding:6px 8px;
        }}
        QTableView#membersTable::item {{ padding:3px 4px; }}
        #membersTable QHeaderView::section {{ padding:6px 4px; }}
        QMenu {{ background:{p['panel']}; border:1px solid {p['line']}; border-radius:6px; padding:4px; }}
        QMenu::item {{ padding:7px 20px; border-radius:4px; }}
        QMenu::item:selected {{ background:{p['tint']}; color:{p['accent_text']}; }}
        QMenu::item:disabled {{ color:{p['faint']}; }}
        {_scrollbars(p)}
        {_status(p)}
    """


def floating_styles(p, px, font_size=''):
    button_fill, button_hover, button_pressed = _button_fills(p)
    return f"""
        QWidget {{ color:{p['text']}; {font_size} }}
        QLabel {{ background:transparent; }}
        QLabel#meterTitle, QLabel#meterValue {{ font-weight:600; }}
        QLabel#captureHint, QLabel#meterLabel {{ color:{p['subtle']}; }}
        QLabel#captureStatus {{ border-radius:{px(4)}px; padding:{px(4)}px {px(6)}px; }}
        QFrame#meterStats {{ background:{p['raised']}; border-radius:{px(5)}px; }}
        #meterRule {{ background:{p['divider']}; }}
        QTableView {{ background:{p['panel']}; border:none; }}
        QHeaderView::section {{
            background:{p['panel']}; color:{p['subtle']};
            border:none; border-bottom:1px solid {p['divider']}; padding:{px(3)}px {px(6)}px;
        }}
        QComboBox, QPushButton {{
            background:{p['panel']}; border:1px solid {p['line']}; border-radius:{px(6)}px;
            padding:{px(4)}px {px(8)}px;
        }}
        QComboBox {{ padding-right:{px(22)}px; }}
        QComboBox::drop-down {{ subcontrol-origin:padding; width:{px(20)}px; border:none; }}
        QComboBox::down-arrow {{ image:url("{_chevron(p)}"); width:{px(13)}px; height:{px(13)}px; }}
        QComboBox QAbstractItemView {{ background:{p['panel']}; selection-background-color:{p['tint']}; }}
        QPushButton#iconButton {{ padding:0; border-color:transparent; }}
        QPushButton:hover {{ background:{p['hover']}; }}
        QPushButton:pressed, QPushButton:checked {{ background:{p['tint']}; color:{p['accent_text']}; }}
        QPushButton:focus, QComboBox:focus, QSlider:focus {{ border:1px solid {p['accent']}; }}
        QPushButton:disabled {{ color:{p['faint']}; }}
        QPushButton[variant='danger']:enabled {{ color:{p['danger']}; }}
        QPushButton[variant='danger']:enabled:hover {{ background:{p['danger_bg']}; }}
        QPushButton#captureToggle {{
            color:{p['text']}; background:{button_fill}; border-color:{p['line']};
        }}
        QPushButton#captureToggle:focus {{ border-color:{p['accent']}; }}
        QPushButton#captureToggle:hover {{ background:{button_hover}; }}
        QPushButton#captureToggle:pressed {{ background:{button_pressed}; }}
        QPushButton#captureToggle:disabled {{
            color:{p['faint']}; background:{p['raised']}; border-color:{p['divider']};
        }}
        QSlider {{ border:1px solid transparent; border-radius:{px(4)}px; }}
        QSlider::groove:horizontal {{ height:{px(4)}px; background:{p['track']}; border-radius:{px(2)}px; }}
        QSlider::handle:horizontal {{
            width:{px(12)}px; margin:-{px(4)}px 0; background:{p['accent']}; border-radius:{px(6)}px;
        }}
        QToolTip {{ background:{p['panel']}; color:{p['text']}; border:1px solid {p['line']}; padding:5px; }}
        {_scrollbars(p, px(8))}
        {_status(p)}
    """


def set_visual_property(widget, key, value):
    if widget.property(key) != value:
        widget.setProperty(key, value)
        style = widget.style()
        style.unpolish(widget)
        style.polish(widget)
        widget.update()


def capture_tone(state):
    kind = state.get("state")
    if kind in ("cleanup_unverified", "worker_lost", "failed") or state.get("round_save_error"):
        return "danger"
    if kind == "saved":
        return "success"
    if kind in ("preparing", "recording", "stopping"):
        return "info"
    return "neutral"


def widget_theme(widget):
    # QScrollArea and item views can reset inherited native palette roles.
    # Custom painting follows the same explicit theme as the stylesheet.
    while widget is not None:
        p = getattr(widget, 'p', None)
        if isinstance(p, dict) and 'accent_text' in p:
            return p
        widget = widget.parentWidget()
    return LIGHT


def section_rule():
    rule = QWidget()
    rule.setObjectName("sectionRule")
    rule.setAttribute(Qt.WA_StyledBackground)
    rule.setFixedHeight(1)
    return rule


class Surface(QWidget):
    """Paint the shadow behind the widget, not over an offscreen copy of its children."""
    def __init__(self, parent=None, *, padding=20, spacing=12):
        super().__init__(parent)
        self.radius = 8
        self.insets = (3, 2, 3, 6)
        self.box = QVBoxLayout(self)
        self.box.setContentsMargins(*(edge + padding for edge in self.insets))
        self.box.setSpacing(spacing)

    def paintEvent(self, event):
        q = QPainter(self)
        q.setRenderHint(QPainter.Antialiasing)
        q.setPen(Qt.NoPen)
        left, top, right, bottom = self.insets
        bounds = QRectF(self.rect()).adjusted(left, top, -right, -bottom)
        for spread, offset, alpha in ((3, 2, 3), (2, 2, 4), (1, 1.5, 6)):
            q.setBrush(QColor(15, 30, 54, alpha))
            q.drawRoundedRect(bounds.translated(0, offset).adjusted(-spread, -spread, spread, spread),
                              self.radius + spread, self.radius + spread)
        q.setBrush(QColor(widget_theme(self)['panel']))
        q.drawRoundedRect(bounds, self.radius, self.radius)


class RowDelegate(QStyledItemDelegate):
    def __init__(self, view, *, share=False, share_max=100):
        super().__init__(view)
        self.view, self.share, self.share_max = view, share, share_max

    def paint(self, painter, option, index):
        item = QStyleOptionViewItem(option)
        self.initStyleOption(item, index)
        if index.row() == self.view.hover_row:
            item.state |= QStyle.State_MouseOver
        else:
            item.state &= ~QStyle.State_MouseOver
        style = self.view.style()
        if not self.share or index.data(Qt.UserRole) is None:
            style.drawControl(QStyle.CE_ItemViewItem, item, painter, self.view)
            return
        text, item.text = item.text, ""
        style.drawControl(QStyle.CE_ItemViewItem, item, painter, self.view)
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        bar = QRectF(item.rect).adjusted(6, 5, -6, -5)
        ratio = min(1, max(0, index.data(Qt.UserRole)) / self.share_max)
        bar.setWidth(bar.width() * ratio)
        theme = widget_theme(self.view)
        # Make the fill readable on the table surface and on an already tinted selection.
        strength = .16 if item.state & QStyle.State_Selected else .09
        color = _blend_color(QColor(theme['tint']), QColor(theme['text']), strength)
        painter.setPen(Qt.NoPen)
        painter.setBrush(color)
        painter.drawRoundedRect(bar, 4, 4)
        painter.setPen(item.palette.color(QPalette.Text))
        painter.setFont(item.font)
        painter.drawText(item.rect.adjusted(7, 0, -7, 0), int(item.displayAlignment), text)
        painter.restore()


class _TableAppearance:
    def _init_appearance(self):
        self.hover_row = -1
        self.viewport().setMouseTracking(True)
        self.setShowGrid(False)
        self.verticalHeader().hide()
        self.verticalHeader().setDefaultSectionSize(max(28, self.fontMetrics().height() + 10))
        self.horizontalHeader().setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self.setItemDelegate(RowDelegate(self))
        self.verticalScrollBar().valueChanged.connect(lambda _: self._set_hover_row(-1))

    def _set_hover_row(self, row):
        if row == self.hover_row:
            return
        for changed in (self.hover_row, row):
            if 0 <= changed < self.verticalHeader().count():
                self.viewport().update(QRect(0, self.rowViewportPosition(changed), self.viewport().width(),
                                             self.rowHeight(changed)))
        self.hover_row = row

    def viewportEvent(self, event):
        if hasattr(self, 'hover_row'):
            if event.type() == QEvent.MouseMove:
                self._set_hover_row(self.rowAt(int(event.position().y())))
            elif event.type() == QEvent.Leave:
                self._set_hover_row(-1)
        return super().viewportEvent(event)


class DataTable(_TableAppearance, QTableWidget):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._init_appearance()

    def align_columns(self, *, numbers=(), centered=()):
        for columns, alignment in ((numbers, Qt.AlignRight), (centered, Qt.AlignHCenter)):
            for column in columns:
                self.horizontalHeaderItem(column).setTextAlignment(alignment | Qt.AlignVCenter)


class DataView(_TableAppearance, QTableView):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._init_appearance()
