# SPDX-License-Identifier: GPL-3.0-or-later
"""Member DPS/HP observation on synchronized, selectable battle timelines."""
from bisect import bisect_right
from decimal import Decimal
from operator import itemgetter

from PySide6.QtCore import Qt, QPointF, QRect, QRectF, Signal, QThread, QTimer
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import (QApplication, QWidget, QVBoxLayout, QHBoxLayout, QLabel, QComboBox,
    QDialog, QMessageBox, QPushButton, QScrollArea, QFrame, QLayout, QToolButton, QToolTip)

from yylogs.member_status import (damage_curve, team_damage_curves, healing_curve, health_curve, interval_stats,
    load_member_health, prepare_member_buff_status, boss_sample_at, health_observation_summary, blood_sacrifice_segments,
    amount_in_segments, health_level_key, MEMBER_BUFF_EFFECTS)
from yylogs.chart_paint import (SeriesPath, curve_pen, grid_pen, joined_interval_outline, mix,
    paint_series, tick_text, ticks)
from yylogs.chart_tooltip import chart_tooltip_html
from yylogs.game_names import display_name
from yylogs.icons import decorate, icon
from yylogs.member_buff_track_picker import MemberBuffTrackDialog, TRACK_PREFERENCE, track_preferences
from yylogs.observation_preferences import save_preference
from yylogs.ui_theme import section_rule
from yylogs.self_buff_views import SelfBuffChart, seconds

_BAND_START = itemgetter('start_ms')
TEAM_BLOOD = ('team_blood_sacrifice',)


def interval_skill_summary(rows,start,end):
    totals={}
    details_saved=False
    hits_known=True
    timeline_end=max((row.get("end_ms",0) for row in rows),default=0)
    for row in rows:
        low,high=max(start,row.get("start_ms",0)),min(end,row.get("end_ms",0))
        overlap=high-low
        width=row.get("end_ms",0)-row.get("start_ms",0)
        if overlap<=0 or width<=0:
            continue
        details_saved=details_saved or isinstance(row.get("skills"),list)
        portion=Decimal(str(overlap))/Decimal(str(width))
        for skill in row.get("skills") or []:
            name=skill.get("name") or "未命名技能"
            item=totals.setdefault(name,{"damage":Decimal(0),"hits":0})
            item["damage"]+=Decimal(str(skill.get("damage",0)))*portion
            hit_times=skill.get("hit_times_ms")
            if isinstance(hit_times,list):
                item["hits"]+=sum(start<=when<end or
                                  (when==end==timeline_end and end>start)
                                  for when in hit_times
                                  if type(when) in (int,float))
            elif type(skill.get("hits")) is int and low==row.get("start_ms") and high==row.get("end_ms"):
                item["hits"]+=skill["hits"]
            else:
                hits_known=False
    skills=sorted(({"name":name,"damage":item["damage"],
                    "hits":item["hits"] if hits_known else None}
                   for name,item in totals.items() if item["damage"]>0),
                  key=lambda row:row["damage"],reverse=True)
    return {"available":details_saved,"skills":skills,
            "damage":sum((skill["damage"] for skill in skills),Decimal(0)),
            "hits_available":bool(skills) and hits_known}


def _limited_tangent(left,right):
    if left is None:return right
    if right is None:return left
    if left*right<=0:return 0
    return 2*left*right/(left+right)


def _member_dps_paths(rows,x,top,bottom,high):
    observed=QPainterPath()
    estimated=QPainterPath()
    run=[]

    def flush():
        if len(run)<2:
            run.clear()
            return
        points=[QPointF(x(row["elapsed_ms"]),
                        bottom-row["dps"]/high*(bottom-top)) for row in run]
        slopes=[(b.y()-a.y())/(b.x()-a.x()) if b.x()>a.x() else 0
                for a,b in zip(points,points[1:])]
        for index,(start,end) in enumerate(zip(points,points[1:])):
            path=QPainterPath(start)
            if len(points)>=3:
                dx=end.x()-start.x()
                left=_limited_tangent(slopes[index-1] if index else None,slopes[index])
                right=_limited_tangent(slopes[index],
                                       slopes[index+1] if index+1<len(slopes) else None)
                third=dx/3
                path.cubicTo(QPointF(start.x()+third,start.y()+third*left),
                             QPointF(end.x()-third,end.y()-third*right),end)
            else:
                path.lineTo(end)
            target=estimated if (run[index].get("estimated_settlement_damage",0)>0
                                 or run[index+1].get("estimated_settlement_damage",0)>0) else observed
            target.addPath(path)
        run.clear()

    previous=None
    for row in rows:
        if row.get("gap"):
            flush()
            previous=None
            continue
        if previous is not None and previous.get("end_ms")!=row.get("start_ms"):
            flush()
        run.append(row)
        previous=row
    flush()
    return observed,estimated


MEMBER_BUFF_BLOOD_QUALIFIED_COLOR = "#218267"
MEMBER_BUFF_COLLAPSE_COOLDOWN_COLOR = "#b07918"
MEMBER_BUFF_COLLAPSE_COLORS = {
    10245332: "#7952a2",
    10245333: MEMBER_BUFF_COLLAPSE_COOLDOWN_COLOR,
}
MEMBER_BUFF_COLORS = {
    "lin": "#218267",
    "drum": "#8a5418",
    "yinyang": "#4f6682",
    "blood": "#c65370",
    "collapse": MEMBER_BUFF_COLLAPSE_COLORS[10245332],
    "pohe": "#2864a8",
}


class MemberBuffTimeline(SelfBuffChart):
    """Buff lanes for the selected member on the shared battle clock."""

    LEFT = 98
    TOP = 54
    ROW = 38
    RIGHT = 52
    HEADING = "Buff"
    FOOTER = "空白为未观测，不代表 Buff 未生效"

    def __init__(self, duration, palette, parent=None):
        report = {"duration_ms": duration, "actor_names": {}, "own_entity_id": None}
        super().__init__(report, palette, source_names={}, base_width=360)
        self.setAccessibleName("队员自身 Buff 时间轴")

    def set_member_status(self, status, members, own, selected_entity, *, options=None):
        options = options or {}
        self.report["own_entity_id"] = own
        tracks = []
        if isinstance(status, dict) and status.get("available"):
            by_id = status.get("members", {})
            if not isinstance(by_id, dict):
                by_id = {}
            member = next((row for row in members
                           if isinstance(row, dict) and row.get("id") == selected_entity), None)
            if member is not None:
                actor = member["id"]
                effects = by_id.get(actor, {})
                if not isinstance(effects, dict):
                    effects = {}
                for group, name, ids in MEMBER_BUFF_EFFECTS:
                    option = options.get(f'preset:{group}', {})
                    if not option.get('enabled', True):
                        continue
                    color = option.get('color')
                    segments = []
                    for segment in effects.get(group, []):
                        if not isinstance(segment, dict):
                            continue
                        buff_nos = segment.get("buff_nos") or [min(ids)]
                        observed_ids = [no for no in buff_nos if type(no) is int]
                        buff_no = min(observed_ids) if observed_ids else min(ids)
                        fixed_color = color or MEMBER_BUFF_COLORS[group]
                        if group == "blood" and segment.get("healing_qualified") is True:
                            fixed_color = MEMBER_BUFF_BLOOD_QUALIFIED_COLOR
                            if color:
                                contrast = '#000000' if QColor(color).lightness() >= 160 else '#ffffff'
                                fixed_color = mix(color, contrast, .55).name()
                        elif group == "collapse" and color is None:
                            fixed_color = MEMBER_BUFF_COLLAPSE_COLORS.get(buff_no, fixed_color)
                        segments.append({
                            **segment,
                            "buff_no": buff_no,
                            "channel": "packet_self",
                            "mode": "packet_state",
                            "left_censored": False,
                            "right_censored": False,
                            "fixed_color": fixed_color,
                        })
                    tracks.append({
                        "name": name,
                        "buff_no": min(ids),
                        "segments": segments,
                        "channel": "packet_self",
                        "member_buff_timeline": True,
                        "member_group": group,
                        "member_id": actor,
                        "member_name": member.get("name") or "名称未解析",
                    })
                for buff_no, buff in sorted(status.get("personal_buffs", {}).get(actor, {}).items()):
                    option = options.get(f'buff:{buff_no}', {})
                    if not option.get('enabled'):
                        continue
                    tracks.append({
                        "name": display_name({**buff, "buff_no": buff_no}, "未命名 Buff"),
                        "buff_no": buff_no,
                        "segments": [{**segment, "buff_no": buff_no, "channel": "packet_self",
                                      "mode": "packet_state", "fixed_color": option.get('color', self.p['good'])}
                                     for segment in buff["segments"]],
                        "channel": "packet_self",
                        "member_buff_timeline": True,
                        "member_group": "custom",
                        "member_id": actor,
                        "member_name": member.get("name") or "名称未解析",
                    })
        self.set_tracks(tracks)
        self.setMinimumHeight(max(self.minimumHeight(), 96))

    def _row_labels(self, index, track):
        heading = track["name"]
        subtitle = "本人" if track["member_id"] == self.report.get("own_entity_id") else "队友"
        if track["member_group"] == "custom":
            subtitle = str(track["buff_no"])
        if not track["segments"]:
            subtitle += " · 未见"
        return heading, subtitle

    def _segment_label(self, track, segment):
        return "", Qt.AlignHCenter

    def paintEvent(self, event):
        super().paintEvent(event)
        if not self.tracks:
            painter = QPainter(self)
            painter.setPen(QColor(self.p["muted"]))
            reason = getattr(self, "unavailable_reason", None) or "本场未观测到可确认的队员增益区间"
            painter.drawText(QRectF(8, self.TOP, self.width() - 16, 38),
                             Qt.AlignCenter | Qt.TextWordWrap, reason)


