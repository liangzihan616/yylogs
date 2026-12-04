# SPDX-License-Identifier: GPL-3.0-or-later
"""Offline journal drill-down; shares the existing yylogs Qt theme."""
from pathlib import Path
from decimal import Decimal
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QDialog,QVBoxLayout,QHBoxLayout,QLabel,QPushButton,
    QTableWidgetItem,QHeaderView,QAbstractItemView,QTabWidget,QWidget,QLineEdit,QFileDialog,QMessageBox)
from yylogs import APP_DISPLAY_NAME
from yylogs.damage_journal import EVENT_KEYS, write_event_csv, write_skill_csv
from yylogs.ui_theme import DataTable


def label(value):
    widget=QLabel(str(value));widget.setTextFormat(Qt.PlainText);widget.setWordWrap(True)
    widget.setTextInteractionFlags(Qt.TextSelectableByMouse)
    return widget


class ExactItem(QTableWidgetItem):
    def __init__(self,value,numeric=False):
        super().__init__("—" if value is None else str(value))
        self.raw=value;self.numeric=numeric
        self.setToolTip("未取整原值："+str(value) if value is not None else "未采集 / 未验证，不是0")
        if numeric:self.setTextAlignment(Qt.AlignRight|Qt.AlignVCenter)
    def __lt__(self,other):
        if self.numeric and getattr(other,"numeric",False):
            return Decimal(str(self.raw).replace(",",""))<Decimal(str(other.raw).replace(",",""))
        return super().__lt__(other)


def table(headers,name):
    t=DataTable(0,len(headers));t.setObjectName(name);t.setHorizontalHeaderLabels(headers)
    t.verticalHeader().hide();t.setEditTriggers(QAbstractItemView.NoEditTriggers)
    t.setShowGrid(False);t.setSelectionBehavior(QAbstractItemView.SelectRows)
    t.setSelectionMode(QAbstractItemView.SingleSelection);t.setAlternatingRowColors(False)
    t.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
    t.horizontalHeader().setStretchLastSection(True)
    return t


