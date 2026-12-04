# SPDX-License-Identifier: GPL-3.0-or-later
"""Main-window Boss Debuff timeline colors, separate from live overlay colors."""
import re

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QIcon, QPixmap
from PySide6.QtWidgets import (
    QDialog, QDialogButtonBox, QHBoxLayout, QLabel, QListWidget, QListWidgetItem,
    QLineEdit, QPushButton, QVBoxLayout, QColorDialog,
)

from yylogs.game_names import display_name


PREFERENCE_KEY = 'boss_status_debuff_timeline_colors'

BLUE = '#3b82f6'
PURPLE = '#8056c7'
YELLOW = '#eab308'
GREEN = '#218267'
BROWN = '#8b5e3c'

FIXED_BUFF_COLORS = {
    200200: BLUE, 1160646: BLUE, 1163508: BLUE,
    221005: PURPLE,
    200216: YELLOW, 200228: YELLOW, 200229: YELLOW, 200230: YELLOW,
    240000094: YELLOW,
    1058032: GREEN,
    200100: YELLOW,
    10204212: PURPLE, 10204214: PURPLE, 10204218: PURPLE,
    10250131: PURPLE,
    200176: BROWN,
    200172: GREEN, 200173: GREEN,
}
FIXED_NAME_COLORS = {
    '真气失衡': BLUE,
    '离猎': PURPLE,
    '烁鼓': YELLOW,
    '增伤霖': GREEN,
    '易伤': YELLOW,
    '青衣魅': PURPLE,
    '幻鸣': PURPLE,
    '惧刃': BROWN,
    '气竭层数标记': GREEN,
}


def _buff_id(track):
    value = track.get('buff_no')
    return value if type(value) is int and 0 < value <= (1 << 53) - 1 else None


def _normalized_name(track):
    name = display_name(track, '')
    return ''.join(ch for ch in name if ch.isalnum() or '\u3400' <= ch <= '\u9fff')


def fixed_color(track):
    buff_id = _buff_id(track)
    if buff_id in FIXED_BUFF_COLORS:
        return FIXED_BUFF_COLORS[buff_id]
    name = _normalized_name(track)
    for effect, color in FIXED_NAME_COLORS.items():
        if effect in name:
            return color
    return None


def load_custom_colors(record):
    from yylogs.observation_preferences import preferences
    raw = preferences(record).get(PREFERENCE_KEY)
    if not isinstance(raw, dict):
        return {}
    result = {}
    for key, color in raw.items():
        if (isinstance(key, str) and re.fullmatch(r'[1-9][0-9]{0,15}', key)
                and isinstance(color, str) and re.fullmatch(r'#[0-9a-fA-F]{6}', color)):
            result[key] = color.lower()
    return result


def effective_colors(tracks, custom_colors):
    result = {}
    for track in tracks:
        buff_id = _buff_id(track)
        if buff_id is None:
            continue
        key = str(buff_id)
        if color := fixed_color(track):
            result[key] = color
        elif color := custom_colors.get(key):
            result[key] = color
    return result


def _swatch(color):
    pixmap = QPixmap(16, 16)
    pixmap.fill(QColor(color))
    return QIcon(pixmap)


class BossDebuffTimelineColorsDialog(QDialog):
    """Edit custom colors for non-fixed Boss Debuffs seen in this record."""
    def __init__(self, tracks, custom_colors, parent=None, *, default_color=GREEN):
        super().__init__(parent)
        self.setWindowTitle('Boss Debuff 时间轴配色')
        self.resize(480, 520)
        self._colors = dict(custom_colors)
        self.default_color = default_color
        self._tracks = {}
        layout = QVBoxLayout(self)
        hint = QLabel('预设效果按指定颜色固定；其他效果可自定义，保存后会用于其他战斗记录。')
        hint.setWordWrap(True)
        layout.addWidget(hint)
        self.search = QLineEdit()
        self.search.setPlaceholderText('搜索效果名称或 Buff ID')
        self.search.setAccessibleName('搜索 Boss Debuff 时间轴颜色')
        layout.addWidget(self.search)
        self.items = QListWidget()
        self.items.setAccessibleName('Boss Debuff 时间轴效果配色')
        layout.addWidget(self.items, 1)
        self.choose = QPushButton('选择颜色')
        self.reset = QPushButton('恢复默认颜色')
        actions = QHBoxLayout()
        actions.addWidget(self.choose)
        actions.addWidget(self.reset)
        actions.addStretch()
        layout.addLayout(actions)
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Save).setText('保存')
        buttons.button(QDialogButtonBox.Cancel).setText('取消')
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        for track in tracks:
            buff_id = _buff_id(track)
            if buff_id is None:
                continue
            key = str(buff_id)
            if key in self._tracks:
                continue
            self._tracks[key] = track
            label = f'{display_name(track, "未命名 Buff")} · {buff_id}'
            item = QListWidgetItem(label)
            item.setData(Qt.UserRole, key)
            item.setToolTip(label)
            item.setIcon(_swatch(fixed_color(track) or self._colors.get(key) or self.default_color))
            if fixed_color(track):
                item.setText(label + ' · 固定')
                item.setToolTip(label + '\n此效果使用指定固定颜色。')
            self.items.addItem(item)

        self.search.textChanged.connect(self._filter)
        self.items.currentItemChanged.connect(self._update_buttons)
        self.choose.clicked.connect(self._choose_color)
        self.reset.clicked.connect(self._reset_color)
        self._filter()

    def _selected(self):
        item = self.items.currentItem()
        return item if item is not None and not item.isHidden() else None

    def _filter(self, text=''):
        query = text.strip().casefold()
        for index in range(self.items.count()):
            item = self.items.item(index)
            item.setHidden(query not in item.text().casefold())
        self._update_buttons()

    def _update_buttons(self, *_):
        item = self._selected()
        key = item.data(Qt.UserRole) if item is not None else None
        editable = key is not None and fixed_color(self._tracks[key]) is None
        self.choose.setEnabled(editable)
        self.reset.setEnabled(editable and key in self._colors)

    def _choose_color(self):
        item = self._selected()
        if item is None:
            return
        key = item.data(Qt.UserRole)
        track = self._tracks[key]
        color = QColorDialog.getColor(QColor(self._colors.get(key, self.default_color)), self,
                                      f'选择 {display_name(track, "Buff")} 的轨道颜色',
                                      QColorDialog.DontUseNativeDialog | QColorDialog.NoEyeDropperButton)
        if color.isValid():
            self._colors[key] = color.name().lower()
            item.setIcon(_swatch(self._colors[key]))
            self._update_buttons()

    def _reset_color(self):
        item = self._selected()
        if item is None:
            return
        key = item.data(Qt.UserRole)
        self._colors.pop(key, None)
        item.setIcon(_swatch(self.default_color))
        self._update_buttons()

    def selected_colors(self):
        # Preserve colors for IDs that are absent from this particular fight.
        # Fixed effects ignore stored overrides, so they cannot leak into the
        # rendered timeline even if a legacy preference contains one.
        return dict(self._colors)