def health_value_text(row):
    if row.get('hp_max') is None:
        return f"{row['hp']:,.0f}（上限未采集）"
    return f"{row['hp']:,.0f}/{row['hp_max']:,.0f}（{row['ratio']:.1%}）"


class HealthLoadWorker(QThread):
    loaded = Signal(object)
    def __init__(self, folder, parent=None, *, record=None):
        super().__init__(parent)
        self.folder = folder
        self.record=record
    def run(self):
        try:
            value = load_member_health(self.folder,record=self.record,cancelled=self.isInterruptionRequested)
            if self.record and not self.isInterruptionRequested():
                from yylogs.boss_status_views import load_boss_curves
                from yylogs.blood_sacrifice import prepare_blood_applications
                value['blood_applications']=prepare_blood_applications(self.record,self.isInterruptionRequested)
                value['member_buff_status']=prepare_member_buff_status(self.record,self.isInterruptionRequested)
                timeline=(self.record.get("capture_summary") or {}).get("member_status") or {}
                if timeline.get("available"):
                    try:value["boss_curves"]=load_boss_curves(self.record,
                        origin_ms=timeline["origin_unix_ms"],duration_ms=timeline["duration_ms"])
                    except (OSError,ValueError,TypeError,KeyError):
                        value["boss_curves"]={"hp":[],"qi":[],"reason":"本场Boss状态读取失败"}
            if not self.isInterruptionRequested():self.loaded.emit(value)
        except InterruptedError:pass


