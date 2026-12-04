# SPDX-License-Identifier: GPL-3.0-or-later
"""Packet lifecycle display with explicit character selection and provenance."""
from yylogs.game_names import apply_label
from yylogs.packet_records import number, timestamp

BLOOD_SACRIFICE_ID = 1870156


def _blood_progress(state, row, at):
    """Confirm an in-lifetime heal for this exact recipient and application."""
    remaining = row.get('resourceChangeRemaining')
    qualified = row.get('resourceChangeSuccess')
    if (not state.get('buffInstanceHash')
            or state.get('rawStartTimestamp') != row.get('rawStartTimestamp')
            or state.get('sourceActorHash') != row.get('sourceActorHash')
            or row.get('resourceChangeResource') != -2
            or not number(remaining) or qualified is not (remaining == 0)
            or not state.get('_blood_started', at) <= at < state.get('_blood_expires', at)):
        return False
    if qualified:
        state.setdefault('_blood_qualified', at)
        state.setdefault('_blood_qualified_record', row.get('transportRecordOrdinal'))
    else:
        state.setdefault('_blood_pending', at)
    return True


def buff_tracks(snapshot, selected=None, *, include_members=False):
    origin, end = timestamp(snapshot['start']), timestamp(snapshot['end'])
    opened, tracks = {}, {}
    def close(key, stop, censored=False):
        state=opened.pop(key, None)
        if not state:return
        row,start=state
        if row.get('_blood_expires') is not None and row['_blood_expires'] < stop:
            stop, censored = row['_blood_expires'], True
        boss=row['targetActorHash'] in snapshot['boss_ids']
        channel='packet_boss' if boss else 'packet_self'
        buff=row['buffNo'];identity=(row['targetActorHash'],buff)
        track=tracks.setdefault(identity,{'key':':'.join(map(str,identity)), 'buff_no':buff,
            'channel':channel,'category':'boss_debuff' if boss else 'self_buff',
            'target_entity_id':row['targetActorHash'],'segments':[], 'name':None,
            'provenance':'LQ decoded packet lifecycle; attribution unverified'})
        segment={'start_ms':start-origin,'end_ms':max(start,stop)-origin,
            'observed_span_ms':max(0,stop-start),'mode':'packet_state','channel':channel,
            'source_entity_id':row.get('sourceActorHash'),'source_status':'reported',
            'left_censored':bool(row.get('initial')),'right_censored':censored,
            'close_reason':'capture_end_unverified' if censored else 'packet_lifecycle_change',
            'fields':{'level':row.get('level'),'charge_level':row.get('charge_level')},
            'instance_id':row.get('buffInstanceHash'),
            'change_kind':row.get('_display_change','applied'),
            'previous_source_entity_id':row.get('_previous_source'),
            'transport_record_ordinal':row.get('transportRecordOrdinal'),
            'raw_start_timestamp':row.get('rawStartTimestamp')}
        for source, dest in (('_blood_pending', 'healing_pending_ms'), ('_blood_qualified', 'healing_qualified_ms')):
            when = row.get(source)
            # A success can precede a removal/refresh at the same timestamp.
            # Retain the evidence for treatment details even without a green span.
            if when is not None and (when < stop or (source == '_blood_qualified' and start < stop == when)):
                segment[dest] = when - origin
        if '_blood_application' in row:
            segment.update(blood_application=row['_blood_application'],
                           blood_start_ms=row['_blood_started'] - origin,
                           blood_start_observed=row['_blood_start_observed'],
                           blood_start_record=row['_blood_start_record'])
            if 'healing_qualified_ms' in segment:
                segment['healing_qualified_record'] = row.get('_blood_qualified_record')
        track['segments'].append(segment)
    ordered = sorted(snapshot['buffs'],key=lambda item:(timestamp(item['observedAt']),item.get('transportRecordOrdinal') or 0))
    for sequence, row in enumerate(ordered):
        target=row['targetActorHash']
        at=timestamp(row['observedAt'])
        if not origin<=at<end:continue
        if row.get('kind') == 'invalidation':
            for opened_key in list(opened):
                if target is None or opened_key[0] == target:close(opened_key,at)
            continue
        if target not in snapshot['boss_ids'] and target!=selected and not include_members:continue
        key=(target,row.get('buffInstanceHash') or row['buffNo'])
        kind=row.get('kind')
        if kind in ('remove_candidate','remove','scope_lost','unavailable'):
            close(key,at);continue
        if kind not in ('snapshot','apply_candidate','update','field_patch'):continue
        change='applied';previous=None
        blood = row.get('buffNo') == BLOOD_SACRIFICE_ID
        before, begun = opened.get(key, (None, at))
        resource = blood and kind == 'field_patch' and (
            row.get('resourceChangeObserved') is True
            or ('resourceChangeObserved' not in row and type(row.get('resourceChangeSuccess')) is bool))
        if resource and not row.get('initial'):
            # Old records lack the explicit origin flag but did retain strict
            # resource evidence. Its timing cannot create or refresh a Buff.
            if before and before['buffNo'] == BLOOD_SACRIFICE_ID:
                _blood_progress(before, row, at)
            continue
        if (blood and kind == 'field_patch' and not row.get('initial')
                and (not before or before['buffNo'] != BLOOD_SACRIFICE_ID
                     or (at >= before.get('_blood_expires', end)
                         and row.get('rawStartTimestamp') == before.get('rawStartTimestamp')))):
            continue
        if key in opened:
            previous=before.get('sourceActorHash')
            if (kind != 'apply_candidate' and not row.get('sourceChanged')
                    and (before['buffNo'],before.get('sourceActorHash'),before.get('charge_level'),before.get('level'),before.get('rawStartTimestamp')) == (row['buffNo'],row.get('sourceActorHash'),row.get('charge_level'),row.get('level'),row.get('rawStartTimestamp'))):
                if blood and number(row.get('durationSeconds')):
                    before['_blood_expires'] = before['_blood_started'] + row['durationSeconds'] * 1000
                continue
            change='handoff' if previous != row.get('sourceActorHash') else 'refresh' if kind=='apply_candidate' or before.get('rawStartTimestamp')!=row.get('rawStartTimestamp') else 'state-update'
            close(key,at)
        state={**row,'_display_change':change,'_previous_source':previous}
        if blood:
            same_generation = (before and before['buffNo'] == BLOOD_SACRIFICE_ID and
                change == 'state-update' and at < before.get('_blood_expires', end))
            started = before.get('_blood_started', begun) if same_generation else at
            state['_blood_started'] = started
            state['_blood_application'] = sequence
            previous_clock = (before.get('rawStartTimestamp')
                              if before and before['buffNo'] == BLOOD_SACRIFICE_ID else None)
            clock = row.get('rawStartTimestamp')
            state['_blood_start_observed'] = (not row.get('initial') and
                (kind == 'apply_candidate' or
                 (kind in ('update', 'field_patch') and
                  number(previous_clock) and number(clock) and previous_clock != clock)))
            state['_blood_start_record'] = row.get('transportRecordOrdinal')
            if number(row.get('durationSeconds')):
                state['_blood_expires'] = started + row['durationSeconds'] * 1000
            if same_generation:
                for name in ('_blood_application', '_blood_start_observed', '_blood_start_record',
                             '_blood_pending', '_blood_qualified', '_blood_qualified_record'):
                    if name in before:
                        state[name] = before[name]
                if '_blood_expires' in before:
                    state.setdefault('_blood_expires', before['_blood_expires'])
            if row.get('initial'):
                # The saved record can seed an already-observed pre-pull Buff.
                _blood_progress(state, row, at)
        opened[key]=(state,at)
    for key in list(opened):close(key,end,True)
    result=[]
    for track in tracks.values():
        apply_label(track,'buff',track['buff_no']);result.append(track)
    return result


