# SPDX-License-Identifier: GPL-3.0-or-later
"""Selection and confirmed batch deletion for the local capture archive."""
from PySide6.QtCore import QSignalBlocker, QThread, Qt, Signal
from PySide6.QtWidgets import QAbstractItemView, QDialog, QMessageBox
from yylogs.capture_delete import validate_deletion


class ArchiveDeleteWorker(QThread):
    progress = Signal(str)

    def __init__(self, workspace, folders, parent):
        super().__init__(parent)
        self.workspace = workspace
        self.folders = tuple(folders)
        self.deleted = []
        self.error = None

    def run(self):
        from yylogs.capture_delete import _delete_validated_capture
        from yylogs.packet_action_archive import retain_actions_before_batch_delete
        total = len(self.folders)
        try:
            # Reject unsafe batches before mutating any of the selected folders.
            for index, folder in enumerate(self.folders, 1):
                self.progress.emit(f"正在核验采集档案（{index}/{total}）…")
                validate_deletion(self.workspace, folder)
            retain_actions_before_batch_delete(self.workspace, self.folders)
            for index, folder in enumerate(self.folders, 1):
                self.progress.emit(f"正在删除采集档案（{index}/{total}）…")
                # Recheck current state and locks before each deletion.
                validate_deletion(self.workspace, folder, verify_tree=False)
                _delete_validated_capture(self.workspace, folder)
                self.deleted.append(folder)
        except Exception as exc:
            # A worker exception must unlock the UI and report a partial batch.
            self.error = str(exc) or type(exc).__name__


def selected_rows(w):
    if not getattr(w, "archive_delete_mode_enabled", False):
        row = w.selected_archive()
        return [row] if row else []
    return [row for i, row in enumerate(w.archive_rows)
            if row["folder"] in w.archive_checked and not w.archive_table.isRowHidden(i)]


def archive_eligible(w, folder):
    """Read filesystem eligibility once per archive refresh, for UI use only."""
    try:
        validate_deletion(w.repo.workspace, folder, verify_tree=False)
        return True
    except (OSError, ValueError, KeyError, TypeError):
        return False


def set_mode(w, enabled):
    if w.archive_delete_worker is not None:
        return
    w.archive_delete_mode_enabled = enabled
    w.archive_checked.clear()
    table = w.archive_table
    table.setColumnHidden(0, not enabled)
    table.setSelectionMode(QAbstractItemView.ExtendedSelection if enabled else QAbstractItemView.SingleSelection)
    for control in (w.archive_select_all, w.archive_clear_selection, w.archive_selection_count):
        control.setVisible(enabled)
    with QSignalBlocker(table):
        for i in range(table.rowCount()):
            table.item(i, 0).setCheckState(Qt.Unchecked)
    w.update_archive_selection()


def check_changed(w, item):
    if (item.column() != 0 or not w.archive_delete_mode_enabled
            or w.archive_delete_worker is not None):
        return
    row = w.archive_rows[item.row()]
    if item.checkState() == Qt.Checked and row["deletable"]:
        w.archive_checked.add(row["folder"])
    else:
        w.archive_checked.discard(row["folder"])
    w.update_archive_selection()


def select_all(w, clear=False):
    if w.archive_delete_worker is not None:
        return
    table = w.archive_table
    with QSignalBlocker(table):
        for i, row in enumerate(w.archive_rows):
            if clear or not table.isRowHidden(i):
                checked = not clear and row["deletable"]
                table.item(i, 0).setCheckState(Qt.Checked if checked else Qt.Unchecked)
                if checked:
                    w.archive_checked.add(row["folder"])
                else:
                    w.archive_checked.discard(row["folder"])
    w.update_archive_selection()


def delete_selected(w):
    if w.archive_delete_worker is not None:
        return
    rows = selected_rows(w)
    if not rows:
        return
    folders = {row["folder"] for row in rows}
    for dialog in w.findChildren(QDialog):
        if getattr(dialog, "capture_folder", None) in folders or getattr(dialog, "folder", None) in folders:
            QMessageBox.warning(w, "不能删除", "请先关闭所选采集的时间轴和伤害统计窗口。")
            return
    if not all(row["deletable"] for row in rows):
        return
    names = "\n".join(row["folder"].name for row in rows[:10])
    if len(rows) > 10:
        names += f"\n另 {len(rows)-10} 次采集"
    answer = QMessageBox.question(
        w, f"删除选中的 {len(rows)} 次采集？",
        "将永久删除这些采集的原始日志和导出文件，无法撤销。已导入战斗记录的独立副本会保留。\n\n"+names,
        QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
    if answer != QMessageBox.Yes:
        return
    # The confirmation dialog spins its own event loop. Check again before starting.
    if w.archive_delete_worker is not None:
        return
    w.start_archive_delete(ArchiveDeleteWorker(w.repo.workspace, (row["folder"] for row in rows), w))