class JournalSkillDialog(QDialog):
    def __init__(self,report,member_id,parent=None):
        super().__init__(parent);self.report=report;self.member_id=member_id
        self.member=next(x for x in report['members'] if x['id']==member_id)
        self.events=[e for e in report['damage_events'] if e['source_entity_id']==member_id]
        self.rows=report['skill_details'][member_id]['rows']
        self.setWindowTitle(f"{self.member['name']} · 伤害记录 — {APP_DISPLAY_NAME}");self.resize(1200,720);self.setMinimumSize(850,520)
        box=QVBoxLayout(self);box.setContentsMargins(24,22,24,22);box.setSpacing(14)
        box.addWidget(label(self.member['name']+' · 逐技能 / 逐事件记录'))
        self.summary=label('原始总伤害 '+self.member['damage_exact']+'  ·  '+str(len(self.events))+'条记录；次数为观测事件数，不是施放次数。')
        box.addWidget(self.summary)
        box.addWidget(label('战斗时长尚未验证，DPS暂不推算。按Skill ID＋Calcpoint ID分组，-1与0原样保留；不会合并未验证的技能。'))
        self.tabs=QTabWidget();box.addWidget(self.tabs,1)
        skill_page=QWidget();skill_box=QVBoxLayout(skill_page)
        self.table=table(['技能 / Skill ID','Calcpoint ID','总伤害（精确）','记录数','正伤害数','零伤害数','平均 / 记录','最高'],'journalSkillsTable')
        self.table.align_columns(numbers=range(1,8))
        self.table.setRowCount(len(self.rows))
        for i,row in enumerate(self.rows):
            values=[((row['name']+' · '+str(row['skill_id'])) if row.get('name') else row['skill_id']),row['calcpoint_id'],row['damage_exact'],row['records'],row['positive_records'],row['zero_records'],f"{row['average']:,.3f}",row['maximum_exact']]
            for col,value in enumerate(values):
                item=ExactItem(value,True)
                if col==0:
                    item.raw=row['skill_id'];item.setData(Qt.UserRole,(row['skill_id'],row['calcpoint_id']))
                    item.setTextAlignment(Qt.AlignLeft|Qt.AlignVCenter)
                    from yylogs.game_names import tooltip
                    item.setToolTip('Skill ID '+str(row['skill_id'])+'\n'+tooltip(row))
                self.table.setItem(i,col,item)
        self.table.setSortingEnabled(True);self.table.sortItems(2,Qt.DescendingOrder)
        skill_box.addWidget(label('双击技能行，查看该Skill ID＋Calcpoint ID对应的原始事件。'))
        skill_box.addWidget(self.table);self.tabs.addTab(skill_page,'技能分组 ('+str(len(self.rows))+')')
        event_page=QWidget();event_box=QVBoxLayout(event_page);controls=QHBoxLayout()
        self.search=QLineEdit();self.search.setPlaceholderText('筛选序号、技能ID、计算点ID、目标或伤害…');self.search.setAccessibleName('筛选个人原始伤害事件')
        controls.addWidget(self.search);reset=QPushButton('显示全部');reset.clicked.connect(self.reset_filter);controls.addWidget(reset);event_box.addLayout(controls)
        self.active_pair=None;self.event_count=label('');event_box.addWidget(self.event_count)
        self.event_table=table(['序号','观测时间','距首条观测(s)','来源实体','接收实体 / 目标候选','Skill ID','Calcpoint ID','damage精确','hurt原值','flag原值'],'journalEventsTable')
        self.event_table.align_columns(numbers=(0,2,5,6,7,8,9))
        event_box.addWidget(self.event_table);self.tabs.addTab(event_page,'逐条事件 ('+str(len(self.events))+')')
        self.table.cellDoubleClicked.connect(self.select_skill);self.table.activated.connect(lambda index:self.select_skill(index.row(),0))
        self.search.textChanged.connect(self.populate_events);self.populate_events()
        footer=QHBoxLayout();self.empty=label('本角色未观测到伤害事件。' if not self.events else '来源与接收实体逐条保留；不代表全队覆盖已验证，rDPS尚未支持。');footer.addWidget(self.empty,1)
        self.export_button=QPushButton('导出技能CSV');self.export_button.setEnabled(bool(self.rows));self.export_button.clicked.connect(self.export_skills);footer.addWidget(self.export_button)
        export=QPushButton('导出全部个人事件');export.clicked.connect(self.export_events);footer.addWidget(export)
        close=QPushButton('返回总览');close.clicked.connect(self.accept);footer.addWidget(close);box.addLayout(footer)
    def reset_filter(self):
        self.active_pair=None;self.search.clear();self.populate_events()
    def select_skill(self,row,col=0):
        self.active_pair=tuple(self.table.item(row,0).data(Qt.UserRole))
        self.search.clear();self.populate_events();self.tabs.setCurrentIndex(1)
    def populate_events(self,*args):
        query=self.search.text().strip().casefold();selected=[]
        for event in self.events:
            if self.active_pair is not None and (event['skill_id'],event['calcpoint_id'])!=self.active_pair:continue
            if query and query not in ' '.join(str(x) for x in event.values()).casefold():continue
            selected.append(event)
        self.event_table.setSortingEnabled(False);self.event_table.setRowCount(len(selected))
        keys=['sequence','observed_at','observed_offset_seconds_exact','source_entity_id','receiver_entity_id','skill_id','calcpoint_id','damage_exact','hurt_exact','flag']
        for i,event in enumerate(selected):
            for col,key in enumerate(keys):self.event_table.setItem(i,col,ExactItem(event.get(key),col not in (1,3,4) and event.get(key) is not None))
        self.event_table.setSortingEnabled(True);self.event_table.sortItems(0,Qt.AscendingOrder)
        self.event_count.setText(f"显示 {len(selected)} / {len(self.events)} 条；相对时间仅为观测时间，不是服务器命中时间。"+(' 当前技能 '+str(self.active_pair) if self.active_pair else ''))
    def export_skills(self):
        target,_=QFileDialog.getSaveFileName(self,'导出精确技能分组','yylogs_skills.csv','CSV (*.csv)')
        if not target:return
        try:write_skill_csv(self.report,self.member_id,target)
        except (OSError,ValueError) as e:QMessageBox.warning(self,'导出失败',str(e))
    def export_events(self):
        target,_=QFileDialog.getSaveFileName(self,'导出全部个人事件（不受筛选影响）','yylogs_personal_events.csv','CSV (*.csv)')
        if not target:return
        try:write_event_csv(self.report,target,self.member_id)
        except (OSError,ValueError) as e:QMessageBox.warning(self,'导出失败',str(e))
