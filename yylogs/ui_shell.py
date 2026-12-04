# SPDX-License-Identifier: GPL-3.0-or-later
"""Task-based desktop shell. Presentation only; never starts game collection."""
from pathlib import Path
from datetime import datetime
import json
from PySide6.QtCore import Qt,QUrl,QSize,QSignalBlocker
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QWidget,QFrame,QLabel,QPushButton,QVBoxLayout,QHBoxLayout,QGridLayout,QScrollArea,QTableWidgetItem,QHeaderView,QAbstractItemView,QTabBar,QTabWidget,QLineEdit,QMenu,QButtonGroup,QStackedWidget,QSizePolicy,QComboBox)
from yylogs import APP_DISPLAY_NAME, __version__
from yylogs.archive_actions import archive_eligible
from yylogs.icons import AppMark, decorate
from yylogs.ui_theme import DataTable, Surface, section_rule
from yylogs.window_chrome import WindowToolbar, toggle_maximized

SECTIONS={'observation':'观测面板','records':'战斗记录','archive':'采集档案','settings':'设置'}


class FeedbackLabel(QLabel):
    def __init__(self,parent=None):
        super().__init__(parent)
        self.setTextFormat(Qt.PlainText)

    def setText(self,value):
        super().setText(value)
        self.setVisible(bool(value.strip()))


class RecordActionButton(QPushButton):
    """Record commands keep Tab focus without leaving a ring after mouse use."""
    def __init__(self, value):
        super().__init__(value)
        self.setFocusPolicy(Qt.TabFocus)

    def mousePressEvent(self, event):
        focused = self.window().focusWidget()
        if event.button() == Qt.LeftButton and isinstance(focused, RecordActionButton):
            focused.clearFocus()
        super().mousePressEvent(event)


def text(value,kind=None):
    widget=QLabel(value);widget.setTextFormat(Qt.PlainText);widget.setWordWrap(True)
    if kind:widget.setProperty('kind',kind)
    return widget


def button(value,slot,*,button_type=QPushButton):
    item=button_type(value);item.setMinimumHeight(30);item.setCursor(Qt.PointingHandCursor);item.clicked.connect(slot);return item


def scroll_page():
    scroll=QScrollArea();scroll.setWidgetResizable(True);scroll.setFrameShape(QFrame.NoFrame)
    content=QWidget();box=QVBoxLayout(content);box.setContentsMargins(0,0,0,4);box.setSpacing(10);scroll.setWidget(content)
    return scroll,box


def panel(title,description):
    widget=QFrame();box=QVBoxLayout(widget);box.setContentsMargins(16,12,16,12);box.setSpacing(8)
    if title:box.addWidget(text(title,'heading'))
    if description:box.addWidget(text(description,'muted'))
    return widget,box


