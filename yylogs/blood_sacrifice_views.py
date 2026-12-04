# SPDX-License-Identifier: GPL-3.0-or-later
"""Team blood-sacrifice lanes and per-application healing details."""
from html import escape
from operator import itemgetter

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPen
from PySide6.QtWidgets import (QAbstractItemView, QDialog, QDialogButtonBox, QDoubleSpinBox,
    QFrame, QHBoxLayout, QHeaderView, QLabel, QPushButton, QScrollArea, QTableWidgetItem,
    QVBoxLayout, QWidget)

from yylogs.chart_paint import mix, square_outline
from yylogs.player_action_views import ActionChart, stamp
from yylogs.ui_theme import DataTable, DataView, native_palette, section_rule

_SHORT_STATUS = {
    'unqualified': '—',
    'missing_start': '起点未确认',
    'no_heals': '无已采治疗',
}
_DETAIL_STATUS = {
    'unqualified': '这次血祭未观测到达标，不计算达标前治疗排名。',
    'missing_start': '已确认达标，但未观测到施加时刻，无法计算完整区间。',
    'no_heals': '已确认达标，但这个区间没有可归到队员的逐条治疗记录。',
}


def _label(text='', *, kind=None):
    label = QLabel(text)
    label.setTextFormat(Qt.PlainText)
    label.setWordWrap(True)
    if kind:
        label.setProperty('kind', kind)
    return label


def _name(names, actor):
    return names.get(actor) or '名称未解析'


def _leaders(row, names, *, short=False):
    if not row['healers']:
        return _SHORT_STATUS[row['ranking_state']]
    amount = row['healers'][0][1]
    tied = [_name(names, actor) for actor, value in row['healers'] if value == amount]
    if len(tied) > 1:
        if short:
            return f'{len(tied)} 人并列 · {amount:,.2f}'
        return f'并列第一 · {"、".join(tied)} · {amount:,.2f}'
    return f'{tied[0]} · {amount:,.2f}'


def _qualification(row, *, short=False):
    qualified = row['qualified_ms']
    if qualified is None:
        return '未确认' if short else '达标未确认'
    if qualified < 0 or (qualified == 0 and not row['start_observed']):
        return '开局已达标'
    when = stamp(qualified/1000)
    return when if short else f'{when} 已达标'


def _summary(row, names):
    lines = [f"{_name(names, row['actor'])} · {row['name']}",
             f"{stamp(row['start_ms']/1000)} – {stamp(row['end_ms']/1000)} · {_qualification(row)}"]
    if row['healers']:
        lines.append('达标前治疗最高：' + _leaders(row, names))
    else:
        lines.append(_DETAIL_STATUS[row['ranking_state']])
    return '\n'.join(lines)


def _tip(text):
    return '<qt>' + escape(text).replace('\n', '<br>') + '</qt>'


