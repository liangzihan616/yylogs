# SPDX-License-Identifier: GPL-3.0-or-later
"""Record-scoped Buff pages; preserves separate self and Boss evidence channels."""
from pathlib import Path
from PySide6.QtCore import Qt, QSize, QAbstractTableModel, QModelIndex
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QGridLayout, QLabel,
    QLineEdit, QComboBox, QScrollArea, QFrame,
    QHeaderView, QAbstractItemView, QPushButton, QDialog,
    QCheckBox, QDialogButtonBox, QListView, QListWidget, QListWidgetItem, QMessageBox)
from yylogs.icons import icon
from yylogs.self_buff_views import SelfBuffChart, title, source_text, segment_note, MODE
from yylogs.game_names import refresh_timeline, tooltip as name_tooltip
from yylogs.encounter_timeline import slice_encounter
from yylogs.buff_view_filters import combat_acquired_track
from yylogs.boss_debuff_timeline import presence_tracks
from yylogs.boss_status_views import BossStatusPage
from yylogs.actor_names import source_name_map
from yylogs.ui_theme import DataView, section_rule

TAB_NAMES = ("总览", "队员 Buff", "Boss 状态", "队员状态", "玩家动作")
TAB_ICONS = ("swords", "shield-check", "chart-no-axes-combined", "users", "list-checks")
TAB_RECIPIENTS = {1: 'self', 2: 'boss', 3: 'members', 4: 'actions'}


def text(value, kind=None):
    label = QLabel(value)
    label.setTextFormat(Qt.PlainText)
    if kind:
        label.setProperty("kind", kind)
    return label


def empty_page(message, palette, symbol="shield-check"):
    page = QWidget()
    page.p = palette
    layout = QVBoxLayout(page)
    layout.setContentsMargins(0,10,0,12)
    layout.setSpacing(8)
    layout.addStretch()
    image = QLabel()
    image.setPixmap(icon(symbol, palette["accent"], 30, page.devicePixelRatioF()).pixmap(QSize(30, 30)))
    layout.addWidget(image, 0, Qt.AlignHCenter)
    layout.addWidget(text(message, "emptyState"), 0, Qt.AlignHCenter)
    layout.addStretch()
    return page


def legacy_observation_record(record):
    """Adapt the older Boss-only report shape to the new observation shell."""
    timeline = record.get("timeline") or {}
    origin = timeline.get("origin") or record.get("timestamp")
    end = timeline.get("end") or origin
    duration_ms = max(0.0, float(timeline.get("duration") or 0) * 1000)
    tracks = []
    for buff in record.get("buffs", []):
        times = list(buff.get("sample_times") or [])
        if not times:
            times = [
                (float(item["timestamp"] and
                       __import__("datetime").datetime.fromisoformat(item["timestamp"]).timestamp()) -
                 __import__("datetime").datetime.fromisoformat(origin).timestamp()) * 1000
                for item in buff.get("observations", [])
                if item.get("timestamp")
            ]
        segments = []
        for index, value in enumerate(times):
            start_ms = max(0.0, float(value) * 1000 if float(value) < duration_ms / 1000 + 1 else float(value))
            next_value = times[index + 1] if index + 1 < len(times) else times[index]
            end_ms = max(start_ms, float(next_value) * 1000 if float(next_value) < duration_ms / 1000 + 1 else float(next_value))
            segments.append({
                "start_ms": min(start_ms, duration_ms),
                "end_ms": min(end_ms, duration_ms),
                "observed_span_ms": max(0.0, end_ms - start_ms),
                "mode": "sampled_boss_state",
                "channel": "boss_sampled",
                "source_entity_id": buff.get("source"),
                "source_status": "reported",
                "left_censored": index == 0,
                "right_censored": index == len(times) - 1,
                "inherited_at_window_start": False,
                "clipped_at_window_end": False,
                "close_reason": "legacy_sample_boundary",
                "fields": {},
            })
        tracks.append({
            "key": f"legacy:{buff.get('id')}:{buff.get('target')}:{buff.get('source')}",
            "buff_no": buff.get("id"),
            "name": buff.get("name"),
            "name_source": "legacy_report",
            "channel": "boss_sampled",
            "category": "boss_debuff",
            "instance_id": None,
            "segments": segments,
        })
    adapted = dict(record)
    adapted["buff_timeline"] = {
        "schema": "yylogs.self-buff-timeline/1",
        "timeline_kind": "legacy_boss_observation_adapter",
        "origin": origin,
        "end": end,
        "duration_ms": duration_ms,
        "own_entity_id": None,
        "scene": {"scene_id": "legacy", "dungeon_sid": record.get("dungeon_sid"),
                  "pve_verified": True, "training_verified": False},
        "tracks": tracks,
        "encounter_windows": [],
        "boss_debuff": {"available": bool(tracks), "gaps": [], "unobserved_intervals": []},
        "boss_buff_events": {"event_count": 0},
        "warnings": ["旧版 Boss 观测报告已适配到新页签；原始采样边界保留，不推定连续覆盖。"],
        "counts": {"tracks": len(tracks), "segments": sum(len(t["segments"]) for t in tracks),
                   "initial_native_instances": 0},
        "cleanup_verified": True,
        "coverage_calculated": False,
        "rdps_supported": False,
    }
    return adapted


