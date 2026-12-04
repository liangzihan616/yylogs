# SPDX-License-Identifier: GPL-3.0-or-later
"""Display-only selection and color preferences for member status lanes."""
import re

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QIcon, QPixmap
from PySide6.QtWidgets import (
    QCheckBox, QColorDialog, QDialog, QDialogButtonBox, QHBoxLayout, QLineEdit,
    QListWidget, QListWidgetItem, QPushButton, QVBoxLayout,
)

from yylogs.member_status import MEMBER_BUFF_EFFECTS
from yylogs.observation_preferences import preferences


TRACK_PREFERENCE = 'member_status_buff_tracks'
PRESET_KEYS = {f'preset:{group}' for group, _, _ in MEMBER_BUFF_EFFECTS}


def track_preferences(record):
    raw = preferences(record).get(TRACK_PREFERENCE)
    if not isinstance(raw, dict):
        return {}
    result = {}
    for key, option in raw.items():
        if (not isinstance(key, str) or (key not in PRESET_KEYS
                and not re.fullmatch(r'buff:[1-9][0-9]{0,19}', key))
                or not isinstance(option, dict) or type(option.get('enabled')) is not bool):
            continue
        color = option.get('color')
        result[key] = {'enabled': option['enabled']}
        if isinstance(color, str) and re.fullmatch(r'#[0-9a-fA-F]{6}', color):
            result[key]['color'] = color.lower()
    return result


def _swatch(color):
    pixel = QPixmap(16, 16)
    pixel.fill(QColor(color))
    return QIcon(pixel)


class MemberBuffTrackDialog(QDialog):
    def __init__(self, choices, options, parent=None):
        super().__init__(parent)
        self.setWindowTitle('队员状态 · 自选 Buff 轨道')
        self.resize(520, 540)
        self._colors = {key: option['color'] for key, option in options.items() if 'color' in option}
        self._defaults = {key: color for key, _, color in choices}
        self._items = {}
        layout = QVBoxLayout(self)
        search_row = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setClearButtonEnabled(True)
        self.search.setPlaceholderText('搜索 Buff 名称或 ID')
        self.search.setAccessibleName('搜索队员时间轴 Buff')
        search_row.addWidget(self.search, 1)
        self.only_selected = QCheckBox('仅看已选')
        search_row.addWidget(self.only_selected)
        layout.addLayout(search_row)
        self.items = QListWidget()
        self.items.setObjectName('memberStatusBuffChoices')
        self.items.setAccessibleName('勾选时间轴轨道，选择条目后可调整配色')
        self.items.setUniformItemSizes(True)
        self.items.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.items.setTextElideMode(Qt.ElideRight)
        layout.addWidget(self.items, 1)
        for key, title, _ in choices:
            item = QListWidgetItem(title, self.items)
            self._items[key] = item
            item.setData(Qt.UserRole, key)
            item.setToolTip(title)
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            enabled = options.get(key, {}).get('enabled', key in PRESET_KEYS)
            item.setCheckState(Qt.Checked if enabled else Qt.Unchecked)
            self._update_swatch(key)
        actions = QHBoxLayout()
        self.color_button = QPushButton('选择颜色')
        self.color_button.clicked.connect(self._pick_color)
        actions.addWidget(self.color_button)
        self.default_color_button = QPushButton('恢复该项颜色')
        self.default_color_button.clicked.connect(self._reset_color)
        actions.addWidget(self.default_color_button)
        actions.addStretch()
        reset = QPushButton('恢复默认轨道')
        reset.clicked.connect(self._reset_all)
        actions.addWidget(reset)
        layout.addLayout(actions)
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Save).setText('保存')
        buttons.button(QDialogButtonBox.Cancel).setText('取消')
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.search.textChanged.connect(self._filter)
        self.only_selected.toggled.connect(self._filter)
        self.items.itemChanged.connect(self._item_changed)
        self.items.currentItemChanged.connect(self._update_actions)
        self._filter()
        self.search.setFocus()

    def _update_swatch(self, key):
        self._items[key].setIcon(_swatch(self._colors.get(key, self._defaults[key])))

    def _update_actions(self):
        item = self.items.currentItem()
        key = item.data(Qt.UserRole) if item is not None and not item.isHidden() else None
        self.color_button.setEnabled(key is not None)
        self.default_color_button.setEnabled(key in self._colors)

    def _filter(self):
        query = self.search.text().strip().casefold()
        for item in self._items.values():
            self._filter_item(item, query)
        self._update_actions()

    def _filter_item(self, item, query):
        item.setHidden(query not in item.text().casefold() or (
            self.only_selected.isChecked() and item.checkState() != Qt.Checked))

    def _item_changed(self, item):
        self._filter_item(item, self.search.text().strip().casefold())
        self._update_actions()

    def _pick_color(self):
        key = self.items.currentItem().data(Qt.UserRole)
        color = QColorDialog.getColor(QColor(self._colors.get(key, self._defaults[key])),
                                      self, '选择轨道颜色', QColorDialog.DontUseNativeDialog)
        if color.isValid():
            self._colors[key] = color.name()
            self._update_swatch(key)
            self._update_actions()

    def _reset_color(self):
        key = self.items.currentItem().data(Qt.UserRole)
        self._colors.pop(key, None)
        self._update_swatch(key)
        self._update_actions()

    def _reset_all(self):
        self._colors.clear()
        self.items.blockSignals(True)
        for key, item in self._items.items():
            item.setCheckState(Qt.Checked if key in PRESET_KEYS else Qt.Unchecked)
            self._update_swatch(key)
        self.items.blockSignals(False)
        self._filter()

    def selected_options(self):
        result = {}
        for key, item in self._items.items():
            enabled = item.checkState() == Qt.Checked
            color = self._colors.get(key)
            if enabled != (key in PRESET_KEYS) or color:
                result[key] = {'enabled': enabled, **({'color': color} if color else {})}
        return result