class BloodHealingDialog(QDialog):
    def __init__(self, row, names, palette, parent=None):
        super().__init__(parent)
        self.setWindowTitle('血祭治疗明细')
        self.setPalette(native_palette(self.palette(), palette))
        self.setAccessibleName('血祭达标前治疗明细')
        self.resize(520, 380 if row['healers'] else 208)
        self.setMinimumWidth(400)
        box = QVBoxLayout(self)
        box.setContentsMargins(16, 16, 16, 16)
        box.setSpacing(8)
        box.addWidget(_label(f"{_name(names, row['actor'])} · {row['name']}", kind='heading'))
        start = stamp(row['start_ms']/1000)
        end = stamp(row['end_ms']/1000)
        qualified = row['qualified_ms']
        box.addWidget(_label(f'血祭观测区间 {start} – {end} · {_qualification(row)}', kind='muted'))
        self.table = None
        if row['healers']:
            healing = row['healers']
            total = sum(amount for _, amount in healing)
            window = f"{stamp(row['applied_ms']/1000)} – {stamp(qualified/1000)}"
            box.addWidget(_label(f'达标前治疗最高：{_leaders(row, names)}', kind='heading'))
            table = self.table = DataTable(len(healing), 4)
            table.setHorizontalHeaderLabels(['排名', '治疗者', '已采治疗量', '占比'])
            table.setAccessibleName('按为该队员提供的区间治疗量排序')
            table.setEditTriggers(QAbstractItemView.NoEditTriggers)
            table.setSelectionBehavior(QAbstractItemView.SelectRows)
            header = table.horizontalHeader()
            header.setSectionResizeMode(QHeaderView.ResizeToContents)
            header.setSectionResizeMode(1, QHeaderView.Stretch)
            table.align_columns(numbers=(0, 2, 3))
            previous, rank = None, 0
            for i, (actor, amount) in enumerate(healing):
                if amount != previous:
                    rank = i + 1
                    previous = amount
                cells = (str(rank), _name(names, actor), f'{amount:,.2f}', f'{amount/total:.1%}')
                for col, text in enumerate(cells):
                    item = QTableWidgetItem(text)
                    if col != 1:
                        item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                    else:
                        item.setToolTip(_tip(text))
                    table.setItem(i, col, item)
            box.addWidget(table, 1)
            box.addWidget(_label(f'统计区间 {window} · 已采治疗合计 {total:,.2f}\n'
                                 '仅统计该队员在施加至达标期间收到的已采治疗，不等于有效治疗或最后一口。',
                                 kind='small'))
        else:
            box.addWidget(_label(_DETAIL_STATUS[row['ranking_state']]))
            box.addStretch()
        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        close = buttons.button(QDialogButtonBox.Close)
        close.setText('关闭')
        buttons.rejected.connect(self.reject)
        box.addWidget(buttons)
        close.setFocus()


class _BloodTableModel(QAbstractTableModel):
    columns = ('角色', '开始', '达标', '观测至', '达标前治疗最高')

    def __init__(self, names, parent):
        super().__init__(parent)
        self.names, self.rows = names, []

    def replace(self, rows):
        self.beginResetModel()
        self.rows = rows
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.columns)

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if orientation == Qt.Horizontal:
            if role == Qt.DisplayRole:
                return self.columns[section]
            if role == Qt.TextAlignmentRole:
                return self._align(section)

    @staticmethod
    def _align(column):
        return int(Qt.AlignVCenter | (Qt.AlignRight if column in (1, 2, 3) else Qt.AlignLeft))

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid() or index.row() >= len(self.rows):
            return None
        row = self.rows[index.row()]
        if role == Qt.TextAlignmentRole:
            return self._align(index.column())
        if role == Qt.ToolTipRole:
            return _tip(_summary(row, self.names))
        if role == Qt.AccessibleDescriptionRole:
            return _summary(row, self.names)
        if role == Qt.DisplayRole:
            column = index.column()
            if column == 0:
                return _name(self.names, row['actor'])
            if column == 1:
                return stamp(row['start_ms']/1000) + ('' if row['start_observed'] else ' *')
            if column == 2:
                return _qualification(row, short=True)
            if column == 3:
                return stamp(row['end_ms']/1000)
            return _leaders(row, self.names, short=True)