def prepare_self_status(record,cancelled=lambda:False):
    report=refresh_timeline(record["buff_timeline"], metadata_only=True)
    views={None:report}
    for index,window in enumerate(report.get("encounter_windows",[])):
        if cancelled():raise InterruptedError()
        views[index]=slice_encounter(report,window)
    filters={}
    for index,view in views.items():
        for scope in ("combat","named","all"):
            candidates=[]
            for track in view.get("tracks",[]):
                if cancelled():raise InterruptedError()
                if track["channel"] in ("boss_events","boss_sampled","packet_boss"):continue
                if scope=="combat":track=combat_acquired_track(track,report)
                elif scope=="named" and not track.get("name"):continue
                if track is None:continue
                candidates.append((track,(title(track)+" "+" ".join(source_text(seg) for seg in track["segments"])).casefold()))
            for channel in (None,"gui_display_only","replicated","packet_self"):
                filters[(index,channel,scope)]=[(track,terms) for track,terms in candidates
                    if channel is None or track["channel"]==channel]
    return {"report":report,"views":views,"filters":filters,
        "source_names":source_name_map(record["capture_folder"]) if record.get("capture_folder") else report.get('actor_names',{})}


class SegmentTableModel(QAbstractTableModel):
    HEADERS=("效果 / ID","起点 (秒)","终点 (秒)","观测通道","来源")
    def __init__(self,parent=None):
        super().__init__(parent);self.rows=[]
    def set_rows(self,rows):
        self.beginResetModel();self.rows=rows;self.endResetModel()
    def rowCount(self,parent=QModelIndex()):return 0 if parent.isValid() else len(self.rows)
    def columnCount(self,parent=QModelIndex()):return 0 if parent.isValid() else 5
    def headerData(self,section,orientation,role=Qt.DisplayRole):
        if role==Qt.DisplayRole and orientation==Qt.Horizontal:return self.HEADERS[section]
        if role==Qt.TextAlignmentRole and orientation==Qt.Horizontal:
            return Qt.AlignVCenter|(Qt.AlignRight if section in (1,2) else Qt.AlignLeft)
    def data(self,index,role=Qt.DisplayRole):
        if not index.isValid() or not 0<=index.row()<len(self.rows):return None
        track,seg=self.rows[index.row()];column=index.column()
        if role==Qt.TextAlignmentRole and column in (1,2):return Qt.AlignRight|Qt.AlignVCenter
        if role==Qt.ToolTipRole:return name_tooltip(track)+"\n"+segment_note(seg)
        if role!=Qt.DisplayRole:return None
        if column==0:return title(track)
        if column in (1,2):return f"{seg['start_ms' if column==1 else 'end_ms']/1000:.3f}"
        if column==3:return {"replicated":"原生 Buff","gui_display_only":"显示状态",
            "boss_sampled":"状态采样","boss_events":"分发事件"}.get(track["channel"],track["channel"])
        return source_text(seg)


class SegmentTable(DataView):
    def rowCount(self):return self.model().rowCount()