class MemberCurveChart(QWidget):
    selectionChanged = Signal(float, float)
    selectionReset = Signal(float)
    cursorChanged = Signal(float)
    bloodClicked = Signal(float)
    LEFT, RIGHT, TOP, BOTTOM = 98, 52, 32, 42
    BLOOD_BAND_HEIGHT = 20
    BLOOD_BAND_MARGIN = 0
    HOVER_TOOLTIP_MS = 32
    def __init__(self, palette, kind):
        super().__init__()
        self.p, self.kind = palette, kind
        self.rows, self.starts = [], []
        self.hp_absolute=False
        self.duration = 0
        self.selection = (0, 0)
        self.cursor = None
        self.anchor = None
        self._press_position = None
        self._blood_press = None
        self.boss_curves={"hp":[],"qi":[]}
        self.buff_segments=[]
        self.rate_label=None
        self.amount_label=None
        self.overlays=()
        self.team_member_rows={}
        self.team_member_names={}
        self._pending_tip = self._last_tip = None
        self._tip_timer = QTimer(self)
        self._tip_timer.setSingleShot(True)
        self._tip_timer.setInterval(self.HOVER_TOOLTIP_MS)
        self._tip_timer.timeout.connect(self._show_hover_tip)
        self._selection_timer = QTimer(self)
        self._selection_timer.setSingleShot(True)
        self._selection_timer.setInterval(self.HOVER_TOOLTIP_MS)
        self._selection_timer.timeout.connect(self._commit_drag)
        self._pending_selection = None
        self._resize_pending = False
        self._resize_timer = QTimer(self)
        self._resize_timer.setSingleShot(True)
        self._resize_timer.setInterval(120)
        self._resize_timer.timeout.connect(self._finish_resize)
        self.setMinimumSize(360, 240)
        self.setMouseTracking(True)
        self.setAccessibleName("队员"+kind.upper()+"曲线" if kind in ("dps","hps") else "队员血量百分比曲线")

    def set_data(self, rows, duration):
        self._cancel_drag()
        if self._pending_tip is not None or self._last_tip is not None:
            self._hide_hover_tip()
        self._scene_cache = None
        self.rows, self.duration = rows, duration
        self.hp_absolute=self.kind=='hp' and health_level_key(rows)=='hp'
        if self.kind=='hp':
            self.setAccessibleName('队员血量数值曲线' if self.hp_absolute else '队员血量百分比曲线')
        self.starts = [r.get("start_ms",r["elapsed_ms"]) for r in rows]
        self.update()

    def set_team_members(self, rows, names):
        self.team_member_rows = rows or {}
        self.team_member_names = names or {}

    @property
    def has_estimated_dps(self):
        return self.kind == "dps" and any(r.get("estimated_settlement_damage", 0) > 0 for r in self.rows)

    def _estimate_pen(self):
        return QPen(QColor(self.p['warn']),2,Qt.DashLine,Qt.RoundCap,Qt.RoundJoin)

    def x(self, time):
        return self.LEFT + time / max(1, self.duration) * max(1, self.width()-self.LEFT-self.RIGHT)

    def time_at(self, x):
        return min(self.duration, max(0, (x-self.LEFT) / max(1,self.width()-self.LEFT-self.RIGHT) * self.duration))

    def set_selection(self, start, end):
        if self.selection == (start, end):
            return
        self.selection = (start, end)
        self.update()

    def _cursor_x(self, time):
        scale = self.devicePixelRatioF()
        return round(self.x(time) * scale) / scale

    def set_cursor(self, time):
        if self.cursor == time:
            return
        before = self._cursor_x(self.cursor) if self.cursor is not None else None
        after = self._cursor_x(time) if time is not None else None
        self.cursor = time
        if before != after:
            # Qt combines the dirty strips in one paint event. Redraw the
            # cached scene only under the old and new line, not between them.
            for x in (before, after):
                if x is not None:
                    self.update(QRect(int(x)-2, self.TOP-2, 5, self.height()-self.TOP-self.BOTTOM+5))

    def blood_band_rects(self):
        bottom=self.height()-self.BOTTOM
        band_top=bottom-self.BLOOD_BAND_MARGIN-self.BLOOD_BAND_HEIGHT
        result=[]
        for segment in self.buff_segments:
            left=max(self.LEFT,self.x(segment["start_ms"]))
            right=min(self.width()-self.RIGHT,self.x(segment["end_ms"]))
            if right>left:
                result.append((QRectF(left,band_top,right-left,self.BLOOD_BAND_HEIGHT),segment))
        return result

    def set_overlay(self,curves,keys):
        self._scene_cache = None
        self.boss_curves=curves
        self.overlays=tuple(keys) if self.kind in ("dps","hps") else ()
        self.update()

    def set_buff_segments(self,segments):
        self._scene_cache = None
        self.buff_segments=list(segments or [])
        if not self.buff_segments:
            self.unsetCursor()
        self.update()

    def boss_text_at(self,time):
        parts=[]
        for key in self.overlays:
            label="Boss血量" if key=="hp" else "Boss真气"
            sample=boss_sample_at(self.boss_curves.get(key,[]),time)
            parts.append(f"{label} {sample['ratio']:.1%}（{sample['elapsed_ms']/1000:.3f}s采样）" if sample else f"{label} 未观测")
        return " · ".join(parts)

    def health_text_at(self,time):
        row=boss_sample_at(self.rows,time)
        if row is None:return f"{time/1000:.2f}s · 未观测血量（不补值）"
        text=f"{time/1000:.2f}s · 血量 {health_value_text(row)}"
        if row.get('state'):
            observed=row.get('observed_unix_ms',row['unix_ms'])-row['unix_ms']+row['elapsed_ms']
            text+=f"\n{observed/1000:.2f}s 收到的血量状态"
        return text

    def _blood_band_at(self, time):
        # blood_sacrifice_segments produces ordered, disjoint half-open bands.
        index=bisect_right(self.buff_segments, time, key=_BAND_START)-1
        if index < 0 or time >= self.buff_segments[index]['end_ms']:
            return None
        return self.buff_segments[index]

    def blood_text_at(self, time):
        row=self._blood_band_at(time)
        if row is None:
            return '血祭 Buff：未观测到活跃区间'
        phase={True:'治疗已达标',False:'治疗未达标',None:'治疗达标未确认'}[row.get('healing_qualified')]
        ids=row.get('buff_nos', ())
        return (f"血祭 Buff：观测活跃 · {phase}"
                + (" · ID " + "、".join(map(str,ids)) if ids else '')
                + f"\n{row['start_ms']/1000:.2f}s – {row['end_ms']/1000:.2f}s")

    def rate_text_at(self, time):
        if not self.rows and self.buff_segments:
            return self.blood_text_at(time) + '\n本场未采集到受到治疗事件'
        if not self.rows or self.kind not in ("dps", "hps"):
            return ""
        start,end=self.selection
        if self.kind=="dps" and end>start and start<=time<end:
            return self._selected_rate_text(start,end,time)
        index = min(len(self.rows)-1, max(0, bisect_right(self.starts, time)-1))
        row = self.rows[index]
        amount_key = 'healing' if self.kind == 'hps' else 'damage'
        amount_label = self.amount_label or ('治疗' if self.kind == 'hps' else '伤害')
        rate_label = self.rate_label or self.kind.upper()
        text = f"{row['start_ms']/1000:.2f}s - {row['end_ms']/1000:.2f}s\n{rate_label} {row[self.kind]:,.1f} · {amount_label} {row[amount_key]:,.1f}"
        settlements = row.get('settlement_windows', ())
        if settlements:
            text += (f"（含估算）\n已采伤害 {row['observed_damage']:,.1f}"
                     f" · 本段结算估算 {row['estimated_settlement_damage']:,.1f}")
            text += '\n\n结算类伤害（估算窗口，非逐击时间）'
            for window in settlements[:12]:
                text += (f"\n{window['name']}  {window['damage']:,.2f}"
                         f" · {window['start_ms']/1000:.2f}s - {window['end_ms']/1000:.2f}s"
                         " · 累计统计窗口")
            if len(settlements) > 12:
                text += f"\n另有 {len(settlements)-12} 个累计窗口"
        skills = row.get('skills') or []
        if skills and amount_key == 'damage':
            if settlements:
                text += "\n\n已采技能（秒均 DPS / 伤害 / 占已采伤害）"
            else:
                share_label = '该秒占比' if row['end_ms']-row['start_ms'] <= 1000 else '本段占比'
                text += f"\n\n技能明细（秒均 DPS / 伤害 / {share_label}）"
            limit = 12
            # Bound the popup for unusually dense seconds; totals remain exact.
            for skill in skills[:limit]:
                text += f"\n{skill['name']}  {skill['dps']:,.1f} DPS · {skill['damage']:,.1f} 伤害"
                text += (f" · {skill['hits']} 次命中" if type(skill.get('hits')) is int
                         else " · 命中次数未保存")
                if skill.get('share') is not None:
                    text += f" · {skill['share']:.1%}"
            if len(skills) > limit:
                text += f"\n另有 {len(skills)-limit} 项，可在详细伤害面板查看完整技能表"
        elif amount_key == 'damage' and row.get('observed_damage', row[amount_key]):
            text += "\n\n本段技能明细未保存"
        if self.overlays:
            text += "\n\n" + f"游标 {time/1000:.3f}s\n" + self.boss_text_at(time)
        if self.buff_segments:
            text += "\n\n" + self.blood_text_at(time)
        if self.team_member_rows:
            row = self.rows[index]
            text += self._team_interval_text(row['start_ms'], row['end_ms'])
        return text

    def _selected_rate_text(self,start,end,time):
        stats=interval_stats(self.rows,[],start,end,rate="dps")
        span=(end-start)/1000
        if stats["average_dps"] is None:
            text=f"框选区间 {start/1000:.2f}s - {end/1000:.2f}s\n本区间没有可用的伤害时间数据"
        else:
            team_label='全队 DPS' if self.team_member_rows else '区间 DPS'
            text=(f"框选区间 {start/1000:.2f}s - {end/1000:.2f}s\n"
                  f"{team_label} {stats['average_dps']:,.1f} · 伤害 {stats['damage']:,.1f}")
            if stats["estimated_settlement_damage"]:
                text+=(f"\n已采伤害 {stats['damage']-stats['estimated_settlement_damage']:,.1f}"
                       f" · 本段结算估算 {stats['estimated_settlement_damage']:,.1f}")
        skills=interval_skill_summary(self.rows,start,end)
        if not self.team_member_rows and skills["skills"]:
            text+="\n\n技能明细（区间 DPS / 伤害 / 命中次数 / 占已采技能伤害）"
            for skill in skills["skills"][:12]:
                amount=skill["damage"]
                text+=(f"\n{skill['name']}  {float(amount/Decimal(str(span))):,.1f} DPS"
                       f" · {amount:,.1f} 伤害")
                text+=(f" · {skill['hits']} 次命中" if skill["hits"] is not None
                       else " · 命中次数未保存")
                if skills["damage"]:
                    text+=f" · {float(amount/skills['damage']):.1%}"
            if len(skills["skills"])>12:
                text+=f"\n另有 {len(skills['skills'])-12} 项，可在详细伤害面板查看完整技能表"
        elif not self.team_member_rows and not skills["available"]:
            text+="\n\n本段技能明细未保存"
        elif not self.team_member_rows and not skills["skills"]:
            text+="\n\n本区间未观测到技能伤害"
        if self.overlays:
            text += "\n\n" + f"游标 {time/1000:.3f}s\n" + self.boss_text_at(time)
        if self.buff_segments:
            text += "\n\n" + self.blood_text_at(time)
        if self.team_member_rows:
            text += self._team_interval_text(start,end,include_total=False)
        return text

    def _team_interval_text(self,start,end,*,include_total=True):
        if end <= start:
            return ''
        text=''
        if include_total:
            total=interval_stats(self.rows,[],start,end,rate='dps')
            text=(f"\n\n全队 DPS {total['average_dps']:,.1f} · 伤害 {total['damage']:,.1f}"
                  if total['average_dps'] is not None else "\n\n全队 DPS 未观测")
        member_stats=[(entity, interval_stats(rows,[],start,end,rate='dps'))
                      for entity,rows in self.team_member_rows.items()]
        member_stats.sort(key=lambda item: (item[1]['average_dps'] is not None,
                                             item[1]['damage']), reverse=True)
        for entity,stats in member_stats:
            name=self.team_member_names.get(entity) or '名称未解析'
            text+=(f"\n{name}  DPS {stats['average_dps']:,.1f} · 伤害 {stats['damage']:,.1f}"
                   if stats['average_dps'] is not None else f"\n{name}  未观测")
        return text

    def paintEvent(self, event):
        q=QPainter(self)
        key=(self.width(),self.height(),self.devicePixelRatioF(),id(self.rows),
             self.duration,id(self.boss_curves),self.overlays,
             self.hp_absolute,self.rate_label,self.kind,self.font(),tuple(self.p.items()))
        cached=getattr(self,'_scene_cache',None)
        if cached is None or cached[0]!=key:
            if cached is not None and self._resize_pending and self._resize_timer.isActive():
                # Keep resize drags cheap: scale the last completed static
                # scene until the geometry has settled, then render once.
                q.drawPixmap(self.rect(), cached[1])
            else:
                scale=self.devicePixelRatioF()
                image=QPixmap(round(self.width()*scale),round(self.height()*scale))
                image.setDevicePixelRatio(scale);image.fill(Qt.transparent)
                static=QPainter(image)
                static.setFont(self.font())
                try:self._paint_static(static)
                finally:static.end()
                self._scene_cache=(key,image)
                q.drawPixmap(0,0,image)
        else:
            q.drawPixmap(0,0,cached[1])
        top,bottom=self.TOP,self.height()-self.BOTTOM
        if self.selection[1]>self.selection[0]:
            shade=QColor(self.p['accent']);shade.setAlpha(35)
            q.fillRect(QRectF(self.x(self.selection[0]),top,self.x(self.selection[1])-self.x(self.selection[0]),bottom-top),shade)
        if self.cursor is not None:
            q.setPen(QPen(QColor(self.p['muted']),1,Qt.DashLine))
            x=self._cursor_x(self.cursor)
            q.drawLine(QPointF(x,top),QPointF(x,bottom))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if getattr(self, '_scene_cache', None) is not None:
            self._resize_pending = True
            self._resize_timer.start()

    def _finish_resize(self):
        self._resize_pending = False
        self._scene_cache = None
        self.update()

    def _paint_static(self,q):
        q.setRenderHint(QPainter.Antialiasing)
        top,bottom=self.TOP,self.height()-self.BOTTOM
        width=self.width()-self.LEFT-self.RIGHT
        rate=self.kind in ("dps","hps")
        has_estimates=self.has_estimated_dps
        color=self.p["accent_text" if self.rate_label=="受疗HPS" else
                     "hps" if self.kind=="hps" else "good" if self.overlays else "accent" if rate else "hp"]
        grid=grid_pen(self.p)
        high=(max((r[self.kind] for r in self.rows if not r.get('gap')),default=1) if rate else
              max((r['hp'] for r in self.rows if not r.get('gap')),default=1) if self.hp_absolute else 1)
        high=max(high,1)
        if has_estimates:
            high *= 1.1  # Keep the estimated peak clear of the Boss 100% line.
        # Blood intervals are a background annotation, not a cover over the
        # HPS staircase. Draw its color and text before the grid and curve.
        self._paint_blood_bands(q)
        for fraction in (0,.5,1):
            y=bottom-fraction*(bottom-top)
            q.setPen(grid)
            q.drawLine(QPointF(self.LEFT,y),QPointF(self.width()-self.RIGHT,y))
            q.setPen(QColor(self.p["muted"]))
            label=f"{fraction*high:,.0f}" if rate or self.hp_absolute else f"{fraction*100:.0f}%"
            q.drawText(8,int(y+4),label)
            if self.overlays:
                q.drawText(QRectF(self.width()-self.RIGHT+5,y-9,self.RIGHT-7,20),Qt.AlignRight|Qt.AlignVCenter,f"{fraction*100:.0f}%")
        for fraction in ticks(width):
            time=self.duration*fraction
            x=self.x(time)
            q.setPen(grid)
            q.drawLine(QPointF(x,top),QPointF(x,bottom))
            q.setPen(QColor(self.p["muted"]))
            time_label=f"{time/1000:.1f}s" if self.duration<6000 else f"{time/1000:.0f}s"
            tick_text(q,x,bottom+9,time_label,self.width())
        q.setPen(QColor(self.p["text"]))
        title=("DPS" if has_estimates else
               self.rate_label+" · 分段受到治疗／秒" if self.rate_label=="受疗HPS" else
               "HPS · 分段治疗／秒" if self.kind=="hps" else
               "DPS · 分段伤害／秒" if self.kind=="dps" else
               "血量 · 当前值" if self.hp_absolute else "血量 · 当前／上限")
        q.drawText(8,20,title)
        metrics=q.fontMetrics()
        header_end=8+metrics.horizontalAdvance(title)
        if has_estimates:
            y=20-metrics.xHeight()/2
            for pen,label in ((curve_pen(color),"仅已采"),(self._estimate_pen(),"含结算估算")):
                x=header_end+14
                q.setPen(pen)
                q.drawLine(QPointF(x,y),QPointF(x+22,y))
                q.setPen(QColor(self.p["text"]))
                q.drawText(x+27,20,label)
                header_end=x+27+metrics.horizontalAdvance(label)
        if self.overlays:
            axis_label="右轴 · Boss状态%"
            if header_end+12+metrics.horizontalAdvance(axis_label)<=self.width()-self.RIGHT:
                q.drawText(QRectF(self.LEFT,0,width,25),Qt.AlignRight|Qt.AlignVCenter,axis_label)
            for key in self.overlays:
                q.setPen(QPen(QColor(self.p[key]),1.7,
                              Qt.SolidLine if key=="hp" else Qt.DashLine))
                previous=None
                for row in self.boss_curves.get(key,[]):
                    if row.get("gap"):
                        previous=None
                        continue
                    if not 0<=row["elapsed_ms"]<=self.duration:continue
                    point=QPointF(self.x(row["elapsed_ms"]),bottom-row["ratio"]*(bottom-top))
                    if previous and (previous[2] or 0<=row["elapsed_ms"]-previous[0]<=2500):
                        if row.get('state'):
                            corner=QPointF(point.x(),previous[1].y())
                            q.drawLine(previous[1],corner);q.drawLine(corner,point)
                        else:q.drawLine(previous[1],point)
                    q.drawEllipse(point,1.5,1.5)
                    if row.get('state') and row.get('valid_until_ms',row['elapsed_ms'])>row['elapsed_ms']:
                        q.drawLine(point,QPointF(self.x(min(self.duration,row['valid_until_ms'])),point.y()))
                    previous=(row["elapsed_ms"],point,row.get('state') is True)
        if self.kind=="dps":
            observed,dashed=_member_dps_paths(self.rows,self.x,top,bottom,high)
            q.setBrush(Qt.NoBrush)
            q.setPen(curve_pen(color))
            q.drawPath(observed)
            q.setPen(self._estimate_pen())
            q.drawPath(dashed)
        else:
            series=SeriesPath(bottom)
            markers=[]
            previous=None
            for row in self.rows:
                if row.get("gap"):
                    previous=None
                    series.split()
                    continue
                value=(row[self.kind] if rate else
                       row['hp'] if self.hp_absolute else row["ratio"])
                point=QPointF(self.x(row["elapsed_ms"]),bottom-value/high*(bottom-top))
                if rate:
                    left=QPointF(self.x(row["start_ms"]),point.y())
                    right=QPointF(self.x(row["end_ms"]),point.y())
                    follows=previous is not None and previous['end_ms']==row['start_ms']
                    series.add(left,connect=follows)
                    series.add(right)
                else:
                    held=row.get('state') and 'valid_until_ms' in row
                    follows=bool(previous and (previous.get('valid_until_ms')==row['elapsed_ms'] if held
                                              else row.get("continuous", True)))
                    series.add(point,connect=follows,smooth=follows and not (held or previous.get('state')))
                    if held:
                        right=QPointF(self.x(row['valid_until_ms']),point.y())
                        series.add(right)
                    markers.append(point)
                previous=row
            paint_series(q,series,color,top,bottom,markers)
        if not any(not r.get("gap") for r in self.rows):
            q.setPen(QColor(self.p["muted"]))
            q.drawText(QRectF(self.LEFT,top,width,bottom-top),Qt.AlignCenter|Qt.TextWordWrap,
                       "本场未保存此角色的治疗时间数据" if self.kind=="hps" else "本场未保存此角色的伤害时间数据" if self.kind=="dps" else "本场未保存此角色的血量采样")

    def _paint_blood_bands(self, q):
        bands=self.blood_band_rects()
        for index,(band,segment) in enumerate(bands):
            qualified = segment.get('healing_qualified')
            color = 'good' if qualified is True else 'hp'
            q.setPen(Qt.NoPen)
            q.setBrush(mix(self.p[color],self.p['panel'],.28 if qualified is True else .20))
            join_left=join_right=False
            application=segment.get("application_key")
            if application is not None:
                if index:
                    previous=bands[index-1][1]
                    join_left=(previous.get("end_ms")==segment.get("start_ms")
                               and previous.get("application_key")==application)
                if index+1<len(bands):
                    following=bands[index+1][1]
                    join_right=(segment.get("end_ms")==following.get("start_ms")
                                and following.get("application_key")==application)
            q.fillPath(joined_interval_outline(band,join_left,join_right,0),q.brush())
            state = '已达标' if qualified is True else '待达标' if qualified is False else '血祭'
            label=f"{state} · {segment['start_ms']/1000:.2f}–{segment['end_ms']/1000:.2f}s"
            if q.fontMetrics().horizontalAdvance(label)+10>band.width():label=state
            if q.fontMetrics().horizontalAdvance(label)+6<=band.width():
                q.setPen(QColor(self.p['text']))
                q.drawText(band,Qt.AlignCenter,label)
        q.setBrush(Qt.NoBrush)

    def mousePressEvent(self,event):
        if event.button()==Qt.LeftButton and self.LEFT<=event.position().x()<=self.width()-self.RIGHT:
            self.anchor=self.time_at(event.position().x())
            self._press_position=event.position().toPoint()
            self._blood_press = event.position().toPoint() if self._blood_hit(event.position()) else None

    def _blood_hit(self, position):
        if not self.buff_segments or not self.LEFT <= position.x() <= self.width()-self.RIGHT:
            return False
        bottom=self.height()-self.BOTTOM-self.BLOOD_BAND_MARGIN
        return (bottom-self.BLOOD_BAND_HEIGHT <= position.y() <= bottom
                and self._blood_band_at(self.time_at(position.x())) is not None)

    def mouseMoveEvent(self,event):
        x=event.position().x()
        if self.buff_segments:
            shape=Qt.PointingHandCursor if self._blood_hit(event.position()) else Qt.ArrowCursor
            if QWidget.cursor(self).shape() != shape:
                self.setCursor(shape)
        if x<self.LEFT:
            if self._pending_tip is not None or self._last_tip is not None:
                self._hide_hover_tip()
            self._pending_selection = None
            return
        time=self.time_at(x)
        self.cursorChanged.emit(time)
        if self._blood_press is not None and (
                event.position().toPoint()-self._blood_press).manhattanLength() >= QApplication.startDragDistance():
            self._blood_press = None
        if self.anchor is not None and self._blood_press is None:
            self._pending_selection = (min(time,self.anchor), max(time,self.anchor))
            if not self._selection_timer.isActive():
                self._selection_timer.start()
        if self.rows or self.buff_segments:
            self._pending_tip = (time, event.globalPosition().toPoint())
            if not self._tip_timer.isActive():
                self._tip_timer.start()

    def _commit_drag(self):
        selection, self._pending_selection = self._pending_selection, None
        if selection is not None:
            self.selectionChanged.emit(*selection)

    def _cancel_drag(self):
        self._selection_timer.stop()
        self._pending_selection = self.anchor = None
        self._press_position = None
        self._blood_press = None

    def _show_hover_tip(self):
        pending, self._pending_tip = self._pending_tip, None
        if pending is None:
            return
        time, point = pending
        text = self.rate_text_at(time) if self.kind in ("dps","hps") else self.health_text_at(time)
        if text != self._last_tip or not QToolTip.isVisible():
            QToolTip.showText(point, chart_tooltip_html(text,self.p), self)
            self._last_tip = text

    def _hide_hover_tip(self):
        self._tip_timer.stop()
        self._pending_tip = self._last_tip = None
        QToolTip.hideText()

    def mouseReleaseEvent(self,event):
        if self.anchor is not None and event.button() == Qt.LeftButton:
            time=self.time_at(event.position().x())
            anchor, press = self.anchor, self._press_position
            click = press is not None and (
                event.position().toPoint()-press).manhattanLength() < QApplication.startDragDistance()
            self._cancel_drag()
            if click and self._blood_hit(event.position()):
                self._hide_hover_tip()
                self.selectionReset.emit(time)
                self.bloodClicked.emit(time)
            elif not click and abs(time-anchor)>=1:
                self.selectionChanged.emit(min(time,anchor),max(time,anchor))
            elif click:
                self.selectionReset.emit(time)
        super().mouseReleaseEvent(event)

    def leaveEvent(self,event):
        self._hide_hover_tip()
        self.unsetCursor()
        super().leaveEvent(event)

    def hideEvent(self,event):
        self._cancel_drag()
        if self._pending_tip is not None or self._last_tip is not None:
            self._hide_hover_tip()
        super().hideEvent(event)