def prepare_packet_self(record,cancelled=lambda:False):
    from yylogs.observation_views import prepare_self_status
    timeline=record['buff_timeline'];snapshot=timeline['packet_snapshot']
    grouped={}
    for track in buff_tracks(snapshot,include_members=True):
        grouped.setdefault(track['target_entity_id'],[]).append(track)
    prepared={}
    for actor in [None]+[member['id'] for member in record['members']]:
        if cancelled():raise InterruptedError()
        view={**timeline,'own_entity_id':actor,'tracks':grouped.get(actor,[])}
        prepared[actor]=prepare_self_status({**record,'buff_timeline':view},cancelled)
    return {'actors':prepared}


def packet_self_page(record,palette,*,prepared=None):
    from yylogs.observation_preferences import own_actor, observation_members
    from PySide6.QtWidgets import QWidget,QVBoxLayout,QHBoxLayout,QLabel,QComboBox
    from yylogs.observation_views import ObservationPage
    prepared=prepared if prepared is not None else prepare_packet_self(record)
    host=QWidget();box=QVBoxLayout(host);box.setContentsMargins(0,10,0,0);box.setSpacing(8)
    row=QHBoxLayout();row.addWidget(QLabel('观测角色'))
    selector=QComboBox();selector.setAccessibleName('选择需要查看 Buff 的角色')
    selector.addItem('请选择观测角色',None)
    own = own_actor(record)
    for member in observation_members(record):
        selector.addItem(member['name'] + (' · 本人' if member['id'] == own else ''),member['id'])
    selector.setCurrentIndex(max(0, selector.findData(own)))
    row.addWidget(selector,1)
    box.addLayout(row)
    host.observation=None
    def change():
        filters = None
        if host.observation:
            filters = host.observation.filters_state()
            box.removeWidget(host.observation)
            host.observation.hide()
            host.observation.deleteLater()
        selected=selector.currentData();data=prepared['actors'][selected]
        copy={**record,'buff_timeline':data['report']}
        host.observation=ObservationPage(copy,palette,'self',prepared=data,
                                         preference_record=record,filters_state=filters)
        box.addWidget(host.observation,1)
    selector.currentIndexChanged.connect(change);change()
    host.actor_selector=selector
    return host