class ObservationPage(QWidget):
    def __init__(self, record, palette, recipient, *, prepared=None, preference_record=None,
                 filters_state=None):
        super().__init__()
        self.record, self.p, self.recipient_kind = record, palette, recipient
        self.preference_record = record if preference_record is None else preference_record
        from yylogs.observation_preferences import preferences
        saved_preferences = preferences(self.preference_record)
        hidden = saved_preferences.get('member_hidden_combat_buff_ids', [])
        self.hidden_buff_ids = {n for n in hidden if type(n) is int and n > 0} if isinstance(hidden, list) else set()
        global_ids = saved_preferences.get('member_global_buff_ids', [])
        self.global_buff_ids = {n for n in global_ids if type(n) is int and n > 0} if isinstance(global_ids, list) else set()
        data=prepared if prepared is not None else prepare_self_status(record)
        self.report=data["report"]
        self.window_views=data["views"]
        self._filter_cache=dict(data.get("filters",{})) if recipient=="self" else {}
        self.visible_tracks = []
        self.setObjectName("selfObservations" if recipient == "self" else "bossObservations")
        box = QVBoxLayout(self)
        top = 0 if recipient == "self" and record.get('capture_backend') == 'packet' else 10
        box.setContentsMargins(0, top, 0, 12)
        box.setSpacing(8)
        if recipient == "boss":
            resources = QHBoxLayout()
            folder = Path(record.get("capture_folder", ""))
            hp = bool(record.get("capture_folder")) and (folder / "samples.jsonl").is_file()
            resources.addWidget(text("血量 · 已保存观测" if hp else "血量 · 暂无观测", "muted"))
            resources.addSpacing(20)
            resources.addWidget(text("真气 · 本场未采集", "muted"))
            resources.addStretch()
            box.addLayout(resources)
        filters = QGridLayout()
        filters.setHorizontalSpacing(8)
        filters.setVerticalSpacing(8)
        self.query = QLineEdit()
        self.query.setPlaceholderText("搜索效果名称、Buff ID 或来源")
        self.query.setAccessibleName("筛选队员 Buff" if recipient == "self" else "筛选 Boss Debuff")
        filters.addWidget(self.query, 0, 0, 1, 2 if recipient == 'self' else 3)
        self.customize_button = QPushButton('自定义展示')
        self.customize_button.setObjectName('memberBuffDisplayButton')
        self.customize_button.setToolTip('从完整 Buff Dump 自选效果，保存后对所有队员和战斗记录生效；进战 Buff 优先显示')
        from yylogs.icons import decorate
        decorate(self.customize_button, 'settings-2')
        self.customize_button.setIcon(icon('settings-2', palette['text'], dpr=self.devicePixelRatioF()))
        self.customize_button.clicked.connect(self.choose_buffs)
        if recipient == 'self':
            filters.addWidget(self.customize_button, 0, 2)
        else:
            self.customize_button.hide()
        self.window = QComboBox()
        self.window.setAccessibleName("观测时间范围")
        for i, window in enumerate(self.report.get("encounter_windows", [])):
            self.window.addItem(("战斗观测" if window.get("end_verified") else "战斗片段")+f" {i+1}", i)
        self.window.addItem("战斗快照" if self.report.get("snapshot_filter_windows") and self.report.get("capture_origin")
                            else "全部采集", None)
        filters.addWidget(self.window, 1, 0)
        self.channel = QComboBox()
        self.channel.setAccessibleName("观测通道")
        if recipient == "self":
            self.channel.addItem("全部 Buff 通道", None)
            self.channel.addItem("显示状态", "gui_display_only")
            self.channel.addItem("原生 Buff", "replicated")
            if record.get('capture_backend')=='packet':
                self.channel.clear();self.channel.addItem('Buff 状态','packet_self')
        else:
            self.channel.addItem("Debuff 状态采样", "boss_sampled")
            self.channel.addItem("Debuff 事件", "boss_events")
            if self.report.get("boss_buff_events", {}).get("event_count", 0):
                self.channel.setCurrentIndex(1)
        filters.addWidget(self.channel, 1, 1)
        self.scope = QComboBox()
        self.scope.setAccessibleName("队员 Buff 显示范围")
        self.scope.addItem("进战 Buff + 全局自选", "combat")
        self.scope.addItem("已命名效果", "named")
        self.scope.addItem("全部效果", "all")
        self.scope.setCurrentIndex(0)
        if recipient == "self":
            filters.addWidget(self.scope, 1, 2)
        else:
            self.scope.hide()
        for control in (self.window, self.channel, self.scope):
            control.setMinimumWidth(0)
            control.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
            control.setMinimumContentsLength(8)
        box.addLayout(filters)
        self.chart = SelfBuffChart(
            self.report, palette, source_names=data["source_names"], base_width=360,
            theme_track_color=recipient == 'self')
        if recipient == 'self':
            self.chart.setAccessibleName('队员 Buff 观测时间轴，悬停可查看效果来源和观测区间')
        self.chart.LEFT = 210
        self.chart_scroll = QScrollArea()
        self.chart_scroll.setFrameShape(QFrame.NoFrame)
        self.chart_scroll.setWidgetResizable(True)
        self.chart_scroll.setWidget(self.chart)
        self.chart_scroll.setMinimumHeight(160)
        box.addWidget(self.chart_scroll, 2)
        self.empty = text("暂无匹配的观测", "muted")
        box.addWidget(self.empty, 0, Qt.AlignHCenter)
        box.addWidget(section_rule())
        summary = QHBoxLayout()
        summary.addWidget(text("效果明细", "heading"), 1)
        self.count = text("", "small")
        summary.addWidget(self.count)
        box.addLayout(summary)
        self.table = SegmentTable()
        self.table_model=SegmentTableModel(self.table);self.table.setModel(self.table_model)
        self.table.setAccessibleName("队员 Buff 观测明细" if recipient == "self" else "Boss Debuff 观测明细")
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setSectionResizeMode(QHeaderView.Fixed)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setShowGrid(False)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(4, QHeaderView.Stretch)
        for col in (1, 2):
            self.table.setColumnWidth(col, 85)
        self.table.setColumnWidth(3, 110)
        box.addWidget(self.table, 2)
        self.status = text("", "small")
        self.status.setWordWrap(True)
        box.addWidget(self.status)
        if filters_state is not None:
            self.query.setText(filters_state['query'])
            for key in ('window', 'channel', 'scope'):
                control = getattr(self, key)
                index = control.findData(filters_state[key])
                if index >= 0:
                    control.setCurrentIndex(index)
        self.query.textChanged.connect(self.refresh)
        for control in (self.window, self.channel, self.scope):
            control.currentIndexChanged.connect(self.refresh)
        self.refresh()

    def filters_state(self):
        return {
            'query': self.query.text(),
            **{key: getattr(self, key).currentData() for key in ('window', 'channel', 'scope')},
        }

    def track_options(self, scope):
        index, channel = self.window.currentData(), self.channel.currentData()
        key = (index, channel, scope)
        if key not in self._filter_cache:
            cached = []
            for track in self.view_report.get('tracks', []):
                boss = track['channel'] in ('boss_events', 'boss_sampled', 'packet_boss')
                if boss != (self.recipient_kind == 'boss') or (channel and track['channel'] != channel):
                    continue
                if not boss and scope == 'combat':
                    track = combat_acquired_track(track, self.report)
                elif not boss and scope == 'named' and not track.get('name'):
                    continue
                if track is not None:
                    terms = (title(track) + ' ' + ' '.join(
                        source_text(seg) for seg in track['segments'])).casefold()
                    cached.append((track, terms))
            self._filter_cache[key] = cached
        return self._filter_cache[key]

    def choose_buffs(self):
        if self.recipient_kind != 'self':
            return
        from yylogs.member_buff_catalog import GlobalBuffChoices, catalog_choices, make_choice

        combat_tracks = {}
        for track, _ in self.track_options('combat'):
            number = track.get('buff_no')
            if type(number) is int and number > 0:
                combat_tracks.setdefault(number, track)
        try:
            dump_choices = catalog_choices()
        except (OSError, ValueError, TypeError, KeyError):
            dump_choices = {}
        # Keep old choices manageable even if their IDs are absent from this dump.
        extra = {}
        for track, _ in self.track_options('all'):
            buff_id = track.get('buff_no')
            if type(buff_id) is int and buff_id > 0 and buff_id not in dump_choices and buff_id not in extra:
                extra[buff_id] = make_choice(buff_id, track.get('name') or '', '', from_dump=False)
        for buff_id in self.global_buff_ids - dump_choices.keys() - extra.keys():
            extra[buff_id] = make_choice(buff_id, '', '', from_dump=False)

        dialog = QDialog(self)
        dialog.setWindowTitle('队员 Buff 自定义展示')
        dialog.resize(560, 620)
        layout = QVBoxLayout(dialog)
        search = QLineEdit()
        search.setPlaceholderText('搜索 Buff 名称或 ID')
        search.setAccessibleName('搜索队员 Buff')
        search.setClearButtonEnabled(True)
        layout.addWidget(search)
        layout.addWidget(text('进战后获得 / 刷新', 'heading'))
        combat_choices = QListWidget()
        combat_choices.setObjectName('combatBuffChoices')
        combat_choices.setAccessibleName('勾选进战后获得或刷新的队员 Buff')
        layout.addWidget(combat_choices, 1)
        for number, track in sorted(combat_tracks.items(), key=lambda row: (title(row[1]).casefold(), row[0])):
            item = QListWidgetItem(title(track), combat_choices)
            item.setData(Qt.UserRole, number)
            item.setToolTip(name_tooltip(track))
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            item.setCheckState(Qt.Unchecked if number in self.hidden_buff_ids else Qt.Checked)
        global_header = QHBoxLayout()
        global_header.addWidget(text('全局自选 Buff', 'heading'), 1)
        only_selected = QCheckBox('仅看已选')
        only_selected.setObjectName('globalBuffOnlySelected')
        global_header.addWidget(only_selected)
        layout.addLayout(global_header)
        help_text = text(
            f'Buff Dump 共 {len(dump_choices):,} 条。设置保存后适用于所有队员和战斗记录。'
            if dump_choices else '无法读取完整 Buff Dump，仅显示已保存和本场观测到的选项。', 'muted')
        help_text.setWordWrap(True)
        layout.addWidget(help_text)
        global_choices = QListView()
        global_choices.setObjectName('globalBuffChoices')
        global_choices.setAccessibleName('从完整 Buff Dump 勾选对所有队员生效的 Buff')
        global_choices.setUniformItemSizes(True)
        global_choices.setLayoutMode(QListView.Batched)
        model = GlobalBuffChoices((*dump_choices.values(), *extra.values()), self.global_buff_ids, global_choices)
        global_choices.setModel(model)
        layout.addWidget(global_choices, 3)
        global_count = text('', 'muted')
        global_count.setObjectName('globalBuffCount')
        layout.addWidget(global_count)

        def update_global_count():
            match = f'当前显示 {model.rowCount():,} 条' if model.rowCount() else '没有匹配的 Buff'
            global_count.setText(f'已选 {len(model.selected):,} 条 · {match}')
            clear_global.setEnabled(bool(model.selected))

        def filter_items(value):
            query = value.strip().casefold()
            for i in range(combat_choices.count()):
                item = combat_choices.item(i)
                item.setHidden(query not in item.text().casefold())
            model.set_filter(value, only_selected.isChecked())
            update_global_count()

        search.textChanged.connect(filter_items)
        only_selected.toggled.connect(lambda _: filter_items(search.text()))
        actions = QHBoxLayout()
        reset_requested = False

        def select_combat(checked):
            for i in range(combat_choices.count()):
                combat_choices.item(i).setCheckState(Qt.Checked if checked else Qt.Unchecked)

        for label, checked in (('进战全选', True), ('进战全不选', False)):
            button = QPushButton(label)
            button.clicked.connect(lambda _, checked=checked: select_combat(checked))
            actions.addWidget(button)
        clear_global = QPushButton('清空全局已选')
        clear_global.setToolTip('清除所有全局勾选，包括筛选后未显示的项；保存后生效')
        clear_global.clicked.connect(model.clear_selection)
        actions.addWidget(clear_global)
        model.selection_changed.connect(update_global_count)
        update_global_count()

        def reset():
            nonlocal reset_requested
            reset_requested = True
            select_combat(True)
            model.clear_selection()

        reset_button = QPushButton('恢复默认')
        reset_button.clicked.connect(reset)
        actions.addWidget(reset_button)
        layout.addLayout(actions)
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Save).setText('保存')
        buttons.button(QDialogButtonBox.Cancel).setText('取消')
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        search.setFocus()
        accepted = dialog.exec() == QDialog.Accepted
        dialog.deleteLater()
        if not accepted:
            return
        hidden = set() if reset_requested else self.hidden_buff_ids - combat_tracks.keys()
        hidden.update(combat_choices.item(i).data(Qt.UserRole) for i in range(combat_choices.count())
                      if combat_choices.item(i).checkState() != Qt.Checked)
        selected_global = set(model.selected)
        from yylogs.observation_preferences import save_preferences
        try:
            save_preferences(self.preference_record, {
                'member_hidden_combat_buff_ids': sorted(hidden),
                'member_global_buff_ids': sorted(selected_global),
            })
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, '展示设置未保存', str(exc))
            return
        self.hidden_buff_ids = hidden
        self.global_buff_ids = selected_global
        self.refresh()

    def refresh(self):
        index = self.window.currentData()
        if index not in self.window_views:
            self.window_views[index] = (
                slice_encounter(self.report, self.report["encounter_windows"][index])
                if index is not None else self.report)
        self.view_report = self.window_views[index]
        query, scope = self.query.text().strip().casefold(), self.scope.currentData()
        cached = self.track_options(scope)
        if self.recipient_kind == 'self' and scope == 'combat':
            global_options = {
                track['key']: (track, terms) for track, terms in self.track_options('all')
                if track.get('buff_no') in self.global_buff_ids
            } if self.global_buff_ids else {}
            pinned = []
            for track, terms in cached:
                if track.get('buff_no') not in self.hidden_buff_ids or track['key'] in global_options:
                    pinned.append(global_options.pop(track['key'], (track, terms)))
            cached = pinned + list(global_options.values())
        elif self.recipient_kind == 'self':
            combat_keys = {track['key'] for track, _ in self.track_options('combat')}
            cached = sorted(cached, key=lambda pair: pair[0]['key'] not in combat_keys)
        tracks = [track for track, terms in cached if not query or query in terms]
        self.visible_tracks = tracks
        chart_tracks = presence_tracks(tracks) if self.recipient_kind == "boss" else tracks
        self.chart.report = self.view_report
        self.chart.set_tracks(chart_tracks)
        self.empty.setVisible(not tracks)
        self.chart_scroll.setVisible(bool(tracks))
        rows = [(track, seg) for track in tracks for seg in track["segments"]]
        self.table_model.set_rows(rows)
        self.count.setText(f"{len(chart_tracks)} 种效果 · {len(rows)} 个区间")
        info = self.view_report.get("boss_buff_events" if self.channel.currentData() == "boss_events" else "boss_debuff", {})
        gaps = len(info.get("gaps", [])) if self.recipient_kind == "boss" else 0
        warning=f'{gaps} 处数据缺口' if gaps else ''
        if (self.recipient_kind == 'self' and scope == 'combat'
                and not (self.report.get('encounter_windows') or self.report.get('snapshot_filter_windows'))):
            warning = '缺少战斗边界，仅可筛选全局自选 Buff'
        self.status.setText(warning.lstrip('；'))
        self.status.setVisible(bool(warning))
        self.status.setToolTip("\n".join(self.report.get("warnings", [])))
        self.scope.setToolTip('进战 Buff 始终排在普通 Buff 前。默认范围只显示已选的进战 Buff 和全局自选 Buff。')