class _BloodLaneChart(ActionChart):
    lane_height = 34
    empty_text = '本场没有可查看的队员'

    def __init__(self, palette, names, parent=None):
        super().__init__(palette, names, parent)
        self.setAccessibleName('全队血祭时间轴；也可在下方表格查看治疗明细')

    def _tooltip(self, row):
        return _tip(_summary(row, self.names) + '\n点击查看治疗明细')

    def mouseMoveEvent(self, event):
        super().mouseMoveEvent(event)
        shape = Qt.PointingHandCursor if self.hovered else Qt.ArrowCursor
        if self.cursor().shape() != shape:
            self.setCursor(shape)

    def leaveEvent(self, event):
        self.unsetCursor()
        super().leaveEvent(event)

    def _draw_span(self, painter, row, rect, *, hovered=False):
        p = self.p
        path = square_outline(rect)
        intensity = .34 if hovered else .24
        painter.fillPath(path, mix(p['hp'], p['panel'], intensity))
        qualified = row['qualified_ms']
        parts = [(rect, '达标未确认')]
        if qualified is not None:
            x = min(rect.right(), max(rect.left(), self._x(qualified/1000)))
            green = QRectF(x, rect.top(), rect.right()-x, rect.height())
            if green.width() > 0:
                painter.save()
                painter.setClipPath(path)
                painter.fillRect(green, mix(p['good'], p['panel'], intensity))
                painter.restore()
            parts = [(QRectF(rect.left(), rect.top(), x-rect.left(), rect.height()), '待达标'),
                     (green, '已达标')]
        for part, label in parts:
            if painter.fontMetrics().horizontalAdvance(label) + 8 <= part.width():
                painter.setPen(QColor(p['text']))
                painter.drawText(part, Qt.AlignCenter, label)
        if hovered:
            painter.strokePath(path, QPen(QColor(p['accent_text']), 1))