class MemberStatusPage(QWidget):
    def __init__(self,record,palette,*,prepared=None):
        super().__init__()
        self.setObjectName("memberStatusObservation")
        self.record,self.p=record,palette
        self._is_packet = record.get('capture_backend') == 'packet'
        self.timeline=(record.get("capture_summary") or {}).get("member_status") or {}
        self.packet_damage_members = ({m['id']: m for m in record.get('members', [])
                                       if m.get('damage') is not None and m.get('dps') is not None}
                                      if self._is_packet else {})
        self.healing_summary=(record.get('healing_summary') or
            (record.get('capture_summary') or {}).get('healing_summary') or {})
        self.healing_timeline=self.healing_summary.get('timeline') or {}
        self.received_healing_timeline=self.healing_summary.get('received_timeline') or {}
        self.received_record_count=self.healing_summary.get('received_record_count')
        self.received_by_recipient=self.healing_summary.get('received_by_recipient')
        self.blood_ids=[]
        self.buff_timeline=record.get('buff_timeline') or {}
        self._blood_apps = self.team_blood = self._blood_dialog = None
        self.rate='dps'
        self.duration=self.timeline.get("duration_ms",0)
        self._stats_range=(0.0,float(self.duration))
        from yylogs.observation_preferences import own_actor, observation_members
        self._own_actor = own_actor(record)
        self._observation_members = observation_members(record)
        self.health={"available":False,"samples":[],"reason":"正在读取本场血量采样…"}
        self.member_buff_status=(prepared or {}).get("member_buff_status")
        self.buff_track_options = track_preferences(record)
        self.boss_curves={"hp":[],"qi":[]}
        self.worker=None
        self.dps_rows,self.hp_rows=[],[]
        outer=QVBoxLayout(self);outer.setContentsMargins(0,0,0,0)
        self.scroll=QScrollArea();self.scroll.setWidgetResizable(True);self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        content=QWidget();box=QVBoxLayout(content);box.setSizeConstraint(QLayout.SetMinimumSize)
        box.setContentsMargins(0,10,0,12);box.setSpacing(8)
        self._content_layout = box
        self.scroll.setWidget(content);outer.addWidget(self.scroll)
        controls=QHBoxLayout()
        controls.addWidget(QLabel("角色"))
        self.member=QComboBox();self.member.setAccessibleName("选择观测角色或全队观测")
        self.member.addItem('全队观测', TEAM_BLOOD)
        self._blood_names = {m['id']: m.get('name') or '名称未解析' for m in self._observation_members}
        if self._own_actor is None and self._is_packet:
            self.member.addItem('请选择观测角色', None)
        for m in self._observation_members:
            self.member.addItem(self._blood_names[m['id']] + (" · 本人" if m['id'] == self._own_actor else ""), m['id'])
        existing={self.member.itemData(i) for i in range(self.member.count())}
        for entity,member in self.timeline.get("members",{}).items():
            if entity not in existing:
                self.member.addItem((member.get("name") or "名称未解析")+" · 无已采伤害",entity)
                existing.add(entity)
        for entity,member in self.healing_timeline.get("members",{}).items():
            if entity not in existing:
                self.member.addItem((member.get("name") or "名称未解析")+" · 治疗",entity)
                existing.add(entity)
        for entity,member in self.received_healing_timeline.get("members",{}).items():
            if entity not in existing:
                self.member.addItem((member.get("name") or "名称未解析")+" · 受疗",entity)
                existing.add(entity)
        if self.member.count() > 1:
            self.member.setCurrentIndex(1)
        controls.addWidget(self.member,1)
        self.interval_label = QLabel("曲线分段")
        controls.addWidget(self.interval_label)
        self.interval=QComboBox();self.interval.setAccessibleName("伤害或治疗曲线分段秒数")
        for seconds in (1,3,5):self.interval.addItem(f"{seconds} 秒",seconds*1000)
        controls.addWidget(self.interval);box.addLayout(controls)
        self.single_view = QWidget()
        box.addWidget(self.single_view)
        box = QVBoxLayout(self.single_view);box.setContentsMargins(0,0,0,0);box.setSpacing(8)
        modes=QHBoxLayout();modes.addWidget(QLabel("曲线对照"))
        self.boss_mode=QComboBox();self.boss_mode.setAccessibleName("选择队友状态曲线模式")
        for name,keys in (("DPS + Boss 血量 / 真气",("hp","qi")),
                          ("HPS + Boss 真气 + Boss 血量",("hps","qi","hp")),
                          ("血祭受疗 HPS",("blood","received"))):
            self.boss_mode.addItem(name,keys)
        modes.addWidget(self.boss_mode,1);box.addLayout(modes)
        self.overlay_note=QLabel();self.overlay_note.setWordWrap(True);self.overlay_note.setProperty("kind","small")
        box.addWidget(self.overlay_note)
        ranges=QHBoxLayout()
        self.selection_hint=QLabel("长按鼠标左键框选时间轴")
        self.selection_hint.setProperty("kind","small")
        self.selection_hint.setAccessibleName("时间轴框选提示")
        ranges.addWidget(self.selection_hint,1)
        self.extrema=QComboBox();self.extrema.setAccessibleName("选择DPS峰值或低谷区间")
        self.extrema.addItem("定位高低区间",None)
        for name,key in (("DPS最高区间","peak"),("DPS最低区间","low"),("血量最高时段","hp_high"),("血量最低时段","hp_low")):
            self.extrema.addItem(name,key)
        self.extrema.currentIndexChanged.connect(self.select_extreme)
        ranges.addWidget(self.extrema);box.addLayout(ranges)
        box.addWidget(section_rule())
        self.dps_stats_toggle=QToolButton()
        self.dps_stats_toggle.setText("DPS 区间统计")
        self.dps_stats_toggle.setArrowType(Qt.RightArrow)
        self.dps_stats_toggle.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.dps_stats_toggle.setAutoRaise(True)
        self.dps_stats_toggle.setCheckable(True)
        self.dps_stats_toggle.setAccessibleName("展开 DPS 区间统计")
        self.dps_stats_toggle.setToolTip("展开或收起 DPS 区间统计")
        box.addWidget(self.dps_stats_toggle,0,Qt.AlignLeft)
        self.dps_stats=QLabel();self.dps_stats.setWordWrap(True);self.dps_stats.setProperty("kind","muted");box.addWidget(self.dps_stats)
        self.dps_stats.hide()
        self.dps_stats_toggle.toggled.connect(self.dps_stats.setVisible)
        self.dps_stats_toggle.toggled.connect(
            lambda expanded:self.dps_stats_toggle.setArrowType(Qt.DownArrow if expanded else Qt.RightArrow))
        self.dps_stats_toggle.toggled.connect(
            lambda expanded:self.dps_stats_toggle.setAccessibleName(
                "收起 DPS 区间统计" if expanded else "展开 DPS 区间统计"))
        self.dps_chart=MemberCurveChart(palette,"dps");box.addWidget(self.dps_chart)
        buff_heading=QLabel("队员 Buff 时间轴")
        buff_heading.setProperty("kind","heading")
        box.addWidget(section_rule())
        buff_header = QHBoxLayout()
        buff_header.addWidget(buff_heading, 1)
        self.buff_tracks_button = QPushButton("自选轨道")
        self.buff_tracks_button.setAccessibleName("自选队员 Buff 轨道及颜色")
        self.buff_tracks_button.setToolTip("选择时间轴上显示的 Buff 并调整配色")
        decorate(self.buff_tracks_button, 'settings-2')
        self.buff_tracks_button.setIcon(icon('settings-2', palette['text'], dpr=self.devicePixelRatioF()))
        self.buff_tracks_button.clicked.connect(self.choose_buff_tracks)
        buff_header.addWidget(self.buff_tracks_button)
        box.addLayout(buff_header)
        self.buff_note=QLabel()
        self.buff_note.setWordWrap(True)
        self.buff_note.setProperty("kind","small")
        self.buff_note.setAccessibleName("队员增益观测说明")
        box.addWidget(self.buff_note)
        self.buff_scroll=QScrollArea()
        self.buff_scroll.setFrameShape(QFrame.NoFrame)
        self.buff_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.buff_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.buff_scroll.setWidgetResizable(True)
        self.buff_chart=MemberBuffTimeline(self.duration,palette)
        self.buff_scroll.setWidget(self.buff_chart)
        self.buff_scroll.setFixedHeight(320)
        box.addWidget(self.buff_scroll)
        box.addWidget(section_rule())
        self.hp_stats=QLabel();self.hp_stats.setWordWrap(True);self.hp_stats.setProperty("kind","muted");box.addWidget(self.hp_stats)
        self.hp_chart=MemberCurveChart(palette,"hp");box.addWidget(self.hp_chart)
        has_estimates = any(row.get('estimated_settlement_windows') for row in self.timeline.get('members', {}).values())
        explanation = ("结算曲线只绘制能唯一匹配累计统计窗口的部分；无法定位的伤害不绘制。"
                       if has_estimates else "DPS/HPS为已采事件分段值；")
        if has_estimates:
            explanation += "结算估算窗口不代表逐击时间。"
        explanation += "DPS平滑曲线仅连接各分段原值，不改变统计口径。"
        explanation += ("HPS 是已采治疗，不等于有效治疗。血祭达标以 Buff 状态为准，不从 HPS 倒推；"
                        "缺失数据不补 0。Boss 和队员血量缺口不连线。")
        if (record.get("capture_summary") or {}).get("known_truncated"):
            explanation='本场记录已截断，后段曲线可能不完整。\n'+explanation
        self.note=QLabel(explanation)
        self.note.setWordWrap(True);self.note.setProperty("kind","small")
        self.note.setAccessibleName("队员状态观测说明")
        self.note.setAccessibleDescription(explanation)
        box.addWidget(self.note)
        # Keep the explanation as a fixed page-bottom note. A widget tooltip
        # here competes with the data tooltip shown by the chart itself.
        for chart in (self.dps_chart,self.hp_chart):
            chart.selectionChanged.connect(self.set_chart_selection)
            chart.selectionReset.connect(self.reset_chart_selection)
            chart.cursorChanged.connect(self.sync_cursor)
        self.buff_chart.cursorChanged.connect(self.sync_cursor)
        self.dps_chart.bloodClicked.connect(self.open_member_blood)
        self.member.currentIndexChanged.connect(self.refresh);self.interval.currentIndexChanged.connect(self.refresh)
        self.boss_mode.currentIndexChanged.connect(self.overlay_changed)
        self.refresh()
        if prepared is not None:self.health_loaded(prepared)
        elif record.get("capture_folder") or record.get("buff_timeline") or record.get("boss_health") or record.get("boss_qi"):
            self.worker=HealthLoadWorker(record.get("capture_folder"),self,record=record)
            self.worker.loaded.connect(self.health_loaded)
            self.worker.start()
        else:self.health_loaded(load_member_health(None))

    def health_loaded(self,value):
        self.health=value
        if "member_buff_status" in value:
            self.member_buff_status=value["member_buff_status"]
        self.buff_chart.report["duration_ms"] = self.duration
        if 'blood_applications' in value:
            self._blood_apps = value['blood_applications']
        if "boss_curves" in value:
            self.boss_curves=value["boss_curves"]
            if self.boss_curves.get('qi_absolute'):
                self.boss_curves={**self.boss_curves,'qi':[],'qi_reason':'真气仅有原值，请在 Boss 状态页查看'}
        self.refresh()

    def refresh(self):
        entity=self.member.currentData()
        team = entity == TEAM_BLOOD
        self.refresh_member_buff_timeline(entity)
        switching = self.single_view.isHidden() != team
        self.single_view.setVisible(not team)
        self.interval_label.setVisible(True)
        self.interval.setVisible(True)
        if switching:
            self.scroll.verticalScrollBar().setValue(0)
        if team:
            self.show_team_blood()
            return
        if self.team_blood is not None:
            self.team_blood.hide()
        self.dps_rows=damage_curve(self.timeline,entity,self.interval.currentData() or 1000)
        self.hp_rows=health_curve(self.health,entity,self.timeline.get("origin_unix_ms",0),self.duration)
        self.dps_chart.set_data(self.dps_rows,self.duration)
        self.hp_chart.set_data(self.hp_rows,self.duration)
        self.overlay_changed()
        self.range_changed()

    def refresh_member_buff_timeline(self, entity):
        status = self.member_buff_status
        available = isinstance(status, dict) and status.get("available")
        member = next((row for row in self._observation_members if row.get("id") == entity), None)
        self.buff_tracks_button.setEnabled(bool(available and member is not None))
        self.buff_chart.unavailable_reason = (
            (status.get("reason") if isinstance(status, dict) else None)
            or "本场未保存队员增益时间轴")
        self.buff_chart.set_member_status(
            status, self._observation_members, self._own_actor, entity, options=self.buff_track_options)
        if not available:
            self.buff_note.setText(self.buff_chart.unavailable_reason)
            return
        if not isinstance(entity, str):
            self.buff_chart.unavailable_reason = "请选择队员查看其增益时间轴"
            self.buff_note.setText(self.buff_chart.unavailable_reason)
            return
        if member is None:
            self.buff_chart.unavailable_reason = "所选角色没有可核对的队员增益数据"
            self.buff_note.setText(self.buff_chart.unavailable_reason)
            return
        count = sum(len(track["segments"]) for track in self.buff_chart.tracks)
        name = member.get("name") or "名称未解析"
        self.buff_chart.unavailable_reason = "没有可显示的已选 Buff 轨道"
        self.buff_note.setText(f"{name}：观测到 {count} 段已选 Buff"
                              if count else f"{name}：未观测到已选 Buff 的区间")

    def choose_buff_tracks(self):
        entity = self.member.currentData()
        if not self.buff_tracks_button.isEnabled():
            return
        options = track_preferences(self.record)
        choices = [(f'preset:{group}', f'{name} · 预设', MEMBER_BUFF_COLORS[group])
                   for group, name, _ in MEMBER_BUFF_EFFECTS]
        personal = self.member_buff_status.get('personal_buffs', {}).get(entity, {})
        for buff_no, buff in sorted(personal.items()):
            name = display_name({**buff, 'buff_no': buff_no}, '未命名 Buff')
            choices.append((f'buff:{buff_no}', f'{name} · {buff_no}', self.p['good']))
        choices.extend((key, f"Buff {key[5:]} · 该队员未观测", self.p['good'])
                       for key in sorted(options) if key.startswith('buff:') and int(key[5:]) not in personal)
        dialog = MemberBuffTrackDialog(choices, options, self)
        accepted = dialog.exec() == QDialog.Accepted
        selected = dialog.selected_options() if accepted else None
        dialog.deleteLater()
        if selected is None:
            return
        try:
            save_preference(self.record, TRACK_PREFERENCE, selected)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, '轨道设置未保存', str(exc))
            return
        self.buff_track_options = selected
        self.refresh_member_buff_timeline(self.member.currentData())

    def blood_applications(self):
        if self._blood_apps is None and self.worker is None:
            from yylogs.blood_sacrifice import prepare_blood_applications
            self._blood_apps = prepare_blood_applications(self.record)
        return self._blood_apps

    def show_team_blood(self):
        if self.team_blood is None:
            from yylogs.blood_sacrifice_views import TeamBloodPanel
            self.team_blood = TeamBloodPanel(self.p, self._blood_names, self.duration)
            self.team_blood.details_requested.connect(self.open_blood_detail)
            self._content_layout.addWidget(self.team_blood)
        team_rows, member_rows = team_damage_curves(
            self.timeline, self._blood_names, self.interval.currentData() or 1000)
        self.team_blood.set_dps_data(team_rows, member_rows, self._blood_names, self.boss_curves)
        self.team_blood.set_applications(self.blood_applications())
        self.team_blood.show()

    def open_member_blood(self, at):
        apps = self.blood_applications()
        def hint(text):
            QToolTip.showText(self.dps_chart.mapToGlobal(self.dps_chart.rect().bottomLeft()), text, self.dps_chart)
        if apps is None:
            hint('正在读取本场血祭，请稍后再试')
            return
        matches = [row for row in apps.get(self.member.currentData(), ())
                   if row['start_ms'] <= at < row['end_ms']]
        if len(matches) == 1:
            self.open_blood_detail(matches[0])
        elif matches:
            # Overlapping applications are not collapsed into one ranking.
            from PySide6.QtGui import QCursor
            from PySide6.QtWidgets import QMenu
            from yylogs.player_action_views import stamp
            menu = QMenu(self)
            for row in matches:
                action = menu.addAction(f"{row['name']} · {stamp(row['start_ms']/1000)} – {stamp(row['end_ms']/1000)}")
                action.triggered.connect(lambda checked=False, row=row: self.open_blood_detail(row))
            menu.exec(QCursor.pos())
            menu.deleteLater()
        else:
            hint('本场没有可核对的这次血祭明细')

    def open_blood_detail(self, row):
        if self._blood_dialog is not None:
            return
        from yylogs.blood_sacrifice_views import BloodHealingDialog
        QToolTip.hideText()
        dialog = self._blood_dialog = BloodHealingDialog(row, self._blood_names, self.p, self)
        dialog.setAttribute(Qt.WA_DeleteOnClose)
        dialog.finished.connect(self._blood_detail_closed)
        dialog.open()

    def _blood_detail_closed(self):
        self._blood_dialog = None

    def overlay_changed(self):
        if self.member.currentData() == TEAM_BLOOD:
            return
        selection=tuple(self.boss_mode.currentData() or ())
        self.blood_mode='blood' in selection
        keys=tuple(key for key in selection if key in ('hp','qi'))
        self.rate='hps' if ('hps' in selection or self.blood_mode) else 'dps'
        self.dps_chart.kind=self.rate
        self.dps_chart.setAccessibleName('队员'+('受疗HPS' if self.blood_mode else self.rate.upper())+'与Boss状态对照曲线')
        entity=self.member.currentData()
        interval=self.interval.currentData() or 1000
        if self.blood_mode:
            self.rate_rows=healing_curve(self.received_healing_timeline,entity,interval)
        elif self.rate=='hps':
            self.rate_rows=healing_curve(self.healing_timeline,entity,interval)
        else:
            self.rate_rows=self.dps_rows
        self.buff_segments=(blood_sacrifice_segments(self.buff_timeline,entity,
            self.timeline.get('origin_unix_ms',0),self.duration) if self.blood_mode else [])
        self.blood_ids=sorted({buff_no for row in self.buff_segments
                               for buff_no in row.get('buff_nos',())})
        self.dps_chart.rate_label='受疗HPS' if self.blood_mode else self.rate.upper()
        self.dps_chart.amount_label='受到治疗' if self.blood_mode else ('治疗' if self.rate=='hps' else '伤害')
        has_received=any(row.get('healing',0)>0 for row in self.rate_rows) if self.blood_mode else False
        received_count=(self.received_by_recipient.get(entity,0) if isinstance(self.received_by_recipient,dict)
                        else self.received_record_count)
        if received_count is None:received_count=1 if has_received else 0
        if self.blood_mode and not has_received and received_count==0:
            self.rate_rows=[]
        self.dps_chart.set_data(self.rate_rows,self.duration)
        self.dps_chart.set_buff_segments(self.buff_segments)
        rate_label='受疗HPS' if self.blood_mode else self.rate.upper()
        self.extrema.setItemText(1,rate_label+'最高区间')
        self.extrema.setItemText(2,rate_label+'最低区间')
        self.extrema.setAccessibleName('选择'+rate_label+'峰值或低谷区间')
        self.dps_chart.set_overlay(self.boss_curves,keys)
        if self.blood_mode:
            ids=("（ID "+"、".join(map(str,self.blood_ids))+"）") if self.blood_ids else ""
            parts=(["血祭"+ids+"：粉色未确认达标，绿色治疗已达标；点击色带查看达标前治疗"] if self.buff_segments
                   else ["未观测到血祭 Buff"])
            parts.append("受疗 HPS：蓝实线（左轴）" if self.rate_rows else "本场未采集到受到治疗事件")
            self.overlay_note.setText(" · ".join(parts))
        elif keys:
            missing=["Boss血量" if key=="hp" else "Boss真气" for key in keys
                     if not any(not row.get("gap") for row in self.boss_curves.get(key,[]))]
            labels=(["DPS（左轴）"]
                    if self.dps_chart.has_estimated_dps else [rate_label+" 绿实线（左轴）"])
            if "hp" in keys:labels.append("Boss血量 红实线（右轴）")
            if "qi" in keys:labels.append("Boss真气 蓝虚线（右轴）")
            if self.rate=='hps' and not self.rate_rows:missing.append('治疗时间数据')
            self.overlay_note.setText(" · ".join(labels)+("；未保存："+"、".join(missing) if missing else ""))
        else:self.overlay_note.setText("")
        self.overlay_note.setVisible(bool(keys) or self.blood_mode)
        if self.blood_mode:
            description = 'HPS 为已采治疗，不等于有效治疗；也可从角色菜单进入全队血祭，查看治疗明细。'
        elif self.dps_chart.has_estimated_dps:
            description = 'DPS 实线为仅含已采伤害的分段；琥珀色虚线为含结算估算的分段。'
        else:
            description = 'DPS/HPS 为已采事件的分段值；HPS 不等于有效治疗。'
        self.dps_chart.setAccessibleDescription(description)
        self.range_changed()

    def select_range(self,start,end):
        self._stats_range=(float(start),float(end))
        if end>start:
            self.set_chart_selection(start,end)
        self.range_changed()

    def set_chart_selection(self,start,end):
        for chart in (self.dps_chart,self.hp_chart):
            chart.set_selection(start,end)

    def reset_chart_selection(self,time):
        default_interval=1000
        index=self.interval.findData(default_interval)
        if index>=0 and self.interval.currentData()!=default_interval:
            self.interval.setCurrentIndex(index)
        self.set_chart_selection(0,0)

    def select_extreme(self,index):
        key=self.extrema.currentData()
        if not key:return
        if key.startswith("hp_"):
            rows=[r for r in self.hp_rows if not r.get("gap")]
            if rows:
                hp_key=health_level_key(rows)
                row=(max if key=="hp_high" else min)(rows,key=lambda r:r[hp_key])
                self.select_range(max(0,row["elapsed_ms"]-500),min(self.duration,row["elapsed_ms"]+500))
        elif self.rate_rows:
            row=(max if key=="peak" else min)(self.rate_rows,key=lambda r:r[self.rate])
            self.select_range(row["start_ms"],row["end_ms"])
        self.extrema.blockSignals(True);self.extrema.setCurrentIndex(0);self.extrema.blockSignals(False)

    def sync_cursor(self,time):
        self.dps_chart.set_cursor(time);self.buff_chart.set_cursor(time);self.hp_chart.set_cursor(time)

    def range_changed(self):
        if self.member.currentData() == TEAM_BLOOD:
            return
        start,end=self._stats_range
        end=min(self.duration,end)
        self.dps_stats.setToolTip("")
        if start>=end:
            self.dps_stats.setText("请选择结束晚于开始的时间区间")
            self.hp_stats.setText("血量：—")
            return
        stats=interval_stats(self.rate_rows,self.hp_rows,start,end,rate=self.rate)
        span=f"{start/1000:.2f}s - {end/1000:.2f}s"
        rate_label='受疗HPS' if self.blood_mode else self.rate.upper()
        if self.blood_mode and not self.rate_rows:
            ids=(" · ID "+"、".join(map(str,self.blood_ids))) if self.blood_ids else ""
            observed="已观测到血祭"+ids if self.buff_segments else "未观测到血祭 Buff"
            self.dps_stats.setText(f"{span} · {observed} · 本场未采集到受到治疗事件")
            self.dps_stats.setToolTip("血祭 Buff 与受疗事件分别观测；没有治疗事件时不补造HPS或累计受疗。")
            if stats["hp_low"]:
                low,high=stats["hp_low"],stats["hp_high"]
                self.hp_stats.setText(f"区间血量 · 最低 {health_value_text(low)} · 最高 {health_value_text(high)}")
            else:self.hp_stats.setText(self.health.get("reason") or "所选区间没有此角色的血量采样（不视为0血）")
            return
        lines = []
        if self.rate == 'dps' and start == 0 and end >= self.duration-1:
            entity = self.member.currentData()
            member = self.packet_damage_members.get(entity)
            if member is not None:
                lines.append(f"全场平均DPS {member['dps']:,.1f} · 总伤害 {member['damage']:,.1f}")
                unlocated = self.timeline['members'].get(entity, {}).get('unlocated_settlements', ())
                if unlocated:
                    lines.append("未定位结算伤害 · " + " · ".join(
                        f"{row['name']} {row['damage']:,.2f}" for row in unlocated))
                unlocated_remainder = self.timeline['members'].get(entity, {}).get(
                    'unlocated_settlement_damage', 0)
                if unlocated_remainder:
                    lines.append(f"未定位结算余量 · {unlocated_remainder:,.2f}")
        if stats['average_'+self.rate] is None:
            lines.append("本场没有可用的队员"+('受到治疗' if self.blood_mode else '治疗' if self.rate=='hps' else '伤害')+"时间数据")
        else:
            peak,low=stats["peak"],stats["low"]
            average_label = "曲线平均DPS" if self.rate == 'dps' and self.packet_damage_members else f"平均{rate_label}"
            estimated = stats['estimated_settlement_damage']
            if estimated:
                average_label += '（含估算）'
            peaks = '分段峰值' if peak.get('settlement_windows') else '峰值'
            timing = f"{span} · {average_label} {stats['average_'+self.rate]:,.1f} · {peaks} {peak[self.rate]:,.1f}（{peak['start_ms']/1000:.1f}-{peak['end_ms']/1000:.1f}s） · 最低 {low[self.rate]:,.1f}（{low['start_ms']/1000:.1f}-{low['end_ms']/1000:.1f}s）"
            if estimated:
                lines.append(f"已入曲线的结算估算 {estimated:,.2f}")
            if self.blood_mode:
                timing += f" · 区间累计受疗 {stats['healing']:,.1f}"
                if self.buff_segments:
                    blood_amount=amount_in_segments(self.rate_rows,self.buff_segments,start,end)
                    timing += f" · 血祭内累计受疗 {blood_amount:,.1f}"
            lines.append(timing)
            if self.rate=='dps' and not self.blood_mode:
                entity=self.member.currentData()
                member_timeline=self.timeline.get('members',{}).get(entity,{})
                if not isinstance(member_timeline.get('skills'),list):
                    lines.append("本记录未保存逐技能明细")
                else:
                    skills=interval_skill_summary(self.rate_rows,start,end)
                    if skills["skills"]:
                        lines.append(
                            f"区间技能 · {len(skills['skills'])} 种 · 已采技能伤害 "
                            f"{skills['damage']:,.2f}")
                        duration_seconds=(end-start)/1000
                        denominator=float(skills["damage"])
                        for skill in skills["skills"][:8]:
                            amount=float(skill["damage"])
                            detail=(
                                f"{skill['name']} · {amount:,.2f} · "
                                f"{amount/duration_seconds:,.1f} DPS")
                            detail+=(f" · {skill['hits']} 次命中" if skill["hits"] is not None
                                     else " · 命中次数未保存")
                            detail+=f" · {amount/denominator:.1%}"
                            lines.append(detail)
                        if len(skills["skills"])>8:
                            lines.append(f"另有 {len(skills['skills'])-8} 种技能")
                        count_note=("命中次数按已采事件时间统计；" if skills["hits_available"]
                                    else "命中次数未保存或无法按时间精确统计；")
                        lines.append("不含结算估算；"+count_note+"区间边缘伤害按相交时长折算。")
                    else:
                        lines.append("区间未观测到技能伤害")
            if self.dps_chart.overlays:
                status=self.dps_chart.boss_text_at(peak["elapsed_ms"])
                lines.append("峰值段中点对照："+status)
            self.dps_stats.setToolTip("区间跨分段边界时，边缘分段按相交时长折算；估算结算仅在其累计窗口内折算，不代表逐击时间。")
        self.dps_stats.setText("\n".join(lines))
        if stats["hp_low"]:
            low,high=stats["hp_low"],stats["hp_high"]
            self.hp_stats.setText(f"区间血量 · 最低 {health_value_text(low)}（{max(start,low['elapsed_ms'])/1000:.2f}s） · 最高 {health_value_text(high)}（{max(start,high['elapsed_ms'])/1000:.2f}s）")
            observation=health_observation_summary(self.hp_rows,start,end)
            if self.health.get('basis')=='packet_property_state':
                self.hp_stats.setText(self.hp_stats.text()+f"\n血量状态覆盖 {observation['observed_ms']/1000:.2f}s / {(end-start)/1000:.2f}s")
            else:
                self.hp_stats.setText(self.hp_stats.text()+f"\n有效采样 {observation['sample_count']} · 读取失败 {observation['gap_count']} · 曲线断点 {observation['line_break_count']} · 单角色最大间隔 {observation['max_interval_ms']/1000:.2f}s · 连续观测 {observation['observed_ms']/1000:.2f}s / {(end-start)/1000:.2f}s")
        else:self.hp_stats.setText(self.health.get("reason") or "所选区间没有此角色的血量采样（不视为0血）")

    def stop_worker(self):
        if self.worker and self.worker.isRunning():
            self.worker.requestInterruption()
            return self.worker.wait(2000)
        return True

    def closeEvent(self,event):
        if self.stop_worker():event.accept()
        else:event.ignore()