def observation_page(record, palette, recipient, *, prepared=None):
    if recipient == 'actions':
        from yylogs.player_action_views import PlayerActionPage
        return PlayerActionPage(record, palette, prepared=prepared)
    if recipient=='self' and record.get('capture_backend')=='packet':
        from yylogs.packet_observations import packet_self_page
        return packet_self_page(record,palette,prepared=prepared)
    if recipient == "members":
        from yylogs.member_status_views import MemberStatusPage
        return MemberStatusPage(record,palette,prepared=prepared)
    if recipient == "boss":
        if record.get("buff_timeline"):
            return BossStatusPage(record, palette,prepared=prepared)
        if record.get("timeline") or record.get("buffs"):
            return BossStatusPage(legacy_observation_record(record), palette,prepared=prepared)
        return empty_page("本场没有 Boss 状态观测", palette, "chart-no-axes-combined")
    if record.get("buff_timeline"):
        return ObservationPage(record, palette, recipient,prepared=prepared)
    if record.get("timeline") or record.get("buffs"):
        return ObservationPage(legacy_observation_record(record), palette, recipient,prepared=prepared)
    return empty_page("本场没有队员 Buff 观测" if recipient == "self" else "本场没有 Boss 状态观测",
                      palette, "shield-check" if recipient == "self" else "chart-no-axes-combined")