def build_shell(w):
    central=QWidget();w.setCentralWidget(central);root=QHBoxLayout(central);root.setContentsMargins(0,0,0,0);root.setSpacing(0)
    w.sidebar=QFrame();w.sidebar.setObjectName('sidebar');root.addWidget(w.sidebar)
    side=QVBoxLayout(w.sidebar);side.setContentsMargins(8,12,8,12);side.setSpacing(4)
    brand=QHBoxLayout();brand.setContentsMargins(8,0,0,0);brand.setSpacing(8)
    brand.addWidget(AppMark(26));brand.addWidget(text(APP_DISPLAY_NAME,'brand'),1);side.addLayout(brand)
    side.addSpacing(12)
    w.section_group=QButtonGroup(w);w.section_group.setExclusive(True);w.section_buttons={}
    for key,title,icon_name in [('observation','观测面板','chart-no-axes-combined'),('records','战斗记录','swords'),('archive','采集档案','archive')]:
        item=button(title,lambda checked=False,k=key:w.navigate(k));item.setProperty('sectionNav',True);item.setMinimumHeight(40);item.setCheckable(True);item.setAccessibleName('导航：'+title);w.section_group.addButton(item);w.section_buttons[key]=item;side.addWidget(item);decorate(item,icon_name,label=title)
    side.addStretch();settings=button('设置',lambda:w.navigate('settings'));settings.setProperty('sectionNav',True);settings.setMinimumHeight(40);settings.setCheckable(True);w.section_group.addButton(settings);w.section_buttons['settings']=settings;side.addWidget(settings);decorate(settings,'settings-2',label='设置')
    version=text(__version__,'small')
    version.setContentsMargins(8,4,0,0);side.addWidget(version)
    w.nav=w.section_buttons['observation'];w.self_buff_nav=w.section_buttons['archive']
    body=QWidget();root.addWidget(body,1);layout=QVBoxLayout(body);layout.setContentsMargins(0,0,0,0);layout.setSpacing(0)
    toolbar=WindowToolbar(body);toolbar.setObjectName('workspaceToolbar');layout.addWidget(toolbar)
    top=QHBoxLayout(toolbar);top.setContentsMargins(16,6,10,6);top.setSpacing(8)
    w.section_title=text(SECTIONS['observation'],'title');w.section_title.setAttribute(Qt.WA_TransparentForMouseEvents);top.addWidget(w.section_title,1)
    w.refresh_button=button('刷新',w.refresh_active);w.refresh_button.setToolTip('刷新（Ctrl+R）');decorate(w.refresh_button,'refresh-cw',icon_only=True);w.refresh_button.setProperty('quiet',True);w.refresh_button.setFixedSize(32,32);top.addWidget(w.refresh_button)
    w.export_button=button('导出报告',lambda:None);menu=QMenu(w.export_button);menu.addAction('战斗记录包 · ZIP',lambda:w.export('battle'));menu.addAction('当前报告 · JSON',lambda:w.export('json'));menu.addAction('队伍统计 · CSV',lambda:w.export('csv'));menu.addAction('逐条伤害事件 · CSV',lambda:w.export('events'));w.export_button.setMenu(menu);decorate(w.export_button,'file-output');top.addWidget(w.export_button)
    w.import_button=button('导入日志包',w.import_damage);w.import_button.setObjectName('softPrimary');w.import_button.setToolTip('一键导入已停止采集并生成战斗记录');decorate(w.import_button,'file-input');top.addWidget(w.import_button)
    controls=QHBoxLayout();controls.setSpacing(2)
    for name,title,glyph,action in (
        ('minimize','最小化','minus',w.showMinimized),
        ('maximize','最大化','square',lambda:toggle_maximized(w)),
        ('close','关闭','x',w.close),
    ):
        control=decorate(button(title,action),glyph,icon_only=True)
        control.setObjectName('window'+name.capitalize())
        control.setProperty('windowControl',True)
        control.setProperty('quiet',True)
        control.setFocusPolicy(Qt.TabFocus)
        control.setFixedSize(36,36)
        control.setIconSize(QSize(16,16))
        setattr(w,name+'_button',control)
        controls.addWidget(control)
    top.addSpacing(4)
    top.addLayout(controls)
    workspace=QWidget();layout.addWidget(workspace,1)
    workspace_box=QVBoxLayout(workspace);workspace_box.setContentsMargins(12,12,12,12);workspace_box.setSpacing(8)
    w.sections=QStackedWidget();workspace_box.addWidget(w.sections,1);w.section_indices={}
    # History gets its own page so the observation workspace can use the full width.
    records=QWidget();record_layout=QHBoxLayout(records);record_layout.setContentsMargins(0,0,0,0);record_layout.setSpacing(8)
    w.record_list_panel=QFrame();w.record_list_panel.setObjectName('recordList');left=QVBoxLayout(w.record_list_panel);left.setContentsMargins(0,0,0,0);left.setSpacing(6)
    w.record_view_tabs=QTabBar();w.record_view_tabs.setAccessibleName('战斗记录分类')
    w.record_view_tabs.addTab('战斗记录');w.record_view_tabs.addTab('收藏夹');left.addWidget(w.record_view_tabs)
    w.search=QLineEdit();w.search.setPlaceholderText('搜索副本或记录');w.search.setClearButtonEnabled(True);w.search.setAccessibleName('搜索本地战斗记录');w.search.textChanged.connect(w.filter_reports);left.addWidget(w.search)
    w.record_filter=QComboBox();w.record_filter.setAccessibleName('筛选战斗记录')
    for label, outcome in (('全部记录','all'), ('只看击败 Boss','boss_kill'),
                           ('只看副本重开','instance_reset'), ('只看中途离场','scene_exit')):
        w.record_filter.addItem(label, outcome)
    w.record_filter.currentIndexChanged.connect(lambda *_:w.filter_reports(w.search.text()));left.addWidget(w.record_filter)
    record_actions=QHBoxLayout();record_actions.setContentsMargins(4,0,0,0);record_actions.setSpacing(2)
    w.record_count=text('','small');record_actions.addWidget(w.record_count,1)
    w.record_manage_button=button('多选',lambda:w.set_record_manage_mode(not w.record_manage_mode),button_type=RecordActionButton)
    decorate(w.record_manage_button,'list-checks',icon_only=True,label='多选战斗记录')
    w.record_manage_button.setCheckable(True)
    record_actions.addWidget(w.record_manage_button)
    w.record_favorite_button=button('收藏',w.toggle_record_favorite,button_type=RecordActionButton)
    decorate(w.record_favorite_button,'star',icon_only=True,label='收藏当前记录')
    record_actions.addWidget(w.record_favorite_button)
    w.record_rename_button=button('重命名',w.rename_selected_record,button_type=RecordActionButton)
    decorate(w.record_rename_button,'settings-2',icon_only=True,label='重命名当前记录')
    record_actions.addWidget(w.record_rename_button)
    w.record_delete_button=button('删除',w.delete_selected_records,button_type=RecordActionButton)
    decorate(w.record_delete_button,'trash-2',icon_only=True,label='删除当前记录')
    w.record_delete_button.setProperty('variant','danger')
    record_actions.addWidget(w.record_delete_button)
    for tool in (w.record_manage_button,w.record_favorite_button,w.record_rename_button,w.record_delete_button):
        tool.setFixedSize(30,30);tool.setProperty('quiet',True)
    left.addLayout(record_actions)
    w.record_sort_button=button('按时长排序',w.cycle_record_sort,button_type=RecordActionButton)
    w.record_sort_button.setCheckable(True)
    w.sync_record_sort_button()
    left.addWidget(w.record_sort_button)
    w.record_bulk_host=QWidget();w.record_bulk_actions=QVBoxLayout(w.record_bulk_host);w.record_bulk_actions.setContentsMargins(0,0,0,0);w.record_bulk_actions.setSpacing(6)
    bulk_row=QHBoxLayout()
    w.record_select_all_button=button('全选',w.select_all_records,button_type=RecordActionButton);bulk_row.addWidget(w.record_select_all_button)
    w.record_clear_button=button('清除',lambda:w.select_all_records(True),button_type=RecordActionButton);bulk_row.addWidget(w.record_clear_button)
    w.record_bulk_actions.addLayout(bulk_row)
    bulk_row=QHBoxLayout()
    w.record_selection_count=text('','small');bulk_row.addWidget(w.record_selection_count,1)
    w.record_bulk_delete_button=button('删除选中',w.delete_selected_records,button_type=RecordActionButton);bulk_row.addWidget(w.record_bulk_delete_button)
    w.record_bulk_delete_button.setProperty('variant','danger')
    w.record_bulk_actions.addLayout(bulk_row)
    left.addWidget(w.record_bulk_host)
    history_content=QWidget();w.history=QVBoxLayout(history_content);w.history.setContentsMargins(0,0,0,0);w.history.setSpacing(5);w.history.setAlignment(Qt.AlignTop)
    w.history_scroll=QScrollArea();w.history_scroll.setWidgetResizable(True);w.history_scroll.setFrameShape(QFrame.NoFrame);w.history_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff);w.history_scroll.setWidget(history_content);left.addWidget(w.history_scroll,1);record_layout.addWidget(w.record_list_panel,1)
    w.record_view_tabs.currentChanged.connect(w.switch_record_view)
    w.main=Surface(spacing=10);w.main.setObjectName('recordWorkspace')
    analysis=w.main.box;analysis.setContentsMargins(12,12,12,6)
    record_header=QVBoxLayout();record_header.setSpacing(3)
    w.record_title=text('战斗概览','recordTitle');w.record_title.setSizePolicy(QSizePolicy.Ignored,QSizePolicy.Preferred);record_header.addWidget(w.record_title)
    w.caption=FeedbackLabel();w.caption.setProperty('kind','small');w.caption.setWordWrap(True);record_header.addWidget(w.caption)
    analysis.addLayout(record_header)
    w.metric_container=QFrame(w.main);w.metric_container.setObjectName('metricBand');w.metric_container.hide()
    w.metrics=QGridLayout(w.metric_container);w.metrics.setContentsMargins(16,14,16,14);w.metrics.setHorizontalSpacing(12);w.metrics.setVerticalSpacing(12);w.metric_cards=[]
    w.tabs=QTabWidget();w.tabs.setDocumentMode(True);w.tabs.setIconSize(QSize(18,18));w.tabs.tabBar().setDrawBase(False)
    w.tabs.tabBar().setExpanding(False);w.tabs.tabBar().setUsesScrollButtons(True);w.tabs.setSizePolicy(QSizePolicy.Expanding,QSizePolicy.Expanding)
    from yylogs.observation_views import TAB_NAMES
    for name in TAB_NAMES:w.tabs.addTab(QWidget(),name)
    analysis.addWidget(w.tabs,1)
    w.section_indices['records']=w.sections.addWidget(records)
    observation=QWidget();observation_layout=QVBoxLayout(observation);observation_layout.setContentsMargins(0,0,0,0);observation_layout.addWidget(w.main,1)
    w.section_indices['observation']=w.sections.addWidget(observation)
    # Archive: real session metadata only. No inferred combat duration or fabricated DPS.
    archive,archive_box=panel(None,None);archive.setObjectName('archiveWorkspace');archive_box.setContentsMargins(14,12,14,12)
    actions=QHBoxLayout();w.archive_search=QLineEdit();w.archive_search.setPlaceholderText('搜索采集会话');w.archive_search.setAccessibleName('筛选采集档案');w.archive_search.textChanged.connect(w.filter_archives);actions.addWidget(w.archive_search,1);w.latest_timeline=button('最近时间轴',w.show_self_buff_timeline);decorate(w.latest_timeline,'chart-no-axes-combined');actions.addWidget(w.latest_timeline);archive_box.addLayout(actions)
    w.archive_table=DataTable(0,6);w.archive_table.setAccessibleName('本地采集会话，双击打开时间轴');w.archive_table.setHorizontalHeaderLabels(['选择','采集时间','场景 / 范围','保存状态','时间轴','会话 ID']);w.archive_table.setEditTriggers(QAbstractItemView.NoEditTriggers);w.archive_table.setSelectionBehavior(QAbstractItemView.SelectRows);w.archive_table.setSelectionMode(QAbstractItemView.SingleSelection);w.archive_table.horizontalHeader().setSectionResizeMode(5,QHeaderView.Stretch);w.archive_table.setColumnHidden(0,True);w.archive_table.itemChanged.connect(lambda item:w.archive_item_changed(item));w.archive_table.itemSelectionChanged.connect(w.update_archive_selection);w.archive_table.activated.connect(lambda *_:w.open_selected_archive())
    for c in range(1,5):w.archive_table.horizontalHeader().setSectionResizeMode(c,QHeaderView.ResizeToContents)
    w.archive_results=QStackedWidget()
    w.archive_empty=text('暂无采集档案','muted');w.archive_empty.setAlignment(Qt.AlignCenter)
    w.archive_results.addWidget(w.archive_empty);w.archive_results.addWidget(w.archive_table)
    archive_box.addWidget(w.archive_results,1)
    w.archive_note=text('会话保存时间不是战斗时长。缺少开战 / 结束证据的记录仅供原始诊断，不计算覆盖率或 rDPS。','small');w.archive_note.hide()
    archive_actions=QHBoxLayout()
    w.archive_count=text('','muted');archive_actions.addWidget(w.archive_count,1)
    w.archive_select_mode=decorate(button('多选删除',lambda:w.set_archive_delete_mode(True)),'list-checks')
    archive_actions.addWidget(w.archive_select_mode)
    w.archive_import_button=decorate(button('导入战斗记录',w.import_selected_archive),'file-check-2')
    w.archive_folder_button=decorate(button('打开会话目录',w.open_archive_folder),'folder-open')
    w.archive_open_button=decorate(button('查看时间轴',w.open_selected_archive),'chart-no-axes-combined')
    for action in (w.archive_import_button,w.archive_folder_button,w.archive_open_button):archive_actions.addWidget(action)
    w.archive_delete_button=decorate(button('删除选中',w.delete_selected_archive),'trash-2')
    w.archive_delete_button.setToolTip('仅删除已停止并完成清理的会话；需要再次确认')
    archive_actions.addWidget(w.archive_delete_button);archive_box.addLayout(archive_actions)
    archive_bulk=QHBoxLayout()
    w.archive_selection_count=text('','muted');archive_bulk.addWidget(w.archive_selection_count,1)
    w.archive_select_all=button('全选',lambda:w.select_all_archives());archive_bulk.addWidget(w.archive_select_all)
    w.archive_clear_selection=button('清除选择',lambda:w.select_all_archives(True));archive_bulk.addWidget(w.archive_clear_selection)
    for control in (w.archive_selection_count,w.archive_select_all,w.archive_clear_selection):
        control.hide()
    archive_box.addLayout(archive_bulk);w.section_indices['archive']=w.sections.addWidget(archive)
    w.archive_delete_button.setProperty('variant','danger')
    settings,settings_box=scroll_page()
    settings_sheet=QFrame();settings_sheet.setObjectName('settingsWorkspace');settings_box.addWidget(settings_sheet)
    settings_inner=QVBoxLayout(settings_sheet);settings_inner.setContentsMargins(0,0,0,0);settings_inner.setSpacing(0)
    appearance,appearance_box=panel('外观',None)
    row=QHBoxLayout();row.addWidget(text('界面主题','muted'),1);w.theme=decorate(button('切换深色',w.toggle_theme),'moon');row.addWidget(w.theme);appearance_box.addLayout(row)
    color_row=QHBoxLayout();color_row.addWidget(text('自定义主题颜色','muted'),1)
    w.theme_color_button=button('',w.choose_theme_color);w.theme_color_button.setObjectName('themeColorButton');w.theme_color_button.setAccessibleName('选择自定义主题颜色');color_row.addWidget(w.theme_color_button)
    w.theme_color_reset_button=button('恢复默认',w.reset_theme_color);color_row.addWidget(w.theme_color_reset_button)
    appearance_box.addLayout(color_row);settings_inner.addWidget(appearance)
    storage,storage_box=panel('数据与版本',None);storage_box.addWidget(text(f'{APP_DISPLAY_NAME} {__version__}','muted'));path=str(w.repo.workspace) if w.repo.workspace else '未配置本地数据目录';path_label=text(path,'small');path_label.setTextInteractionFlags(Qt.TextSelectableByMouse);storage_box.addWidget(path_label)
    path_label.setWordWrap(True)
    if w.repo.workspace:storage_box.addWidget(button('打开数据目录',lambda:QDesktopServices.openUrl(QUrl.fromLocalFile(str(Path(w.repo.workspace)/'logs_research')))),0,Qt.AlignLeft)
    storage_actions=QHBoxLayout()
    w.storage_choose_button=button('选择保存文件夹',w.choose_storage_folder);decorate(w.storage_choose_button,'folder-open');storage_actions.addWidget(w.storage_choose_button)
    w.storage_reset_button=button('恢复默认目录',w.reset_storage_folder);storage_actions.addWidget(w.storage_reset_button);storage_actions.addStretch();storage_box.addLayout(storage_actions)
    w.storage_pending_label=text('','small');w.storage_pending_label.setWordWrap(True);w.storage_pending_label.setTextInteractionFlags(Qt.TextSelectableByMouse);w.storage_pending_label.hide();storage_box.addWidget(w.storage_pending_label)
    from yylogs.runtime_paths import configured_workspace
    pending=configured_workspace()
    if pending is not None and (not w.repo.workspace or pending!=Path(w.repo.workspace).resolve()):
        w.storage_pending_label.setText('重启后保存到：'+str(pending));w.storage_pending_label.show()
    settings_inner.addWidget(section_rule());settings_inner.addWidget(storage)
    settings_box.addStretch();w.section_indices['settings']=w.sections.addWidget(settings)
    w.footer=FeedbackLabel();w.footer.setProperty('kind','small');w.footer.setWordWrap(True);workspace_box.addWidget(w.footer);w.footer.hide();w.active_section='observation';w.section_buttons['observation'].setChecked(True)