class TeamBloodPanel(QWidget):
    details_requested = Signal(object)

    def __init__(self, palette, names, duration):
        super().__init__()
        self.actors, self.duration = tuple(names), duration / 1000
        self._team_dps_rows = []
        self._member_dps_rows = {}
        self._boss_curves = {"hp": [], "qi": []}
        self._apps = None
        self._rows = []
        self.setAccessibleName('全队观测')
        box = QVBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(8)
        row = QHBoxLayout()
        row.addWidget(QLabel('区间'))
        self.start, self.end = QDoubleSpinBox(), QDoubleSpinBox()
        for control, name in ((self.start, '全队血祭区间开始秒'), (self.end, '全队血祭区间结束秒')):
            control.setDecimals(3)
            control.setRange(0, self.duration)
            control.setSuffix(' s')
            control.setMinimumWidth(116)
            control.setKeyboardTracking(False)
            control.setAccessibleName(name)
            if control is self.end:
                row.addWidget(QLabel('至'))
            row.addWidget(control)
        self.end.setValue(self.duration)
        reset = QPushButton('全场')
        reset.clicked.connect(self._reset)
        row.addWidget(reset)
        row.addStretch()
        box.addLayout(row)
        self.summary = _label(kind='muted')
        box.addWidget(self.summary)
        heading = _label('全队 DPS', kind='heading')
        box.addWidget(heading)
        from yylogs.member_status_views import MemberCurveChart
        self.dps_chart = MemberCurveChart(palette, 'dps')
        self.dps_chart.setAccessibleName('全队DPS与Boss血量真气曲线')
        self.dps_chart.setMinimumHeight(220)
        self.dps_chart.rate_label = '全队 DPS'
        box.addWidget(self.dps_chart)
        self.dps_note = _label(kind='small')
        box.addWidget(self.dps_note)
        self.chart = _BloodLaneChart(palette, names)
        self.chart.lane_height = max(34, self.chart.fontMetrics().height() + 14)
        self.chart_scroll = QScrollArea()
        self.chart_scroll.setWidgetResizable(True)
        self.chart_scroll.setFrameShape(QFrame.NoFrame)
        self.chart_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.chart_scroll.setFixedHeight(max(112, self.chart.top + len(self.actors)*self.chart.lane_height + 16))
        self.chart_scroll.setWidget(self.chart)
        box.addWidget(self.chart_scroll)
        self.legend = _label('粉色：待达标或未确认   绿色：已达标   * 开始未确认\n'
                             '空轨表示未观测到血祭；点击色带或表格行查看达标前治疗。', kind='small')
        box.addWidget(self.legend)
        box.addWidget(section_rule())
        self.table = DataView()
        self.model = _BloodTableModel(names, self.table)
        self.table.setModel(self.model)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setWordWrap(False)
        self.table.setAccessibleName('全队血祭列表；单击一行查看治疗明细')
        self.table.setMinimumHeight(188)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.Stretch)
        header.setSectionResizeMode(1, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(3, QHeaderView.ResizeToContents)
        box.addWidget(self.table, 1)
        self.details = QPushButton('查看治疗明细')
        self.details.setEnabled(False)
        box.addWidget(self.details, 0, Qt.AlignRight)
        self.details.clicked.connect(lambda: self._open(self.table.currentIndex()))
        self.table.clicked.connect(self._open)
        self.table.activated.connect(self._open)
        self.table.selectionModel().currentRowChanged.connect(self._table_selected)
        self.chart.selected.connect(self._lane_selected)
        self.start.valueChanged.connect(self.refresh)
        self.end.valueChanged.connect(self.refresh)
        self.dps_chart.selectionChanged.connect(self._select_dps_range)
        self.dps_chart.selectionReset.connect(self._reset)
        self.refresh()

    def set_dps_data(self, team_rows, member_rows, names, boss_curves):
        self._team_dps_rows = team_rows or []
        self._member_dps_rows = member_rows or {}
        self._boss_curves = boss_curves or {"hp": [], "qi": []}
        self.dps_chart.set_data(self._team_dps_rows, self.duration * 1000)
        self.dps_chart.set_team_members(self._member_dps_rows, names)
        self.dps_chart.set_overlay(self._boss_curves, ("hp", "qi"))
        missing = [name for actor, name in names.items() if actor not in self._member_dps_rows]
        note = '左轴：全队 DPS；右轴：Boss 血量（红实线）与真气（蓝虚线）。未定位伤害不计入。'
        if missing:
            note += ' 未计入无时间曲线队员：' + '、'.join(missing)
        if not self._team_dps_rows:
            note += ' 本场没有可用的全队伤害时间数据。'
        self.dps_note.setText(note)
        self.refresh()

    def _select_dps_range(self, start, end):
        self.start.setValue(start / 1000)
        self.end.setValue(end / 1000)

    def set_applications(self, apps):
        if self._apps is apps:
            return
        self._apps = apps
        self._rows = sorted(({**row, 'start': row['start_ms']/1000, 'end': row['end_ms']/1000}
                             for actor in self.actors for row in (apps or {}).get(actor, ())),
                            key=itemgetter('start'))
        self.refresh()

    def _reset(self):
        for spin, value in ((self.start, 0), (self.end, self.duration)):
            spin.blockSignals(True)
            spin.setValue(value)
            spin.blockSignals(False)
        self.refresh()

    def refresh(self):
        start, end = self.start.value(), self.end.value()
        self.dps_chart.set_selection(start * 1000, end * 1000)
        rows = [row for row in self._rows if start < end and row['start'] < end and row['end'] > start]
        self.model.replace(rows)
        self.chart.set_data(rows, [], self.actors, start, max(start + .001, end))
        self.details.setEnabled(False)
        if self._apps is None:
            status = '正在读取本场血祭…'
        elif not self._rows:
            status = '本场未观测到队员血祭 Buff'
        elif start >= end:
            status = '请选择结束晚于开始的时间区间'
        elif not rows:
            status = '所选区间未观测到血祭 Buff'
        else:
            qualified = sum(row['qualified_ms'] is not None for row in rows)
            status = f'{len(self.actors)} 名队员 · {len(rows)} 次血祭 · {qualified} 次已达标'
        self.summary.setText(status)
        self.chart_scroll.setVisible(self._apps is not None and bool(self.actors))

    def _table_selected(self, index, previous):
        self.details.setEnabled(index.isValid())
        self.chart.highlight = self.model.rows[index.row()] if index.isValid() else None
        self.chart.update()

    def _lane_selected(self, row):
        for i, candidate in enumerate(self.model.rows):
            if row is candidate:
                self.table.selectRow(i)
                self.table.scrollTo(self.model.index(i, 0))
                self.details_requested.emit(row)
                return

    def _open(self, index):
        if index.isValid():
            self.details_requested.emit(self.model.rows[index.row()])
