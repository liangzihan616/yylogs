# SPDX-License-Identifier: GPL-3.0-or-later
"""yylogs desktop: offline reports plus explicit user-operated capture worker."""
import argparse,csv,json,sys
from html import escape
from math import inf
from pathlib import Path
from datetime import datetime
from PySide6.QtCore import QEvent,Qt,QRect,QSize,QTimer,QUrl,QThread,Signal
from PySide6.QtGui import QColor,QPainter,QPen,QDesktopServices,QShortcut,QKeySequence
from PySide6.QtWidgets import (QApplication,QMainWindow,QWidget,QFrame,QLabel,QPushButton,QVBoxLayout,QHBoxLayout,QGridLayout,QScrollArea,QTableWidgetItem,QHeaderView,QAbstractItemView,QFileDialog,QMessageBox,QSizePolicy,QButtonGroup,QDialog,QInputDialog,QCheckBox,QStyle,QStyleOptionButton,QColorDialog)
from PySide6.QtWidgets import QDialogButtonBox, QListWidget, QListWidgetItem, QStyledItemDelegate
from yylogs import APP_DISPLAY_NAME, __version__
from yylogs.data import Repository
from yylogs.detail_views import BuffPage,SkillDialog,qi_page
from yylogs.damage_journal import load_journal,save_journal,write_event_csv
from yylogs.journal_views import JournalSkillDialog
from yylogs.battle_records import import_file, import_capture, export_record
from yylogs.dungeon_identity import safe_encounter_filename
from yylogs.battle_export import battle_export_filename
from yylogs.observation_views import observation_page, empty_page, TAB_NAMES, TAB_ICONS, TAB_RECIPIENTS
from yylogs.icons import app_icon, icon, refresh_icons
from yylogs.archive_actions import selected_rows, delete_selected
from yylogs.ui_theme import (
    CUSTOM_THEME_COLOR_PREFERENCE, DARK, LIGHT, MIN_UI_FONT_POINT_SIZE, DataTable,
    RowDelegate, apply_readable_default_font, native_palette, normalize_theme_color,
    palette_with_custom_color, section_rule, widget_theme, workbench_styles,
)
from yylogs.window_chrome import layout_resize_handles, make_resize_handles, update_maximize_button

def number(value,decimals=0):return "—" if value is None else f"{value:,.{decimals}f}"
def clock(value):return datetime.fromisoformat(value).strftime("%H:%M:%S")

RECORD_SORT_STATES = (
    ("按时长排序", "当前为默认顺序（收藏优先）。点击按战斗时长从短到长排序。"),
    ("时长：从短到长", "未知时长排在最后。点击切换为从长到短。"),
    ("时长：从长到短", "未知时长排在最后。点击恢复默认顺序。"),
)


def record_duration(report):
    duration = report.get('duration')
    return duration if type(duration) in (int, float) and 0 < duration < inf else None


def format_record_duration(duration, decimals, *, compact=False):
    if duration is None:
        return "—"
    whole, point, fraction = f"{duration:.{decimals}f}".partition('.')
    minutes, seconds = divmod(int(whole), 60)
    seconds_text = f"{seconds}{point}{fraction}"
    if compact:
        return (f"{minutes}分" if minutes else "") + f"{seconds_text}秒"
    return (f"{minutes} 分 " if minutes else "") + f"{seconds_text} 秒"


def local_record_datetime(value):
    """Convert absolute record times for display; keep legacy wall times as-is."""
    dt = datetime.fromisoformat(value)
    return dt.astimezone() if dt.tzinfo is not None else dt

def label(text,kind=None):
    w=QLabel(text);w.setTextFormat(Qt.PlainText)
    if kind:w.setProperty("kind",kind)
    return w


class _RecordNameDelegate(QStyledItemDelegate):
    def sizeHint(self, option, index):
        size = super().sizeHint(option, index)
        # Let QListWidget stretch the row to the viewport rather than to the full name.
        size.setWidth(1)
        return size


class RecordDeleteDialog(QDialog):
    def __init__(self, parent, names, *, favorite_count=0):
        super().__init__(parent)
        self.setWindowTitle("删除战斗记录")
        self.setWindowFlag(Qt.WindowContextHelpButtonHint, False)
        area = parent.screen().availableGeometry()
        self.setFixedSize(min(560, area.width() - 48), min(400, area.height() - 80))
        self.move(area.center() - self.rect().center())

        box = QVBoxLayout(self)
        box.setContentsMargins(16, 16, 16, 16)
        box.setSpacing(8)
        heading = label(f"确定永久删除 {len(names)} 条战斗记录？", "heading")
        heading.setWordWrap(True)
        box.addWidget(heading)
        if favorite_count:
            warning = label(f"本轮选中 {favorite_count} 条收藏记录，是否继续删除？")
            warning.setWordWrap(True)
            warning.setStyleSheet(f"color: {parent.p['danger']}; font-weight: 600;")
            box.addWidget(warning)
        detail = label("对应的独立战斗日志将一并删除；旧版共享采集档案保留。")
        detail.setWordWrap(True)
        box.addWidget(detail)

        records = QListWidget()
        records.setItemDelegate(_RecordNameDelegate(records))
        records.setAccessibleName("待删除的战斗记录")
        records.setSelectionMode(QAbstractItemView.NoSelection)
        records.setUniformItemSizes(True)
        records.setTextElideMode(Qt.ElideMiddle)
        records.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        records.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        for name in names:
            item = QListWidgetItem(name, records)
            item.setToolTip(f"<p>{escape(name)}</p>")
        box.addWidget(records, 1)

        buttons = QDialogButtonBox(QDialogButtonBox.Cancel)
        cancel = buttons.button(QDialogButtonBox.Cancel)
        cancel.setText("取消")
        delete = buttons.addButton("继续删除" if favorite_count else "删除", QDialogButtonBox.DestructiveRole)
        delete.setProperty("variant", "danger")
        delete.setAutoDefault(False)
        delete.clicked.connect(self.accept)
        buttons.rejected.connect(self.reject)
        box.addWidget(buttons)
        cancel.setDefault(True)
        cancel.setFocus()


class NumericItem(QTableWidgetItem):
    def __init__(self,value,decimals=0):
        super().__init__(number(value,decimals));self.setData(Qt.UserRole,float(value) if value is not None else None);self.setTextAlignment(Qt.AlignRight|Qt.AlignVCenter)
    def __lt__(self,other):
        a=self.data(Qt.UserRole);b=other.data(Qt.UserRole)
        return a<b if a is not None and b is not None else super().__lt__(other)


class MemberTable(DataTable):
    """Reserve room for every numeric column before filling the name column."""
    def __init__(self, count, parent):
        super().__init__(count, 8, parent)
        self._column_widths = ()
        self.horizontalHeader().setSectionResizeMode(QHeaderView.Fixed)
        self.setHorizontalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.setWordWrap(False)
        self.horizontalScrollBar().rangeChanged.connect(lambda *_: self._fit_height())

    def fit_contents(self):
        self.ensurePolished()
        fm = self.fontMetrics()
        self.verticalHeader().setDefaultSectionSize(max(30, fm.height() + 12))
        header_fm = self.horizontalHeader().fontMetrics()
        widths = []
        for col in range(self.columnCount()):
            heading = header_fm.horizontalAdvance(self.horizontalHeaderItem(col).text()) + 12
            if col == 0:
                content = fm.horizontalAdvance('队员名称示例') + 16
            else:
                content = self.sizeHintForColumn(col)
            widths.append(max(heading, content))
        self._column_widths = tuple(widths)
        self._fit_columns(self.viewport().width())
        self._fit_height()

    def _fit_columns(self, width):
        if not self._column_widths:
            return
        remaining = max(0, width - sum(self._column_widths))
        # More room for role names and the three primary damage statistics.
        stops = (5, 7, 9, 11, 12, 13, 15, 16)
        previous = 0
        for col, stop in enumerate(stops):
            extra = remaining * stop // stops[-1]
            self.setColumnWidth(col, self._column_widths[col] + extra - previous)
            previous = extra

    def _fit_height(self):
        if not self._column_widths:
            return
        height = self.horizontalHeader().sizeHint().height() + 2 * self.frameWidth() + 2
        height += sum(self.rowHeight(row) for row in range(min(10, self.rowCount())))
        if self.horizontalScrollBar().maximum() > 0:
            height += self.horizontalScrollBar().sizeHint().height()
        if height != self.maximumHeight():
            self.setFixedHeight(height)

    def viewportEvent(self, event):
        if event.type() == QEvent.Resize and getattr(self, '_column_widths', ()):
            self._fit_columns(event.size().width())
        return super().viewportEvent(event)

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.FontChange and getattr(self, '_column_widths', ()):
            self.fit_contents()