def navigate(w,key):
    if key not in SECTIONS:raise ValueError('Unknown navigation section')
    w.active_section=key;w.sections.setCurrentIndex(w.section_indices[key]);w.section_buttons[key].setChecked(True)
    w.section_title.setText(SECTIONS[key])
    analysis=key=='observation'
    w.import_button.setVisible(key in ('observation','records'));w.export_button.setVisible(analysis)
    w.refresh_button.setVisible(key!='settings')
    if key=='archive':w.refresh_archives()
    w.update_tab_layout()


def read_object(path):
    if not path.is_file():return {}
    try:
        value=json.loads(path.read_text('utf-8-sig'));return value if isinstance(value,dict) else {}
    except (ValueError,OSError):return {}


def refresh_archives(w):
    table=w.archive_table;selected=w.selected_archive();previous=selected['folder'] if selected else None;rows=[]
    if w.repo.workspace:
        base=Path(w.repo.workspace)/'logs_research/manual_captures'
        if base.is_dir():
            resolved_base=base.resolve()
            for folder in sorted(base.iterdir(),key=lambda p:p.name,reverse=True):
                if not folder.is_dir() or folder.is_symlink() or folder.resolve().parent!=resolved_base:continue
                if not any((folder/name).is_file() for name in ('capture_state.json','controller_status.json','capture_result.json','self_buff_timeline.json')):continue
                status=read_object(folder/'controller_status.json');capture=read_object(folder/'capture_state.json');result=read_object(folder/'capture_result.json')
                state=status.get('state');ready=(folder/'self_buff_timeline.json').is_file();scope=capture.get('scope') or result.get('scope')
                if status.get('backend')=='packet':
                    ready=(folder/'packet_records.json').is_file() and status.get('cleanup_verified') is True
                    scope='副本 PVE'
                elif status.get('joint_manual_capture') or result.get('joint_manual_capture'):scope='副本 · 联合采集'
                else:scope={'self_only':'自身 Buff','pve':'副本 PVE','training':'木桩训练'}.get(scope,'原始采集')
                title={'saved':'已保存','failed':'已中断','recording':'记录中','preparing':'准备中','stopping':'停止中','cleanup_unverified':'清理待核验','worker_lost':'异常待核验'}.get(state,'已结束' if capture.get('active') is False else '状态待核实')
                if status.get('cleanup_verified') is True:title+=' · 已清理'
                try:when=datetime.strptime(folder.name[:15],'%Y%m%d_%H%M%S').strftime('%m-%d  %H:%M:%S')
                except ValueError:when='时间未标记'
                rows.append({'folder':folder,'values':[when,scope,title,'可查看' if ready else '无可用时间轴',folder.name],
                             'ready':ready,'deletable':archive_eligible(w,folder)})
    w.archive_rows=rows
    w.archive_checked.intersection_update(row['folder'] for row in rows if row['deletable'])
    with QSignalBlocker(table):
        table.setRowCount(len(rows));pick=0
        for i,row in enumerate(rows):
            if row['folder']==previous:pick=i
            check=QTableWidgetItem()
            check.setFlags(Qt.ItemIsUserCheckable|Qt.ItemIsEnabled if row['deletable'] else Qt.NoItemFlags)
            check.setCheckState(Qt.Checked if row['folder'] in w.archive_checked else Qt.Unchecked)
            table.setItem(i,0,check)
            for j,value in enumerate(row['values']):
                item=QTableWidgetItem(value);item.setToolTip(str(row['folder']));table.setItem(i,j+1,item)
        w.filter_archives(w.archive_search.text())
        if rows:table.selectRow(pick)
    w.update_archive_selection()