def packet_skill_dialog(report,member_id,metric,parent):
    from yylogs.detail_views import SkillDialog
    from PySide6.QtWidgets import QLabel,QFileDialog,QMessageBox
    if metric!='healing':
        dialog=SkillDialog(report,member_id,parent)
        for label in dialog.findChildren(QLabel):label.setText(label.text().replace('Lv.None · ',''))
        return dialog
    import csv
    adapted={**report,'members':[{**member,'damage':member['healing'],'dps':member['hps']} for member in report['members']],
             'skill_details':report['healing_skill_details']}
    class HealingDialog(SkillDialog):
        def export(self):
            file,_=QFileDialog.getSaveFileName(self,'导出治疗技能 CSV','healing_skills.csv','CSV (*.csv)')
            if not file:return
            try:
                with open(file,'w',encoding='utf-8-sig',newline='') as stream:
                    writer=csv.writer(stream);writer.writerow(['技能ID','名称','已归因治疗量','命中次数','HPS','统计口径'])
                    for row in self.detail['rows']:
                        writer.writerow([row['skill_id'],row.get('name'),row['damage'],row.get('hits'),
                            row['damage']/report['duration'],'已分类的采集记录；有效治疗/过量未知'])
            except OSError as exc:QMessageBox.warning(self,'导出失败',str(exc))
    dialog=HealingDialog(adapted,member_id,parent,metric='healing')
    dialog.setWindowTitle(dialog.windowTitle().replace('伤害','治疗'))
    for label in dialog.findChildren(QLabel):
        label.setText(label.text().replace('伤害','治疗').replace('DPS','HPS').replace('Lv.None · ',''))
    for index in range(dialog.table.columnCount()):
        item=dialog.table.horizontalHeaderItem(index)
        if item:item.setText(item.text().replace('伤害','治疗').replace('DPS','HPS'))
    return dialog
