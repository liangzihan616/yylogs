# SPDX-License-Identifier: GPL-3.0-or-later
"""Exact-ID choices from the reviewed Buff dump, independent of battle records."""
from functools import lru_cache
from html import escape
import json
from pathlib import Path
from typing import NamedTuple

from PySide6.QtCore import QAbstractListModel, QModelIndex, Qt, Signal

from yylogs.game_names import BUFF_DISPLAY_ALIASES


CATALOG = Path(__file__).with_name('resources') / 'member_buff_catalog.json'


class BuffChoice(NamedTuple):
    buff_id: int
    label: str
    terms: str
    tooltip: str


def make_choice(buff_id, name, description, *, from_dump=True):
    alias = BUFF_DISPLAY_ALIASES.get(buff_id)
    label = f'{alias or name or "未命名 Buff"} · #{buff_id}'
    parts = [label]
    if alias and name and alias != name:
        parts.append(f'Dump 原名：{name}' if from_dump else f'记录名称：{name}')
    parts.append((description or 'Dump 未提供效果说明') if from_dump else '未收录在当前 Buff Dump')
    tooltip = '<p style="white-space:pre-wrap">' + '<br>'.join(
        escape(part).replace('\n', '<br>') for part in parts) + '</p>'
    return BuffChoice(buff_id, label, f'{label} {name}'.casefold(), tooltip)


@lru_cache(maxsize=1)
def catalog_choices():
    try:
        payload = json.loads(CATALOG.read_text(encoding='utf-8'))
    except FileNotFoundError:
        return {}
    if payload.get('schema') != 'yylogs.member-buff-catalog/1':
        raise ValueError('Unknown member Buff catalog schema')
    choices = {}
    for buff_id, name, description in payload['entries']:
        if (type(buff_id) is not int or buff_id <= 0 or buff_id in choices
                or not isinstance(name, str) or not isinstance(description, str)):
            raise ValueError('Invalid or duplicate member Buff catalog entry')
        choices[buff_id] = make_choice(buff_id, name, description)
    if not choices:
        raise ValueError('Empty member Buff catalog')
    return choices


class GlobalBuffChoices(QAbstractListModel):
    selection_changed = Signal()

    def __init__(self, choices, selected, parent=None):
        super().__init__(parent)
        self._choices = tuple(choices)
        self._visible = self._choices
        self.selected = set(selected)
        self.query = ''
        self.only_selected = False

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self._visible)

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid() or not 0 <= index.row() < len(self._visible):
            return None
        choice = self._visible[index.row()]
        if role == Qt.DisplayRole:
            return choice.label
        if role == Qt.UserRole:
            return choice.buff_id
        if role == Qt.CheckStateRole:
            return Qt.Checked if choice.buff_id in self.selected else Qt.Unchecked
        if role == Qt.ToolTipRole:
            return choice.tooltip
        return None

    def flags(self, index):
        flags = super().flags(index)
        return flags | Qt.ItemIsUserCheckable if index.isValid() else flags

    def setData(self, index, value, role=Qt.EditRole):
        if role != Qt.CheckStateRole or not index.isValid() or not 0 <= index.row() < len(self._visible):
            return False
        row = index.row()
        buff_id = self._visible[row].buff_id
        checked = Qt.CheckState(value) == Qt.Checked
        if checked == (buff_id in self.selected):
            return True
        if checked:
            self.selected.add(buff_id)
        else:
            self.selected.discard(buff_id)
        if self.only_selected and not checked:
            self.beginRemoveRows(QModelIndex(), row, row)
            self._visible = self._visible[:row] + self._visible[row + 1:]
            self.endRemoveRows()
        else:
            self.dataChanged.emit(index, index, [Qt.CheckStateRole])
        self.selection_changed.emit()
        return True

    def set_filter(self, query, only_selected):
        self.query = query.strip().casefold()
        self.only_selected = only_selected
        self._filter_rows()

    def _filter_rows(self):
        self.beginResetModel()
        self._visible = self._choices if not self.query and not self.only_selected else tuple(
            choice for choice in self._choices
            if (not self.query or self.query in choice.terms)
            and (not self.only_selected or choice.buff_id in self.selected))
        self.endResetModel()

    def clear_selection(self):
        self.selected.clear()
        self._filter_rows()
        self.selection_changed.emit()