class RecordButton(QPushButton):
    CHECK_WIDTH = 22
    doubleClicked = Signal()

    def __init__(self, report):
        super().__init__()
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.setProperty("history", True)
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        self.manage_mode = False
        self.set_record(report)

    def sizeHint(self):
        return QSize(176, 2 * self.fontMetrics().height() + 18)

    def set_record(self, report):
        dt = local_record_datetime(report['timestamp'])
        encounter = report.get('encounter_label') or '副本名称未解析'
        title = report.get('display_name') if report.get('display_name_is_custom') else None
        if not title:
            title = {"saved_damage_journal": "木桩事件",
                     "saved_postcombat_skill_snapshot": "战后技能"}.get(report.get("record_kind"))
        title = title or report.get('encounter_label') or report.get('display_name') or '副本记录'
        self.favorite = bool(report.get('favorite'))
        self.title = title
        result = report.get('record_outcome')
        if report.get('kill_verified') is True or report.get('dungeon_complete_verified') is True:
            result = 'boss_kill'
        result_style = {
            'boss_kill': ('击杀', 'good', '检测到明确的副本完成信号。'),
            'instance_reset': ('副本重开', 'warn',
                               '已观测到副本场景重置；本记录未验证全队阵亡，不能断言团灭。'),
            'scene_exit': ('中途离场', 'subtle', '记录在离开场景后截断；未确认击杀或团灭。'),
            'unknown': ('未确认', 'muted', '没有明确的副本完成或场景重置信号；结果未确认。'),
        }
        if report.get('completion_signal_basis') == 'boss_zero_at_end_with_settlement':
            result_style['boss_kill'] = (
                '击杀', 'good', 'Boss 血量在结束边界前归零，且随后收到全队结算明细。')
        elif report.get('completion_signal_basis') == 'boss_near_zero_damage_with_settlement':
            result_style['boss_kill'] = (
                '击杀', 'good', 'Boss 血量采样未记录到归零；但末段血量低于 0.5%，对 Boss 的有效命中伤害达到其最大血量，并收到全队结算明细。')
        self.outcome_label, self.outcome_token, self.outcome_detail = result_style.get(
            result, ('未确认', 'muted', '结果未确认。'))
        if report.get('record_kind') in ('saved_damage_journal', 'saved_postcombat_skill_snapshot'):
            self.outcome_label = ''
        display_title = ("★ " if self.favorite else "") + title
        self.date_text = f"{dt:%m-%d %H:%M}"
        count = report.get('member_count', len(report['members']))
        self.date_and_party = f"{self.date_text} · {count}人" if count else self.date_text
        duration = record_duration(report)
        if report.get('record_kind') == 'saved_damage_journal':
            self.trailing_metadata = f"{report['event_count']}条"
        else:
            self.trailing_metadata = format_record_duration(duration, 1, compact=True) if duration is not None else "时长未知"
        self.subtitle = f"{self.date_and_party} · {self.trailing_metadata}"
        self.setText(display_title+"\n"+self.subtitle)
        self.setAccessibleName(("已收藏 · " if self.favorite else "") + title + " " + self.subtitle
                               + (f" · {self.outcome_label}" if self.outcome_label else ''))
        self.setToolTip(display_title+"\n"+("已收藏 · " if self.favorite else "")+self.subtitle+f"\n{encounter} / SID {report['dungeon_sid']}"
                        + ("；Boss 名称来自截图，时间为保存快照时间" if report.get('boss_display_name') else "")
                        + (f"\n结果：{self.outcome_label}。{self.outcome_detail}" if self.outcome_label else ''))
        self.update()

    def metadata_columns(self, fm, width):
        """Reserve the elapsed time before fitting the date and optional party size."""
        right = min(width, fm.horizontalAdvance(self.trailing_metadata) + 2)
        left = max(0, width - right - 6)
        value = self.date_and_party if fm.horizontalAdvance(self.date_and_party) <= left else self.date_text
        return fm.elidedText(value, Qt.ElideLeft, left), left, right

    def set_manage_mode(self, enabled):
        if self.manage_mode != enabled:
            self.manage_mode = enabled
            self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        option = QStyleOptionButton()
        self.initStyleOption(option)
        option.text = ""
        self.style().drawControl(QStyle.CE_PushButton, option, painter, self)
        p = widget_theme(self)
        painter.setFont(self.font())
        fm = painter.fontMetrics()
        line = fm.height()
        top = (self.height() - 2 * line - 2) // 2
        if self.isChecked():
            painter.fillRect(QRect(2, top, 2, 2 * line + 2), QColor(p['accent']))
        inset = 9
        title_left = inset + (self.CHECK_WIDTH + 4 if self.manage_mode else 0)
        if self.favorite:
            size = 14
            icon("star-filled", p["favorite"], size, self.devicePixelRatioF()).paint(
                painter, QRect(title_left, top + (line - size) // 2, size, size))
            title_left += size + 4
        badge_width = min(max(0, self.width() - title_left - inset),
                          fm.horizontalAdvance(self.outcome_label) + 12) if self.outcome_label else 0
        title_rect = QRect(title_left, top,
                           max(0, self.width() - title_left - inset - badge_width - (5 if badge_width else 0)), line)
        painter.setPen(QColor(p['accent_text'] if self.isChecked() else p['text']))
        painter.drawText(title_rect, Qt.AlignLeft | Qt.AlignVCenter,
                         fm.elidedText(self.title, Qt.ElideRight, title_rect.width()))
        if badge_width:
            color = QColor(p.get(self.outcome_token, p['muted']))
            badge = QRect(self.width() - inset - badge_width, top + 1, badge_width, max(1, line - 2))
            painter.setPen(QPen(color, 1))
            painter.setBrush(QColor(p['panel']))
            painter.drawRoundedRect(badge, 4, 4)
            painter.setPen(color)
            painter.drawText(badge.adjusted(4, 0, -4, 0), Qt.AlignCenter, self.outcome_label)
        meta_top = top + line + 2
        left_text, left_width, right_width = self.metadata_columns(fm, max(0, self.width() - 2 * inset))
        painter.setPen(QColor(p['accent_text'] if self.isChecked() else p['subtle']))
        painter.drawText(QRect(inset, meta_top, left_width, line), Qt.AlignLeft | Qt.AlignVCenter, left_text)
        painter.drawText(QRect(self.width() - inset - right_width, meta_top, right_width, line),
                         Qt.AlignRight | Qt.AlignVCenter, self.trailing_metadata)

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.doubleClicked.emit()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)


class RepositoryLoadWorker(QThread):
    loaded=Signal(object,object)
    def __init__(self,repository,parent=None):
        super().__init__(parent);self.repository=repository
    def run(self):
        try:
            reports,warnings=self.repository.load(lazy_battles=True)
            self.loaded.emit(reports,warnings)
        except Exception as exc:
            self.loaded.emit(None,exc)


class SavedRecordDetailWorker(QThread):
    loaded=Signal(str,object,object)
    def __init__(self,repository,record_id,parent=None):
        super().__init__(parent);self.repository=repository;self.record_id=record_id
    def run(self):
        try:self.loaded.emit(self.record_id,self.repository.load_record_detail(self.record_id),None)
        except Exception as exc:self.loaded.emit(self.record_id,None,exc)


class Window(QMainWindow):
    def __init__(self,workspace,*,defer_initial_load=False):
        super().__init__(None, Qt.Window | Qt.FramelessWindowHint | Qt.WindowSystemMenuHint
                         | Qt.WindowMinMaxButtonsHint | Qt.WindowCloseButtonHint)
        self.repo=Repository(workspace);self.reports=[];self.current=None;self.dark=False;self.report_buttons=[];self.skill_dialogs=[];self.record_manage_mode=False;self.record_checked=set()
        self.ui_preferences_record={'_ui_preferences_path':str(self.repo.workspace/'logs_research'/'ui_preferences.json') if self.repo.workspace else None,'_observation_preferences':{}}
        from yylogs.observation_preferences import preferences
        self.custom_theme_color=normalize_theme_color(preferences(self.ui_preferences_record).get(CUSTOM_THEME_COLOR_PREFERENCE))
        self.p=palette_with_custom_color(LIGHT,self.custom_theme_color)
        self.record_sort_mode=0
        self.lazy_records=bool(defer_initial_load)
        self._analysis_generation=0;self._analysis_worker=None;self._analysis_pending={}
        self._analysis_cache={};self._analysis_record=None;self._analysis_closing=False
        self._startup_worker=None
        self._record_detail_worker=None;self._record_detail_workers=set();self._record_detail_generation=0
        self._record_open_id=None
        self.analysis_timings=[]
        self._saved_record_workers=set()
        self.archive_delete_mode_enabled=False
        self.archive_checked=set()
        self.archive_rows=[]
        self.archive_delete_worker=None
        self.setAccessibleName(APP_DISPLAY_NAME)
        self.setWindowTitle(APP_DISPLAY_NAME)
        self.setWindowIcon(app_icon());self.resize(1360,880);self.setMinimumSize(1040,720)
        from yylogs.ui_shell import build_shell
        build_shell(self)
        self.resize_handles=make_resize_handles(self)
        layout_resize_handles(self)
        self.record_bulk_host.setVisible(False)
        for index, name in enumerate(TAB_ICONS):
            self.tabs.setTabIcon(index, icon(name))
        QShortcut(QKeySequence("Ctrl+R"),self,activated=self.refresh_active)
        QShortcut(QKeySequence("Ctrl+E"),self,activated=lambda:self.export('json') if self.active_section=='observation' else None)
        self.tabs.currentChanged.connect(self.update_tab_layout)
        self.apply_theme();refresh_icons(self,self.p);self.update_tab_layout()
        if defer_initial_load:
            self._startup_worker=RepositoryLoadWorker(self.repo,self)
            self._startup_worker.loaded.connect(self._initial_load_finished)
            self.reload(from_disk=False)
            self.footer.setText('正在读取战斗记录…')
            self._startup_worker.start()
        else:
            self.reload()
        self.navigate('observation')
    def _initial_load_finished(self,reports,error):
        self._startup_worker=None
        if self._analysis_closing:return
        if reports is None:
            self.empty.setText('战斗记录读取失败')
            if self.current is None:self.show_record_placeholder()
            QMessageBox.warning(self,'读取失败',f'未能读取已验证报告，原始文件没有改动。\n{error}')
            self.footer.setText('读取战斗记录失败，可点击刷新重试。')
            return
        # Preserve reports imported while the initial scan was running.
        merged={row['id']:row for row in reports}
        for row in self.reports:
            current=merged.get(row['id'])
            if current is None or current.get('_lazy_record') and not row.get('_lazy_record'):
                merged[row['id']]=row
        from yylogs.data import apply_record_preferences
        self.reports=list(merged.values())
        apply_record_preferences(self.reports,self.repo._preferences())
        self.report_warnings=list(error or [])+list(getattr(self,'report_warnings',[]))
        self.reload(from_disk=False)
    def navigate(self,key):
        if self.archive_delete_worker is not None:
            self.section_buttons[self.active_section].setChecked(True)
            return
        from yylogs.ui_shell import navigate
        navigate(self,key)
    def choose_storage_folder(self):
        target=QFileDialog.getExistingDirectory(self,'选择数据保存文件夹',str(self.repo.workspace or Path.home()))
        if target:self.change_storage_folder(Path(target))
    def reset_storage_folder(self):
        self.change_storage_folder(None)
    def change_storage_folder(self,target):
        from yylogs.runtime_paths import save_workspace
        try:
            destination=save_workspace(target)
        except (OSError,ValueError,TypeError) as exc:
            QMessageBox.warning(self,'保存目录失败',str(exc));return
        self.storage_pending_label.setText('重启后保存到：'+str(destination))
        self.storage_pending_label.show()
        QMessageBox.information(self,'保存目录已更新',
            f'重启 {APP_DISPLAY_NAME} 后生效。采集档案和战斗记录将保存到所选文件夹。\n'
            '旧数据保留在原位置，不自动搬移；切回原目录可查看，也可通过导出、导入转移战斗记录。')
    def refresh_active(self):
        if self.archive_delete_worker is not None:
            return
        if self._startup_worker is not None and self._startup_worker.isRunning():
            return
        if self.active_section=='archive':self.refresh_archives()
        else:self.reload()
    def refresh_archives(self):
        if self.archive_delete_worker is not None:
            return
        from yylogs.ui_shell import refresh_archives
        refresh_archives(self)
    def filter_archives(self,query):
        query=query.strip().casefold();visible=0
        for index,row in enumerate(getattr(self,'archive_rows',[])):
            match=not query or query in ' '.join(row['values']).casefold()
            self.archive_table.setRowHidden(index,not match);visible+=bool(match)
        self.archive_count.setText(f'{visible} 条记录')
        self.archive_empty.setText('没有匹配的采集档案' if query else '暂无采集档案')
        self.archive_results.setCurrentWidget(self.archive_table if visible else self.archive_empty)
        self.update_archive_selection()
    def set_archive_delete_mode(self,enabled):
        if self.archive_delete_worker is not None:
            return
        from yylogs.archive_actions import set_mode
        set_mode(self,enabled)
        self.archive_select_mode.setText('退出多选' if enabled else '多选删除')
        if enabled:
            self.archive_select_mode.clicked.disconnect()
            self.archive_select_mode.clicked.connect(lambda:self.set_archive_delete_mode(False))
        else:
            self.archive_select_mode.clicked.disconnect()
            self.archive_select_mode.clicked.connect(lambda:self.set_archive_delete_mode(True))
    def archive_item_changed(self,item):
        from yylogs.archive_actions import check_changed
        check_changed(self,item)
    def select_all_archives(self,clear=False):
        from yylogs.archive_actions import select_all
        select_all(self,clear)
    def selected_archive(self):
        row=self.archive_table.currentRow()
        entries=getattr(self,'archive_rows',[])
        return entries[row] if 0<=row<len(entries) and not self.archive_table.isRowHidden(row) else None
    def update_archive_selection(self):
        row=self.selected_archive()
        rows=selected_rows(self)
        single=self.archive_delete_worker is None and not self.archive_delete_mode_enabled
        self.archive_folder_button.setEnabled(row is not None and single)
        self.archive_open_button.setEnabled(bool(row and row['ready']) and single)
        self.archive_import_button.setEnabled(bool(row) and single)
        self.archive_delete_button.setEnabled(self.archive_delete_worker is None
            and bool(rows) and all(row['deletable'] for row in rows))
        self.archive_selection_count.setText(f'已选 {len(rows)} 次' if self.archive_delete_mode_enabled else '')
    def delete_selected_archive(self):
        delete_selected(self)
    def start_archive_delete(self,worker):
        self.archive_delete_worker=worker
        self.sections.setEnabled(False)
        for button in self.section_buttons.values():button.setEnabled(False)
        self.refresh_button.setEnabled(False)
        self.update_archive_selection()
        self.archive_delete_progress("正在核验采集档案…")
        worker.progress.connect(self.archive_delete_progress)
        worker.finished.connect(self.finish_archive_delete)
        worker.start()
    def archive_delete_progress(self,message):
        if self.archive_delete_worker is not None:
            self.footer.setText(message)
    def finish_archive_delete(self):
        worker=self.archive_delete_worker
        self.archive_checked.difference_update(worker.deleted)
        self.archive_delete_worker=None
        self.sections.setEnabled(True)
        for button in self.section_buttons.values():button.setEnabled(True)
        self.refresh_button.setEnabled(True)
        count=len(worker.deleted)
        error=worker.error
        worker.deleteLater()
        self.refresh_archives()
        self.archive_note.setText(f"已删除 {count} 次采集")
        self.footer.setText(f"已删除 {count} 条采集记录")
        if error is not None:
            QMessageBox.warning(self,"删除未全部完成",f"已删除 {count} 次采集。\n{error}")
    def open_selected_archive(self):
        if self.archive_delete_mode_enabled or self.archive_delete_worker is not None:
            return
        row=self.selected_archive()
        if row and row['ready']:self.show_manual_capture(row['folder'])
    def import_selected_archive(self):
        row=self.selected_archive()
        if not row:
            return
        try:
            report=import_capture(row["folder"],self.repo.battle_store)
            self.reload()
            self.select(next(r for r in self.reports if r["id"]==report["id"]))
            self.navigate("observation")
            self.footer.setText("已导入战斗记录：原始采集保留在采集档案。")
        except (OSError,ValueError,KeyError,TypeError) as exc:
            QMessageBox.warning(self,"导入失败","本次采集没有改动。\n"+str(exc))
    def open_archive_folder(self):
        row=self.selected_archive()
        if row:QDesktopServices.openUrl(QUrl.fromLocalFile(str(row['folder'])))
    def show_manual_capture(self,folder):
        if self.archive_delete_worker is not None:
            return
        try:
            folder=Path(folder).resolve();base=(Path(self.repo.workspace)/"logs_research/manual_captures").resolve()
            if folder.parent!=base:raise ValueError("采集目录不属于当前工作区")
            if (folder/'packet_records.json').is_file():
                from yylogs.local_json import read_json
                from yylogs.battle_records import load_record
                ids=(read_json(folder/'packet_records.json') or {}).get('record_ids') or []
                if not ids:raise ValueError('尚无已保存的战斗记录')
                last=ids[-1]
                if not isinstance(last,str) or len(last)!=31 or not last.startswith('battle_') or any(c not in '0123456789abcdef' for c in last[7:]):
                    raise ValueError('战斗记录标识无效')
                report=load_record(self.repo.battle_store/last)
                self.reports=[r for r in self.reports if r['id']!=report['id']]+[report]
                self.reload(from_disk=False)
                self.select(report)
                self.navigate('observation')
                return
            if (folder/'packet_capture_result.json').is_file():
                report=import_capture(folder,self.repo.battle_store)
                self.reload();self.select(next(r for r in self.reports if r['id']==report['id']))
                self.navigate('observation')
                return
            from yylogs.self_buff_timeline import build_timeline
            from yylogs.self_buff_views import SelfBuffTimelineDialog
            folder=Path(folder).resolve();base=(Path(self.repo.workspace)/"logs_research/manual_captures").resolve()
            if folder.parent!=base:raise ValueError("采集目录不属于当前工作区")
            report=build_timeline(folder);dialog=SelfBuffTimelineDialog(report,self.p,self,capture_folder=folder,
                                                                      record_store=self.repo.battle_store)
            dialog.linked_record.connect(self.settlement_record_added)
            # A saved manual session opens the verified battle view, never
            # silently promotes preparation/tail diagnostics into combat time.
            dialog.setAttribute(Qt.WA_DeleteOnClose);dialog.show();self.self_buff_dialog=dialog
        except (OSError,ValueError,KeyError,TypeError) as exc:QMessageBox.warning(self,"本次记录暂不可用",str(exc))
    def closeEvent(self,event):
        if self.archive_delete_worker is not None and self.archive_delete_worker.isRunning():
            event.ignore()
            return
        self._analysis_closing=True
        startup_worker=self._startup_worker
        if startup_worker and startup_worker.isRunning():
            if not startup_worker.wait(2000):
                event.ignore();QTimer.singleShot(100,self.close);return
            self._startup_worker=None
        saved_workers=list(self._saved_record_workers)
        for saved_worker in saved_workers:
            if saved_worker.isRunning() and not saved_worker.wait(2000):
                event.ignore();QTimer.singleShot(100,self.close);return
        self._saved_record_workers.clear()
        worker=self._analysis_worker
        if worker and worker.isRunning():
            worker.requestInterruption()
            if not worker.wait(2000):
                event.ignore();QTimer.singleShot(100,self.close);return
        # Closing the parent destroys child dialogs without delivering their
        # closeEvent. Stop local readers before their QThreads can be destroyed.
        from yylogs.damage_candidate_views import DamageCandidateDialog
        readers=self.findChildren(DamageCandidateDialog)
        from yylogs.member_status_views import MemberStatusPage
        for page in self.findChildren(MemberStatusPage):
            if not page.stop_worker():
                event.ignore();QTimer.singleShot(100,self.close);return
        detail_workers=[worker for dialog in readers for worker in
                        (dialog.worker,dialog.settlement_worker,dialog.link_worker) if worker is not None]
        for worker in detail_workers:
            if worker.isRunning():worker.requestInterruption()
        for worker in detail_workers:
            if worker.isRunning() and not worker.wait(2000):
                event.ignore();QTimer.singleShot(100,self.close);return
        event.accept()
    def show_self_buff_timeline(self):
        try:
            base=(self.repo.workspace/'logs_research/manual_captures').resolve()
            pointer=base/'latest_saved.json'
            if not pointer.is_file():
                raise ValueError('没有已保存的采集档案')
            item=json.loads(pointer.read_text(encoding='utf-8-sig'))
            folder=base/Path(item['folder']).name
            self.show_manual_capture(folder)
        except (OSError,ValueError,KeyError,TypeError) as exc:
            QMessageBox.warning(self,'最近时间轴暂不可用',str(exc))
    def update_tab_layout(self,*args):
        records=getattr(self,'active_section','observation')=='observation'
        self._refresh_tab_icons()
        opened=bool(self.current and self._record_open_id==self.current['id'])
        loading_record=bool(opened and self.current.get('_lazy_record'))
        if records and opened and not loading_record:self.ensure_analysis_tab(self.tabs.currentIndex())
        if records and self.tabs.currentIndex() in getattr(self,'loaded_analysis_tabs',set()):
            page=self.tabs.currentWidget()
            if getattr(self,'_last_analysis_visible',None) is not page:
                from yylogs.analysis_loading import reveal_page
                reveal_page(page);self._last_analysis_visible=page
        else:self._last_analysis_visible=None
        if opened and not loading_record:self.caption.setText(getattr(self,'history_caption',''))
        self.export_button.setEnabled(records and opened)
        self.export_button.setToolTip('导出当前选中的记录；不导出其他会话或历史诊断')
    def _refresh_tab_icons(self):
        icon_size = self.tabs.iconSize().width()
        for index,name in enumerate(TAB_ICONS):
            color=self.p["accent_text"] if self.tabs.currentIndex()==index else self.p["muted"]
            symbol=icon(name,color,icon_size,self.devicePixelRatioF())
            if self.tabs.tabIcon(index).cacheKey()!=symbol.cacheKey():self.tabs.setTabIcon(index,symbol)
    def apply_theme(self):
        self.setStyleSheet(workbench_styles(self.p))
        self.setPalette(native_palette(self.palette(), self.p))
        if hasattr(self, "theme"):
            self.theme.setText("切换浅色" if self.dark else "切换深色")
            self.theme.setProperty("uiIcon", "sun" if self.dark else "moon")
            self.theme.setAccessibleName(self.theme.text())
            self.theme.setToolTip(self.theme.text())
        if hasattr(self, 'theme_color_button'):
            self.theme_color_button.setText(self.p['accent'].upper())
            self.theme_color_button.setAccessibleDescription('当前颜色 '+self.p['accent'].upper()+'；应用于界面强调色和自身 Buff 条')
            self.theme_color_button.setToolTip('选择颜色并应用到主界面与自身 Buff 条')
            self.theme_color_button.setStyleSheet(
                f"QPushButton#themeColorButton{{background:{self.p['primary']};color:{self.p['primary_text']};"
                f"border:1px solid {self.p['line']};padding:5px 12px;border-radius:6px}}"
                f"QPushButton#themeColorButton:hover{{background:{self.p['primary_hover']}}}"
                f"QPushButton#themeColorButton:focus{{border:2px solid {self.p['accent']}}}")
            self.theme_color_reset_button.setEnabled(self.custom_theme_color is not None)
    def arrange_metrics(self):
        if not hasattr(self,'metric_cards'):return
        compact = self.width() < 1200
        side_margins = self.sidebar.layout().contentsMargins()
        sidebar_width = max(132 if compact else 148,
                            max(button.sizeHint().width() for button in self.section_buttons.values())
                            + side_margins.left() + side_margins.right())
        self.sidebar.setFixedWidth(sidebar_width)
        self.record_list_panel.setMinimumWidth(0)
        inset = 8 if compact else 12
        self.main.box.setContentsMargins(inset, 12, inset, 6)
        if not self.metric_cards:return
        margins = self.metrics.contentsMargins()
        metric_width = max(card.sizeHint().width() for card in self.metric_cards)
        # Leave room for the history rail, the outer gutters and a content scrollbar.
        available = self.width() - sidebar_width - 82 - margins.left() - margins.right()
        columns = 4 if 4 * metric_width + 3 * self.metrics.horizontalSpacing() <= available else 2
        first = self.metrics.itemAtPosition(0, 0)
        if first and first.widget() is self.metric_cards[0] and getattr(self, '_metric_columns', None) == columns:
            return
        self._metric_columns = columns
        for card in self.metric_cards:self.metrics.removeWidget(card)
        for i,card in enumerate(self.metric_cards):self.metrics.addWidget(card,i//columns,i%columns)
        for i in range(4):self.metrics.setColumnStretch(i,1 if i<columns else 0)
    def resizeEvent(self,event):
        super().resizeEvent(event)
        if hasattr(self,'metrics'):self.arrange_metrics()
        if hasattr(self,'resize_handles'):layout_resize_handles(self)
    def changeEvent(self,event):
        super().changeEvent(event)
        if event.type()==QEvent.WindowStateChange and hasattr(self,'resize_handles'):
            layout_resize_handles(self)
            update_maximize_button(self)
    def toggle_theme(self):
        self.dark=not self.dark;self.p=palette_with_custom_color(DARK if self.dark else LIGHT,self.custom_theme_color);self.apply_theme();refresh_icons(self,self.p);self.update_tab_layout()
        self.refresh_theme_dependent_content()
    def choose_theme_color(self):
        initial=QColor(self.custom_theme_color or (DARK if self.dark else LIGHT)['accent'])
        color=QColorDialog.getColor(initial,self,'选择界面主题颜色')
        if not color.isValid():return
        self.custom_theme_color=color.name(QColor.HexRgb).upper()
        self._save_theme_color()
        self.p=palette_with_custom_color(DARK if self.dark else LIGHT,self.custom_theme_color)
        self.apply_theme();refresh_icons(self,self.p);self.update_tab_layout()
        self.refresh_theme_dependent_content()
    def reset_theme_color(self):
        self.custom_theme_color=None
        self._save_theme_color()
        self.p=DARK if self.dark else LIGHT
        self.apply_theme();refresh_icons(self,self.p);self.update_tab_layout()
        self.refresh_theme_dependent_content()
    def _save_theme_color(self):
        from yylogs.observation_preferences import save_preference
        try:
            save_preference(self.ui_preferences_record,CUSTOM_THEME_COLOR_PREFERENCE,self.custom_theme_color)
        except (OSError,ValueError,TypeError) as exc:
            QMessageBox.warning(self,'主题颜色无法保存',str(exc))
    def refresh_theme_dependent_content(self):
        self.sync_favorite_button()
        if self.current and self._record_open_id==self.current['id']:
            if self.current.get("_lazy_record"):
                worker=self._record_detail_worker
                if worker and worker.isRunning() and worker.record_id==self.current['id']:
                    self.show_record_loading()
                else:
                    self.show_record_placeholder()
            else:self.render()
        else:
            self.show_record_placeholder()
    def clear_layout(self,layout):
        while layout.count():
            item=layout.takeAt(0)
            if item.widget():item.widget().hide();item.widget().deleteLater()
    def ordered_history(self):
        if not self.record_sort_mode:
            return self.reports
        direction = 1 if self.record_sort_mode == 1 else -1

        def by_duration(report):
            value = record_duration(report)
            return (value is None, direction * value if value is not None else 0)

        return sorted(self.reports, key=by_duration)
    def sync_record_sort_button(self):
        text, hint = RECORD_SORT_STATES[self.record_sort_mode]
        self.record_sort_button.setText(text)
        self.record_sort_button.setChecked(bool(self.record_sort_mode))
        self.record_sort_button.setAccessibleName("战斗记录排序："+text)
        self.record_sort_button.setToolTip(hint)
    def cycle_record_sort(self):
        self.record_sort_mode = (self.record_sort_mode + 1) % len(RECORD_SORT_STATES)
        self.sync_record_sort_button()
        self.reorder_record_rows()
        self.history_scroll.verticalScrollBar().setValue(0)
    def link_history_tab_order(self):
        previous = self.record_bulk_delete_button
        for report, button in self.report_buttons:
            _, check = self.record_rows[report["id"]]
            QWidget.setTabOrder(previous, check)
            QWidget.setTabOrder(check, button)
            previous = button
    def reorder_record_rows(self):
        ordered = self.ordered_history()
        ids = [report["id"] for report in ordered]
        if ids == [report["id"] for report, _ in self.report_buttons]:
            return
        buttons = {report["id"]: button for report, button in self.report_buttons}
        # Reuse rows so filters, checked boxes and current detail stay intact.
        for index in reversed(range(len(self.report_buttons))):
            self.history.takeAt(index)
        self.report_buttons = [(report, buttons[report["id"]]) for report in ordered]
        for index, record_id in enumerate(ids):
            self.history.insertWidget(index, self.record_rows[record_id][0])
        self.link_history_tab_order()
    def reload(self,*,from_disk=True):
        old=self.current['id'] if self.current else None
        try:
            if from_disk:self.reports,self.report_warnings=self.repo.load(lazy_battles=self.lazy_records)
            warnings=getattr(self,'report_warnings',[])
        except (OSError,ValueError,KeyError,TypeError) as e:
            QMessageBox.warning(self,"读取失败",f"未能读取已验证报告，原始文件没有改动。\n{e}");return
        self.clear_layout(self.history);self.report_buttons=[];self.record_rows={}
        if hasattr(self,'group'):self.group.deleteLater()
        self.group=QButtonGroup(self);self.group.setExclusive(True)
        self.record_checked.intersection_update(r["id"] for r in self.reports)
        for r in self.ordered_history():
            button=RecordButton(r)
            row = QWidget()
            row.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            row_layout = QGridLayout(row)
            row_layout.setContentsMargins(0, 0, 0, 0)
            row_layout.addWidget(button, 0, 0)
            check=QCheckBox();check.setAccessibleName("选择战斗记录 "+button.title)
            check.setFixedSize(RecordButton.CHECK_WIDTH, 22)
            # Share just the title line with the checkbox, not the metadata width.
            check_slot = QVBoxLayout()
            check_slot.setContentsMargins(9, 6, 0, 0)
            check_slot.addWidget(check, 0, Qt.AlignLeft | Qt.AlignTop)
            check_slot.addStretch(1)
            row_layout.addLayout(check_slot, 0, 0)
            check.blockSignals(True);check.setChecked(r["id"] in self.record_checked);check.blockSignals(False)
            check.stateChanged.connect(lambda state,record=r:self.record_checked_changed(record,state))
            button.clicked.connect(lambda checked=False,record_id=r["id"]:self.select_record_id(record_id))
            button.doubleClicked.connect(lambda record_id=r["id"]:self.open_record_id(record_id))
            self.group.addButton(button);self.history.addWidget(row)
            self.report_buttons.append((r,button));self.record_rows[r["id"]]=(row,check)
        self.empty=label("正在读取记录列表…" if self._startup_worker is not None else "暂无匹配的已验证记录","muted")
        self.empty.setWordWrap(True);self.history.addWidget(self.empty)
        self.link_history_tab_order()
        self.filter_reports(self.search.text())
        selected=next((r for r in self.reports if r['id']==old),None)
        if selected is not None:
            if self._record_open_id==old:self.select(selected)
            else:self.select_record_id(old)
        else:
            fallback=next((r for r in self.reports if not r.get('_lazy_record')),None)
            if fallback is not None:self.select(fallback)
            else:
                self.current=None
                self.show_record_placeholder()
        self.footer.setText(f'{len(warnings)} 条记录读取失败，请查看诊断' if warnings else '')
        self.update_record_actions()
    def show_record_placeholder(self):
        self._record_open_id=None
        self._analysis_generation+=1;self._analysis_pending.clear();self._analysis_cache.clear()
        self._analysis_record=None
        if self._analysis_worker:self._analysis_worker.requestInterruption()
        self.metric_container.setParent(self.main);self.metric_container.hide()
        self.record_title.setText('战斗概览');self.caption.setText('')
        self.loaded_analysis_tabs=set()
        self.clear_layout(self.metrics);self.metric_cards=[]
        previous=self.tabs.blockSignals(True)
        try:
            message="未选择战斗记录" if self.reports else "暂无战斗记录"
            for i in range(len(TAB_NAMES)):
                if self._startup_worker is not None:
                    from yylogs.analysis_loading import AnalysisLoadingPage
                    page=AnalysisLoadingPage(self.p,'战斗记录列表')
                else:
                    page=empty_page(message,self.p,"swords")
                self.replace_page(i,page)
        finally:
            self.tabs.blockSignals(previous)
        self.update_tab_layout()
    def filter_reports(self,text):
        query=text.strip().casefold();count=0
        filter_value=(self.record_filter.currentData() if hasattr(self,'record_filter') else 'all')
        favorites=self.record_view_tabs.currentIndex()==1
        total=0
        for r,b in self.report_buttons:
            row,_=self.record_rows[r["id"]]
            haystack=" ".join([r.get("display_name",""),r.get("encounter_label",""),b.text(),r.get('account',''),str(r.get('dungeon_sid',''))]+[m['name'] for m in r.get('members',[])]).casefold()
            outcome=r.get('record_outcome','unknown')
            if r.get('kill_verified') is True or r.get('dungeon_complete_verified') is True:outcome='boss_kill'
            in_view=not favorites or bool(r.get('favorite'))
            total+=in_view
            visible=in_view and (filter_value=='all' or outcome==filter_value) and (not query or query in haystack)
            row.setVisible(visible);b.setVisible(visible);count+=visible
        if hasattr(self,'empty'):
            message=('正在读取记录列表…' if self._startup_worker is not None else
                     '暂无收藏的战斗记录' if favorites and total==0 else '暂无匹配的战斗记录')
            self.empty.setText(message);self.empty.setVisible(count==0)
        filtered=(bool(query) or filter_value!='all')
        self.record_count.setText(f"{count}/{total} 条" if filtered else f"{count} 条")
        self.update_record_actions()
    def switch_record_view(self,_index):
        self.set_record_manage_mode(False)
        self.filter_reports(self.search.text())
        self.history_scroll.verticalScrollBar().setValue(0)
    def select(self,report):
        report=next((row for row in self.reports if row["id"]==report["id"]),report)
        changed=self._record_open_id!=report['id'] or self.current is not report
        self.current=report
        self._record_open_id=report['id']
        for r,b in self.report_buttons:b.setChecked(r['id']==report['id'])
        if report.get("_lazy_record"):
            self.load_record_detail(report['id']);self.update_record_actions();return
        if changed:
            if self.footer.text()=='正在读取本场战斗记录…':self.footer.setText('')
            self.render()
        self.update_record_actions()
    def select_record_id(self,record_id):
        report=next((row for row in self.reports if row['id']==record_id),None)
        if report is None:return
        self.current=report
        for row,button in self.report_buttons:
            button.setChecked(row['id']==record_id)
        if self._record_open_id is not None and self._record_open_id!=record_id:
            self.show_record_placeholder()
        self.update_record_actions()
    def open_record_id(self,record_id):
        report=next((row for row in self.reports if row['id']==record_id),None)
        if report is None:return
        blocked=self.tabs.blockSignals(True)
        self.tabs.setCurrentIndex(0)
        self.tabs.blockSignals(blocked)
        self.select(report)
        self.navigate('observation')
    def load_record_detail(self,record_id):
        report=next((row for row in self.reports if row['id']==record_id),None)
        if report is None or not report.get('_lazy_record'):return
        worker=next((item for item in self._record_detail_workers
                     if item.isRunning() and item.record_id==record_id),None)
        if worker is not None:
            self._record_detail_worker=worker
            self.show_record_loading()
            return
        self.current=report
        self.show_record_loading()
        self._record_detail_generation+=1;generation=self._record_detail_generation
        worker=SavedRecordDetailWorker(self.repo,record_id,self)
        self._record_detail_worker=worker;self._record_detail_workers.add(worker);self._saved_record_workers.add(worker)
        worker.loaded.connect(lambda rid,value,error,w=worker,g=generation:self._record_detail_loaded(w,g,rid,value,error))
        worker.start();self.footer.setText('正在读取本场战斗记录…');self.update_record_actions()
    def show_record_loading(self,error=None):
        self._analysis_generation+=1;self._analysis_pending.clear();self._analysis_cache.clear();self._analysis_record=None
        if self._analysis_worker:self._analysis_worker.requestInterruption()
        self.metric_container.setParent(self.main);self.metric_container.hide();self.clear_layout(self.metrics);self.metric_cards=[]
        encounter=self.current.get('encounter_label') or '战斗记录'
        self.record_title.setText(self.current.get('display_name') or encounter)
        self.caption.setText("读取失败" if error else "正在读取本场记录")
        self.loaded_analysis_tabs=set();self.tabs.blockSignals(True)
        for i in range(len(TAB_NAMES)):
            from yylogs.analysis_loading import AnalysisLoadingPage
            page=AnalysisLoadingPage(self.p,'本场战斗记录',
                lambda checked=False,record_id=self.current['id']:self.open_record_id(record_id))
            if error:page.failed(str(error),'本场战斗记录读取失败')
            self.replace_page(i,page)
        self.tabs.blockSignals(False);self.update_tab_layout()
        if error:self.footer.setText(f"战斗记录读取失败：{error}")
    def _record_detail_loaded(self,worker,generation,record_id,report,error):
        self._saved_record_workers.discard(worker)
        self._record_detail_workers.discard(worker)
        if self._record_detail_worker is worker:self._record_detail_worker=None
        if self._analysis_closing:return
        if report is None:
            if self._record_open_id==record_id:self.show_record_loading(error)
            elif not self._record_detail_workers and self.footer.text()=='正在读取本场战斗记录…':self.footer.setText('')
            return
        try:
            self.repo.cache_confirmed_outcome(report)
        except (OSError, ValueError, TypeError):
            # The full result remains available in memory; a later launch can
            # safely recompute it if the sidecar could not be saved.
            pass
        index=next((i for i,row in enumerate(self.reports) if row['id']==record_id),None)
        if index is None:return
        prior=self.reports[index]
        if 'favorite' in prior:report['favorite']=prior['favorite']
        if prior.get('display_name_is_custom'):
            report['display_name']=prior['display_name']
            report['display_name_is_custom']=True
        self.reports[index]=report
        for position,(row,button) in enumerate(self.report_buttons):
            if row['id']==record_id:
                button.set_record(report)
                self.record_rows[record_id][1].setAccessibleName("选择战斗记录 "+button.title)
                self.report_buttons[position]=(report,button)
                break
        if self.record_sort_mode:
            self.reorder_record_rows()
        self.filter_reports(self.search.text())
        if self._record_open_id!=record_id:
            if self.current and self.current['id']==record_id:self.current=report
            if not self._record_detail_workers and self.footer.text()=='正在读取本场战斗记录…':self.footer.setText('')
            return
        self.current=report;self.footer.setText('');self.render();self.update_record_actions()
    def can_manage_record(self,report):
        if not report.get("record_folder"):
            return False
        try:
            folder=Path(report["record_folder"]).resolve()
            store=Path(self.repo.battle_store).resolve()
            return folder.parent==store and folder.name.startswith("battle_") and folder.is_dir()
        except (OSError,ValueError):
            return False
    def record_checked_changed(self,report,state):
        if not self.record_manage_mode:
            return
        if state:
            self.record_checked.add(report["id"])
        else:
            self.record_checked.discard(report["id"])
        self.update_record_actions()
    def set_record_manage_mode(self,enabled):
        self.record_manage_mode=bool(enabled)
        self.record_bulk_host.setVisible(self.record_manage_mode)
        self.record_manage_button.setChecked(self.record_manage_mode)
        action = "退出多选" if self.record_manage_mode else "多选战斗记录"
        self.record_manage_button.setToolTip(action)
        self.record_manage_button.setAccessibleName(action)
        if not self.record_manage_mode:
            self.record_checked.clear()
            for _,check in self.record_rows.values():
                check.blockSignals(True);check.setChecked(False);check.blockSignals(False)
        self.update_record_actions()
    def select_all_records(self,clear=False):
        if not self.record_manage_mode:
            self.set_record_manage_mode(True)
        visible_ids=set()
        for report,_ in self.report_buttons:
            row,check=self.record_rows[report["id"]]
            if not row.isHidden() and self.can_manage_record(report):
                visible_ids.add(report["id"])
                check.blockSignals(True);check.setChecked(not clear);check.blockSignals(False)
        if clear:
            self.record_checked.difference_update(visible_ids)
        else:
            self.record_checked.update(visible_ids)
        self.update_record_actions()
    def update_record_actions(self):
        if not hasattr(self,"record_bulk_host"):
            return
        selected=[r for r in self.reports if r["id"] in self.record_checked and self.can_manage_record(r)]
        current=self.visible_selected_record()
        current_manage=current is not None and self.can_manage_record(current)
        for report,button in getattr(self,"report_buttons",[]):
            _,check=self.record_rows[report["id"]]
            button.set_manage_mode(self.record_manage_mode)
            check.setVisible(self.record_manage_mode)
            check.setEnabled(self.can_manage_record(report))
        self.record_selection_count.setText(
            f"已选 {len(selected)} 条" if self.record_manage_mode else "")
        self.record_rename_button.setEnabled(current_manage)
        bulk_delete=self.record_manage_mode and bool(selected)
        delete_label='删除选中记录' if self.record_manage_mode else '删除当前记录'
        self.record_delete_button.setAccessibleName(delete_label)
        self.record_delete_button.setToolTip(delete_label)
        self.record_delete_button.setEnabled(bulk_delete if self.record_manage_mode else current_manage)
        self.record_sort_button.setEnabled(bool(self.reports))
        self.sync_favorite_button()
        self.record_bulk_delete_button.setEnabled(bulk_delete)
        self.record_select_all_button.setEnabled(any(
            not self.record_rows[report["id"]][0].isHidden() and self.can_manage_record(report)
            for report,_ in getattr(self,"report_buttons",[])))
        self.record_clear_button.setEnabled(bool(self.record_checked))
    def visible_selected_record(self):
        if self.current:
            row=self.record_rows.get(self.current['id'])
            if row is not None and not row[0].isHidden():return self.current
        return None
    def toggle_record_favorite(self):
        report=self.visible_selected_record()
        if report is None:
            return
        try:
            favorite=self.repo.set_favorite(report,not report.get("favorite"))
        except (OSError,ValueError,KeyError,TypeError) as exc:
            QMessageBox.warning(self,"收藏未保存",str(exc))
            return
        report["favorite"]=favorite
        self.reload(from_disk=False)
        self.footer.setText("已加入收藏夹。" if favorite else "已取消收藏。")
    def sync_favorite_button(self):
        button=getattr(self,"record_favorite_button",None)
        if button is None:
            return
        report=self.visible_selected_record()
        favorite=bool(report and report.get("favorite"))
        button.setEnabled(report is not None)
        button.setText("")
        label="取消收藏当前记录" if favorite else "收藏当前记录"
        button.setAccessibleName(label)
        button.setToolTip(label)
        button.setIcon(icon("star-filled" if favorite else "star",
                            self.p["favorite" if favorite else "text"],18,button.devicePixelRatioF()))

    def rename_selected_record(self):
        report=self.visible_selected_record()
        if report is None or not self.can_manage_record(report):
            return
        value,accepted=QInputDialog.getText(self,"重命名战斗记录","记录名称：",text=report.get("display_name",""))
        if not accepted:
            return
        try:
            report["display_name"]=self.repo.rename_record(report,value)
            self.reload(from_disk=False)
            self.footer.setText("战斗记录名称已更新。")
        except (OSError,ValueError,KeyError,TypeError) as exc:
            QMessageBox.warning(self,"重命名失败",str(exc))
    def delete_selected_records(self,*,single=False):
        if self.record_manage_mode and not single:
            targets=[r for r in self.reports if r["id"] in self.record_checked and self.can_manage_record(r)]
        else:
            current=self.visible_selected_record()
            targets=[current] if current is not None and self.can_manage_record(current) else []
        if not targets:
            return
        favorite_count = sum(bool(report.get('favorite')) for report in targets)
        dialog = RecordDeleteDialog(self, [r.get("display_name") or r["id"] for r in targets],
                                    favorite_count=favorite_count)
        answer = dialog.exec()
        dialog.deleteLater()
        if answer != QDialog.Accepted:
            return
        deleted=0
        try:
            for report in targets:
                self.repo.delete_record(report)
                self.reports=[r for r in self.reports if r["id"]!=report["id"]]
                deleted+=1
        except (OSError,ValueError,KeyError,TypeError) as exc:
            QMessageBox.warning(self,"删除未全部完成",f"已删除 {deleted} 条。\n{exc}")
        self.record_checked.clear()
        self.reload(from_disk=False)
        self.record_checked.clear()
        self.update_record_actions()
        self.footer.setText(f"已删除 {deleted} 条战斗记录及对应独立日志；旧版共享采集档案已保留。")
    def card(self,title,value,note):
        card = QWidget()
        box = QVBoxLayout(card);box.setContentsMargins(0,0,0,0);box.setSpacing(4)
        amount = label(value,"metric")
        font = amount.font()
        if font.pixelSize() > 0:
            font.setPixelSize(round(font.pixelSize() * 1.6))
        elif font.pointSizeF() > 0:
            font.setPointSizeF(font.pointSizeF() * 1.6)
        amount.setFont(font)
        amount.setAccessibleName(title + "：" + value)
        box.addWidget(amount)
        box.addWidget(label(title,"metricLabel"))
        card.setToolTip(note)
        return card
    def page(self):
        scroll=QScrollArea(self.tabs);scroll.setWidgetResizable(True);scroll.setFrameShape(QFrame.NoFrame);content=QWidget();box=QVBoxLayout(content);box.setContentsMargins(0,10,0,12);box.setSpacing(10);scroll.setWidget(content);return scroll,box
    def replace_page(self,index,page):
        old=self.tabs.widget(index)
        selected_index=self.tabs.currentIndex()
        from yylogs.member_status_views import MemberStatusPage
        members=([old] if isinstance(old,MemberStatusPage) else old.findChildren(MemberStatusPage))
        for member_page in members:
            if not member_page.stop_worker():
                # Retain the object until its bounded local reader has finished.
                old.hide();self.tabs.removeTab(index);self.tabs.insertTab(index,page,TAB_NAMES[index])
                self.tabs.setCurrentIndex(selected_index)
                member_page.worker.finished.connect(old.deleteLater)
                self._refresh_tab_icons()
                return
        self.tabs.removeTab(index);self.tabs.insertTab(index,page,TAB_NAMES[index]);self.tabs.setCurrentIndex(selected_index);old.hide();old.deleteLater()
        # Page replacement is also used by the lazy analysis loader. Refreshing
        # layout here re-entered ensure_analysis_tab before its pending state
        # was registered, recursively creating loading pages until the UI broke.
        self._refresh_tab_icons()
    def ensure_analysis_tab(self,index):
        if index not in TAB_RECIPIENTS:return
        if index in getattr(self,'loaded_analysis_tabs',set()):
            page = self.tabs.widget(index)
            if hasattr(page, 'sync_own_selection'):page.sync_own_selection()
            return
        if self.current is None:return
        if index in self._analysis_pending:return
        recipient=TAB_RECIPIENTS[index]
        if recipient in self._analysis_cache:
            self._install_analysis_page(index,self._analysis_cache[recipient]);return
        from yylogs.analysis_loading import AnalysisLoadingPage
        page=AnalysisLoadingPage(self.p,TAB_NAMES[index],lambda:self._retry_analysis(index))
        # Publish the pending page before replacing the widget: any tab signal
        # delivered during the swap must observe the in-flight load.
        self._analysis_pending[index]=page
        blocked=self.tabs.blockSignals(True)
        try:
            self.replace_page(index,page)
            self.tabs.setCurrentIndex(index)
        finally:self.tabs.blockSignals(blocked)
        QTimer.singleShot(0,self._pump_analysis)
    def _retry_analysis(self,index):
        self._analysis_pending.pop(index,None)
        self.ensure_analysis_tab(index)
    def _pump_analysis(self):
        if self._analysis_closing or self._analysis_worker is not None or not self._analysis_pending:return
        index=self.tabs.currentIndex()
        if index not in self._analysis_pending:index=next(iter(self._analysis_pending))
        from yylogs.analysis_loading import AnalysisPreparation
        worker=AnalysisPreparation(self.current,TAB_RECIPIENTS[index],
            self._analysis_generation,self)
        worker.tab_index=index;self._analysis_worker=worker
        worker.finished.connect(self._analysis_finished);worker.start()
    def _analysis_finished(self):
        worker=self.sender()
        if worker is not self._analysis_worker:return
        self._analysis_worker=None
        try:
            if (self._analysis_closing or worker.generation!=self._analysis_generation
                    or worker.record is not self.current):return
            index=worker.tab_index
            loading=self._analysis_pending.get(index)
            if loading is None:return
            if worker.error:
                loading.failed(worker.error);self._analysis_pending.pop(index,None);return
            updated = (worker.result or {}).get('_record_update') if isinstance(worker.result, dict) else None
            if updated is not None:
                self.current.update(updated)
                self.current.pop('_rebuild_boss_target', None)
                self.replace_page(0, self.overview())
            self._analysis_cache[worker.recipient]=worker.result
            self._analysis_pending.pop(index,None)
            self.analysis_timings.append({'tab':index,'prepare_ms':worker.elapsed_ms})
            try:self._install_analysis_page(index,worker.result)
            except (OSError,ValueError,KeyError,TypeError) as exc:
                self._analysis_cache.pop(worker.recipient,None)
                loading.failed(str(exc))
        finally:
            worker.deleteLater()
            QTimer.singleShot(0,self._pump_analysis)
    def _install_analysis_page(self,index,prepared):
        import time
        started=time.perf_counter()
        page=observation_page(self.current,self.p,TAB_RECIPIENTS[index],prepared=prepared)
        if hasattr(page, 'targetRequested'):
            page.targetRequested.connect(self.change_boss_target)
        selected=self.tabs.currentIndex();blocked=self.tabs.blockSignals(True)
        try:
            self.replace_page(index,page);self.tabs.setCurrentIndex(selected)
            self.loaded_analysis_tabs.add(index)
        finally:self.tabs.blockSignals(blocked)
        self.analysis_timings.append({'tab':index,'gui_build_ms':(time.perf_counter()-started)*1000})
        if selected==index:
            from yylogs.analysis_loading import reveal_page
            reveal_page(page);self._last_analysis_visible=page
    def change_boss_target(self, actor):
        from yylogs.packet_entities import remember_entity
        try:
            remember_entity(self.current, actor)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, '实体选择未保存', str(exc))
            return
        self.current['_rebuild_boss_target'] = True
        self._analysis_cache.clear()
        self.render()
        self.ensure_analysis_tab(self.tabs.currentIndex())
    def render(self):
        # Keep overview-only metrics below the stable shared tab bar.
        self.metric_container.setParent(self.main);self.metric_container.hide()
        self._analysis_generation+=1;self._analysis_pending.clear()
        if self._analysis_worker:self._analysis_worker.requestInterruption()
        if self._analysis_record is not self.current:
            self._analysis_cache.clear();self._analysis_record=self.current
        r=self.current;selected=self.tabs.currentIndex();dt=local_record_datetime(r['timestamp']);encounter_label=r.get('encounter_label') or '副本名称未解析'
        self.record_title.setText((r.get('display_name') if r.get('display_name_is_custom') else None) or encounter_label)
        time_label = "开战时间：" if r.get('record_kind') == 'saved_packet_capture' else ""
        self.caption.setText(f"{time_label}{dt:%Y-%m-%d %H:%M:%S}  ·  已保存战斗记录")
        postcombat=r.get('record_kind')=='saved_postcombat_skill_snapshot'
        if postcombat:self.caption.setText(f"{dt:%Y-%m-%d %H:%M:%S}  ·  战后快照，非全程记录")
        self.history_caption=self.caption.text()
        self.clear_layout(self.metrics);self.metric_cards=[]
        duration_title=r.get('duration_label','战斗时长')
        duration_note=f"结算界面另示 {r['settlement_duration']:.0f} 秒" if postcombat else "使用缓存原始时长"
        duration_text = format_record_duration(record_duration(r), 2)
        for title,value,note in [("队伍总伤害",number(r['team_damage']),"战后截图与技能总量核对" if postcombat else "已与游戏结算核对"),(duration_title,duration_text,duration_note),("详情口径 DPS" if postcombat else "队伍平均 DPS",number(r['team_dps'],1),"总伤害 ÷ 个人详情用时" if postcombat else "总伤害 ÷ 战斗时长"),("队伍成员",str(len(r['members'])),"当前选定账号的副本样本")]:self.metric_cards.append(self.card(title,value,note))
        if r.get('record_kind')=='saved_damage_journal':
            self.caption.setText(f"{dt:%Y年%m月%d日 %H:%M:%S} / 木桩训练 · 双人受限样本 / 已停止采集的原始事件")
            self.history_caption=self.caption.text();self.clear_layout(self.metrics);self.metric_cards=[]
            for title,value,note in [("观测伤害总量",number(r['team_damage'],3),"精确原值见明细与导出"),("伤害记录",str(r['event_count']),f"{r['positive_event_count']}条正伤害 + {r['zero_event_count']}条零伤害"),("战斗时长 / DPS","未验证 / —","不把首末伤害间隔当战斗时长"),("大号界面对照","163,084 / 秒","截图01:00；仅对照，不作为采集计时")]:self.metric_cards.append(self.card(title,value,note))
        if r.get('capture_backend')=='packet':
            self.clear_layout(self.metrics);self.metric_cards=[]
            for title,value,note in [('队伍总伤害',number(r['team_damage']),'服务器累计统计，不叠加命中通知'),
                    (duration_title,duration_text,'同场服务器计时' if r.get('duration_kind')=='server_battle_timer' else '接收观测区间，非精确开战计时'),
                    ('队伍平均 DPS',number(r['team_dps'],1),'总伤害 ÷ 当前计时口径'),
                    ('队伍成员',str(len(r['members'])),'本场服务器队员统计')]:
                self.metric_cards.append(self.card(title,value,note))
        self.arrange_metrics()
        self.tabs.blockSignals(True)
        self.loaded_analysis_tabs=set()
        self.replace_page(0,self.overview())
        for index in TAB_RECIPIENTS:self.replace_page(index,QWidget())
        self.tabs.setCurrentIndex(min(max(selected,0),len(TAB_NAMES)-1));self.tabs.blockSignals(False);self.update_tab_layout()
    def overview(self):
        r=self.current;page,box=self.page();box.addWidget(self.metric_container);self.metric_container.show()
        for card in self.metric_cards:card.show()
        journal=r.get("record_kind")=="saved_damage_journal";row=QHBoxLayout();row.addWidget(label("观测角色" if journal else "队伍表现","heading"));row.addStretch()
        if r.get('capture_backend')!='packet':
            row.addWidget(label("本地事件已校验" if journal else "结算已核对","verified"))
        box.addLayout(row)
        if r.get('record_kind')=='saved_manual_capture':
            settlement_button=QPushButton('结算伤害');settlement_button.setObjectName('openSettlementButton')
            settlement_button.setIcon(icon('swords',self.p['text']));settlement_button.setMinimumHeight(30)
            settlement_button.setToolTip('查看本人结算累计候选；本场未核验，不加入逐次伤害')
            settlement_button.clicked.connect(lambda checked=False,report=r:self.open_member(report['buff_timeline']['own_entity_id'],report,metric='settlement'))
            row.insertWidget(1,settlement_button)
        table=MemberTable(len(r['members']),page.widget());table.setObjectName('membersTable')
        table.setHorizontalHeaderLabels(["角色","总伤害","详情口径 DPS" if r.get("duration_kind")=="personal_detail_cache" else "平均 DPS","RDPS 估算","承伤","治疗","伤害占比","流派"])
        table.align_columns(numbers=range(1,7),centered=(7,));table.setEditTriggers(QAbstractItemView.NoEditTriggers);table.setSelectionBehavior(QAbstractItemView.SelectRows);table.setSelectionMode(QAbstractItemView.SingleSelection);table.setAccessibleName("队伍伤害与承伤统计表")
        for i,m in enumerate(r['members']):
            name_text = m['name']
            if m['level'] is not None:
                name_text += f"  ·  Lv.{m['level']}"
            caption = name_text + ("  ·  当前角色" if m['local'] else "")
            name = QTableWidgetItem(name_text);name.setToolTip(caption);name.setData(Qt.UserRole,m['id'])
            if m['local']:
                name.setText(caption)
                name.setForeground(QColor(self.p['accent_text']))
            table.setItem(i,0,name)
            details=r.get('skill_details',{}).get(m['id'],{}).get('rows',[])
            from yylogs.skill_styles import infer_style, style_tooltip
            style=m.get('style_observation') or infer_style(details)
            style_item=QTableWidgetItem(style['name']);style_item.setData(Qt.UserRole,style['name'])
            style_item.setTextAlignment(Qt.AlignCenter)
            style_item.setToolTip(style_tooltip(style))
            table.setItem(i,1,NumericItem(m['damage'],1));table.setItem(i,2,NumericItem(m['dps'],1))
            rd_item=NumericItem(m.get('rdps_estimate'),1)
            estimate=r.get('rd_estimate') or {}
            from yylogs.rdps_estimate import estimate_tooltip
            rd_item.setToolTip(estimate_tooltip(m, estimate))
            table.setItem(i,3,rd_item);table.setItem(i,7,style_item)
            taken = NumericItem(m['taken'])
            if r.get('capture_backend') == 'packet':
                taken.setToolTip('游戏服务端承伤统计。' if m['taken'] is not None else '本场未保存服务端承伤统计。')
            table.setItem(i,4,taken)
            table.setItem(i,5,NumericItem(m['healing']))


            share=NumericItem(m['damage_share']*100,2);share.setText(f"{m['damage_share']:.2%}")
            share.setToolTip('长度相对于本场最高伤害；百分比为占队伍总伤害的比例。')
            table.setItem(i,6,share)
        table.setSortingEnabled(True);table.sortItems(1,Qt.DescendingOrder)
        table.setCursor(Qt.PointingHandCursor);table.setToolTip('点击角色所在行查看个人技能伤害；也可选中后按 Enter')
        def open_row(row, column, table=table, report=r):
            member_id = table.item(row, 0).data(Qt.UserRole)
            person = next((m for m in report['members'] if m['id'] == member_id), {})
            metric = 'healing' if column == 5 or (not person.get('damage') and person.get('healing')) else 'damage'
            self.open_member(member_id, report, metric=metric)
        table.cellClicked.connect(open_row)
        table.activated.connect(lambda index,open_row=open_row:open_row(index.row(),index.column()))
        if r.get('record_kind')=='saved_manual_capture':
            table.horizontalHeaderItem(5).setText('已采治疗')
            table.horizontalHeaderItem(5).setToolTip('治疗候选合计，非已验证有效治疗；点击查看治疗技能和 HPS。')
        max_share = max((m['damage_share'] * 100 for m in r['members']), default=0)
        table.setItemDelegateForColumn(6, RowDelegate(table, share=True, share_max=max_share or 100))
        if table.rowCount():
            box.addWidget(table)
            table.fit_contents()
        else:
            table.hide()
            box.addWidget(label("本场暂无队伍统计","muted"))

        box.addWidget(section_rule())
        v=box;v.addWidget(label("本场 Buff","heading"));known=[b for b in r['buffs'] if b['name']]
        mechanisms=(r.get('rd_estimate') or {}).get('mechanic_contributions',{})
        if mechanisms:
            effects=DataTable(len(mechanisms),3,page.widget())
            effects.setObjectName('mechanicBuffTable');effects.setAccessibleName('本场机制 Buff 估算贡献')
            effects.setHorizontalHeaderLabels(['机制效果','增益伤害（估算）','每秒贡献（估算）'])
            effects.align_columns(numbers=(1,2))
            effects.verticalHeader().hide();effects.setShowGrid(False)
            effects.setEditTriggers(QAbstractItemView.NoEditTriggers);effects.setSelectionMode(QAbstractItemView.NoSelection)
            effects.horizontalHeader().setSectionResizeMode(0,QHeaderView.Stretch)
            for column in (1,2):effects.horizontalHeader().setSectionResizeMode(column,QHeaderView.ResizeToContents)
            statuses={'unobserved':'未观测','trigger_unconfirmed':'未确认触发','damage_unobserved':'缺少命中数据'}
            for index,entry in enumerate(mechanisms.values()):
                title=QTableWidgetItem(entry['name']);effects.setItem(index,0,title)
                for column,key in ((1,'damage'),(2,'dps')):
                    item=NumericItem(entry.get(key),1)
                    if entry.get('status')!='estimated':item.setText(statuses.get(entry.get('status'),'未观测'))
                    item.setToolTip('机制贡献单独统计，不计入队员提供 RDPS；估算值不改变实际总伤害。')
                    effects.setItem(index,column,item)
            v.addWidget(effects)
            effects.ensurePolished()
            effects.setFixedHeight(effects.horizontalHeader().sizeHint().height()+
                                   effects.verticalHeader().defaultSectionSize()*len(mechanisms)+
                                   2*effects.frameWidth()+2)
        if known:
            b=known[0];h=QHBoxLayout();h.addWidget(label(b['name']));h.addWidget(label(f"ID {b['id']}","pill"));h.addStretch();h.addWidget(label("名称 / 来源已核实","verified"));v.addLayout(h);v.addWidget(label("当前角色 → Boss  ·  "+str(b['count'])+" 次存在观测","muted"));t=label(b['description'],"muted");t.setWordWrap(True);v.addWidget(t);button=QPushButton("查看 Debuff 观测");button.clicked.connect(lambda:self.tabs.setCurrentIndex(2));v.addWidget(button,0,Qt.AlignLeft)
        elif not mechanisms:
            unavailable=label("本场未采集 Boss Buff，不能据此判断没有增伤效果。","muted")
            unavailable.setWordWrap(True);v.addWidget(unavailable)
        box.addStretch();return page
    def debuffs(self):
        scroll=QScrollArea();scroll.setWidgetResizable(True);scroll.setFrameShape(QFrame.NoFrame);page=BuffPage(self.current,self.p);page.setMinimumHeight(610);scroll.setWidget(page);return scroll
    def open_member(self,member_id,report=None,*,metric='damage'):
        report=report or self.current
        if report.get('record_kind')=='saved_packet_capture':
            from yylogs.packet_observations import packet_skill_dialog
            dialog=packet_skill_dialog(report,member_id,metric,self)
        elif report.get("record_kind")=="saved_manual_capture":
            from yylogs.damage_candidate_views import DamageCandidateDialog
            dialog=DamageCandidateDialog(report["capture_folder"],report["buff_timeline"],self.p,self,
                                         initial_summary=report["capture_summary"],member_id=member_id,initial_metric=metric,
                                         settlement_folder=report.get("record_folder",report["capture_folder"]),
                                         record_store=self.repo.battle_store if report.get('record_folder') else None)
            dialog.linked_record.connect(self.settlement_record_added)
        else:
            dialog=(JournalSkillDialog if report.get("record_kind")=="saved_damage_journal" else SkillDialog)(report,member_id,self)
        dialog.setAttribute(Qt.WA_DeleteOnClose);self.skill_dialogs.append(dialog)
        dialog.finished.connect(lambda result,d=dialog:self.skill_dialogs.remove(d) if d in self.skill_dialogs else None)
        dialog.show();return dialog
    def settlement_record_added(self,report):
        from yylogs.data import enrich_report
        report=enrich_report(report,self.repo.workspace)
        self.reports=[r for r in self.reports if r['id']!=report['id']]
        self.reports.insert(0,report)
        self.reload(from_disk=False);self.select(report)
        self.footer.setText('已保存含结算记录；原记录保留，重复快照不累加。')
    def import_damage(self):
        target,_=QFileDialog.getOpenFileName(self,"导入战斗日志包",str(self.repo.workspace or Path.home()),f"{APP_DISPLAY_NAME} 战斗记录 (*.yylogs *.zip *.json);;采集目录 (目录)")
        if not target:return
        try:
            report=import_file(target,self.repo.battle_store);self.reload()
            if self.lazy_records:
                self.reports=[report if row['id']==report['id'] else row for row in self.reports]
                self.reload(from_disk=False);self.select(report)
            else:self.select(next(r for r in self.reports if r['id']==report['id']))
            self.tabs.setCurrentIndex(0);self.navigate('observation');self.footer.setText("战斗记录导入完成。")
        except (OSError,ValueError,KeyError,TypeError) as e:QMessageBox.warning(self,"导入失败",f"请使用 {APP_DISPLAY_NAME} 导出的战斗日志包或战斗日志 JSON；CSV 和诊断压缩包不能导入。\n"+str(e))
    def export(self,kind):
        if self.current and self.current.get("_lazy_record"):
            self.footer.setText("请等待本场战斗记录加载完成后再导出。")
            return
        if kind=="battle":
            folder=(self.current or {}).get('record_folder') or (self.current or {}).get('capture_folder')
            if not folder:
                self.footer.setText("当前记录没有可导出的采集原始包。");return
            filename=battle_export_filename(self.current)
            target,_=QFileDialog.getSaveFileName(self,"导出战斗记录包",str(Path.home()/"Desktop"/filename),f"{APP_DISPLAY_NAME} 战斗记录 (*.yylogs)")
            if target:
                try:export_record(folder,target);self.footer.setText("已导出："+target)
                except (OSError,ValueError,KeyError,TypeError) as e:QMessageBox.warning(self,"导出失败",str(e))
            return
        if self.tabs.currentIndex()==4:
            self.footer.setText("本场采集页不导出历史伤害报告；本场仅有血量采样，详情可展开查看。")
            return
        if not self.current:return
        if kind=="events" and self.current.get("record_kind")!="saved_damage_journal":
            self.footer.setText("此历史快照没有逐事件伤害，不导出虚构事件。");return
        r=self.current;dt=datetime.fromisoformat(r['timestamp']);tag=safe_encounter_filename(r.get('encounter_label') or f"副本SID{r.get('dungeon_sid','unknown')}");name=f"yylogs_{tag}_{dt:%Y%m%d_%H%M%S}."+("csv" if kind=="events" else kind)
        target,_=QFileDialog.getSaveFileName(self,"导出当前报告",str(Path.home()/"Desktop"/name),"JSON (*.json)" if kind=='json' else "CSV (*.csv)")
        if not target:return
        try:
            if r.get('record_kind') in ('saved_manual_capture','saved_packet_capture') and kind=='json':
                export_record(r.get('record_folder') or r['capture_folder'],target)
            elif r.get('record_kind')=='saved_damage_journal' and kind=='json':
                _,raw=load_journal(r['source_path']);save_journal(raw,target,encounter=r.get('encounter'))
            elif kind=='events':write_event_csv(r,target)
            elif kind=='json':Path(target).write_text(json.dumps(r,ensure_ascii=False,indent=2),encoding='utf-8')
            else:
                with Path(target).open('w',encoding='utf-8-sig',newline='') as f:
                    w=csv.writer(f);w.writerow(['副本名称','Boss序号','Boss名称','遭遇标签','副本SID','角色','等级','当前角色','总伤害','平均DPS_报告计时口径','承伤','治疗','伤害占比','报告用时秒','观测HPS','治疗观测用时秒','有效治疗','过量治疗','治疗统计口径'])
                    encounter=r.get('encounter') or {};dungeon_name=encounter.get('dungeon_name') or encounter.get('catalog_name') or '';boss_order=encounter.get('boss_order') or '';boss_name=encounter.get('boss_name') or '';encounter_label=encounter.get('label') or r.get('encounter_label','')
                    for m in r['members']:w.writerow([dungeon_name,boss_order,boss_name,encounter_label,r.get('dungeon_sid',''),m['name'],m['level'],m['local'],m.get('damage_exact',m['damage']),m['dps'],m['taken'],m.get('healing_exact',m['healing']),m['damage_share'],r['duration'],m.get('hps'),r.get('healing_summary',{}).get('duration_seconds'),'','','已采治疗候选；有效/过量未知；覆盖与去重未核验' if r.get('healing_summary') else '历史报告原值'])
            self.footer.setText("已导出："+target)
        except OSError as e:QMessageBox.warning(self,"导出失败",str(e))


def main():
    parser=argparse.ArgumentParser(description='YYLOGS 1.84 离线战斗复盘')
    parser.add_argument('--workspace',type=Path)
    args=parser.parse_args()
    from yylogs.runtime_paths import user_workspace
    workspace=args.workspace.resolve() if args.workspace else user_workspace()
    app=QApplication(sys.argv[:1])
    app.setApplicationName('yylogs')
    app.setApplicationDisplayName(APP_DISPLAY_NAME)
    app.setApplicationVersion(__version__)
    app.setStyle('Fusion')
    apply_readable_default_font(app)
    app.setWindowIcon(app_icon())
    window=Window(workspace,defer_initial_load=True)
    window.show()
    return app.exec()


if __name__=='__main__':
    raise SystemExit(main())
