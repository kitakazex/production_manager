from datetime import date
from history_tooltip_table import HistoryTooltipTable
from PySide6.QtCore import Qt, QDate
from PySide6.QtWidgets import (QDialog,QVBoxLayout,QHBoxLayout,QLabel,QLineEdit,QComboBox,QSpinBox,QDateEdit,QPushButton,QTableWidget,QTableWidgetItem,QAbstractItemView,QHeaderView,QMessageBox,QCheckBox,QInputDialog)
from procurement_requirements import search_requirements, load_standard_lead_times, requirement_delivery_deadline
from working_calendar import WorkingCalendar
from bulk_procurement_candidates import minimum_quantity, save_minimum, evaluate, list_drafts, save_draft, load_draft, rename_draft, delete_draft, unavailable_requirements, selectable_requirement, candidate_part_numbers
import sqlite3
from bulk_procurement_orders import preview_registration, register_bulk_order, list_bulk_orders, order_details, preview_cancellation, cancel_bulk_order, list_cancelled_orders, cancellation_details


from bulk_procurement_orders import edit_snapshot, preview_edit, edit_bulk_order, list_edits, released_requirement_history, release_history_text


class DraftDialog(QDialog):
    confirm_discard = None
    def reject(self):
        if self.confirm_discard is None or self.confirm_discard(): super().reject()
    def closeEvent(self, event):
        if self.confirm_discard is None or self.confirm_discard():
            self.done(QDialog.Rejected); event.accept()
        else: event.ignore()


def show_candidates(parent, conn):
    dlg=DraftDialog(parent); dlg.setWindowTitle('まとめ手配候補の選択'); dlg.resize(1100,650)
    root=QVBoxLayout(dlg)
    note=QLabel('部品表の通常必要数量を比較します。追加手配の数量・状態は集約せず、別経路として保持します。残所要量・設備能力・引当は未計算です。検討案の保存と正式なまとめ手配計画の登録は別操作です。発注・製作指示・引当は未接続です。計画解除履歴は参考情報です（マウスを合わせると詳細を表示）。'); note.setWordWrap(True); root.addWidget(note)
    drafts=QComboBox(); draft_name=QLineEdit(); draft_name.setPlaceholderText('検討案名')
    read=QPushButton('読込'); new=QPushButton('新規保存'); update=QPushButton('上書き保存'); update.setEnabled(False)
    rename=QPushButton('名称変更'); remove=QPushButton('削除')
    bar=QHBoxLayout(); bar.addWidget(QLabel('保存済み検討案')); bar.addWidget(drafts,1); bar.addWidget(read); bar.addWidget(rename); bar.addWidget(remove); root.addLayout(bar)
    bar=QHBoxLayout(); bar.addWidget(draft_name,1); bar.addWidget(new); bar.addWidget(update); root.addLayout(bar)
    all_rows=search_requirements(conn)
    blocked=unavailable_requirements(conn)
    search=QLineEdit(); search.setPlaceholderText('品番の部分一致'); combo=QComboBox()
    candidate_only=QCheckBox('候補品番のみ'); candidate_only.setChecked(True)
    candidate_only.setToolTip('未手配・選択可能で、同一図番・材質の要求が複数製番にある品番。最小個数・日程等の正式登録条件は選択後に判定します。')
    part_count=QLabel()
    bar=QHBoxLayout(); bar.addWidget(QLabel('品番検索')); bar.addWidget(search); bar.addWidget(combo,1); bar.addWidget(candidate_only); bar.addWidget(part_count); root.addLayout(bar)
    bar=QHBoxLayout(); minimum=QSpinBox(); minimum.setRange(0,2147483647); minimum.setSpecialValueText('未設定'); save=QPushButton('最小個数を保存'); standard=QLabel(); bar.addWidget(QLabel('最小まとめ手配個数')); bar.addWidget(minimum); bar.addWidget(save); bar.addWidget(standard,1); root.addLayout(bar)
    table=HistoryTooltipTable(0,9,history_column=8); table.setHorizontalHeaderLabels(['選択','製番','組立工程','必要数量','部品集結日','納品期限','通常手配の進行工程数','選択可否・手配先','計画解除履歴']); table.setEditTriggers(QAbstractItemView.NoEditTriggers); table.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive); root.addWidget(table,1)
    bar=QHBoxLayout(); select=QPushButton('全件選択'); clear=QPushButton('全選択解除'); bar.addWidget(select); bar.addWidget(clear); bar.addStretch(); root.addLayout(bar)
    bar=QHBoxLayout(); start=QDateEdit(QDate.currentDate()); start.setCalendarPopup(True); start.setDisplayFormat('yyyy/MM/dd'); duration=QSpinBox(); duration.setRange(0,36500); duration.setSpecialValueText('未確認'); bar.addWidget(QLabel('生産可能開始日')); bar.addWidget(start); bar.addWidget(QLabel('選択数量の必要稼働日数')); bar.addWidget(duration); root.addLayout(bar)
    conditions=QLabel(); conditions.setWordWrap(True); root.addWidget(conditions)
    result=QLabel(); result.setWordWrap(True); result.setStyleSheet('font-weight:bold; font-size:15px;'); root.addWidget(result)
    history=QLabel(); history.setWordWrap(True); root.addWidget(history)
    actions=QHBoxLayout(); register=QPushButton('まとめ手配を正式登録'); actions.addWidget(register); actions.addStretch(); close=QPushButton('閉じる'); close.clicked.connect(dlg.reject); actions.addWidget(close); root.addLayout(actions)
    active_id=None; active_part=None; restoring=False; baseline=None
    def fingerprint():
        return (combo.currentText(),tuple(r[0] for r,c in zip(rows,checks) if c.isEnabled() and c.isChecked()),start.date().toString('yyyy-MM-dd'),duration.value(),draft_name.text())
    def confirm_discard():
        if baseline is None or fingerprint()==baseline: return True
        return QMessageBox.question(dlg,'未保存の検討内容','未保存の変更を破棄しますか？',QMessageBox.Yes|QMessageBox.No,QMessageBox.No)==QMessageBox.Yes
    dlg.confirm_discard=confirm_discard
    rows=[]; checks=[]
    def calculate(*_):
        register.setEnabled(False)
        chosen=[r for r,c in zip(rows,checks) if c.isEnabled() and c.isChecked()]
        if not combo.currentText():
            conditions.clear()
            result.setText('候補品番がありません。「候補品番のみ」を解除するか、検索条件を確認してください。' if candidate_only.isChecked() else '検索条件に該当する品番がありません。')
            return
        if not chosen: conditions.clear(); result.setText('対象部品を選択してください。' if any(c.isEnabled() for c in checks) else '選択可能な部品がありません。手配先・選択不可理由を確認してください。'); return
        try:
            q,d,a,s,state=evaluate(chosen, minimum_quantity(conn,combo.currentText()), start.date().toPython(), duration.value() or None, WorkingCalendar.load(conn))
            m=minimum_quantity(conn,combo.currentText()); n=duration.value()
            qc='未設定' if m is None else ('成立' if q>=m else '数量不足')
            dc='未確認' if a is None or not n else ('成立' if a>=n else '日数不足')
            conditions.setText(f'数量条件：{q} / {m if m is not None else "—"}個（{qc}）   日程条件：{a if a is not None else "—"} / {n or "—"}日（{dc}）')
            result.setText(f'選択数量：{q}個 ／ 最早納品期限：{d or "未設定"} ／ 確保可能稼働日数：{a if a is not None else "—"} ／ 必要着手日：{s or "—"}\n{state}')
            if state.startswith('まとめ手配候補'):
                try:
                    preview_registration(conn,chosen,start.date().toPython(),n,draft_name.text())
                    register.setEnabled(True)
                except (ValueError,sqlite3.Error) as e:
                    result.setText(result.text().rsplit('\n',1)[0]+'\n登録不可：'+str(e))
        except (ValueError,sqlite3.Error) as e: conditions.clear(); result.setText(str(e))
    def changed(*_):
        if not restoring: duration.setValue(0)
        calculate()
    def load(*_):
        nonlocal active_id,active_part
        part=combo.currentText()
        if not restoring and active_part is not None and part!=active_part:
            active_id=None; active_part=None; update.setEnabled(False); history.clear(); draft_name.clear()
        rows[:]=[r for r in all_rows if r[5]==part] if part else []
        checks.clear(); table.setRowCount(0); table.setRowCount(len(rows))
        minimum.setEnabled(bool(part)); save.setEnabled(bool(part)); new.setEnabled(bool(part))
        select.setEnabled(bool(part)); clear.setEnabled(bool(part))
        if not part:
            minimum.setValue(0); standard.setText('標準合計LT：—'); changed(); return
        cal=WorkingCalendar.load(conn)
        minimum.setValue(minimum_quantity(conn,part) or 0); lt,state=load_standard_lead_times(conn,[part])[part]; standard.setText(f'標準合計LT：{lt if lt is not None else "—"}日（{state}）')
        releases=released_requirement_history(conn, [(r[0],r[2],r[4],r[5]) for r in rows])
        for i,r in enumerate(rows):
            c=QCheckBox(); checks.append(c); table.setCellWidget(i,0,c); c.setEnabled(selectable_requirement(r,blocked)); c.toggled.connect(changed)
            for j,v in enumerate([r[2],r[4],r[7],r[10],requirement_delivery_deadline(r[10],cal),r[14],blocked.get(r[0], '必要数量が不正' if type(r[7]) is not int or r[7]<=0 else '個別手配進行済み・完了・保留' if not c.isEnabled() else '選択可能')],1): table.setItem(i,j,QTableWidgetItem(str(v if v is not None else '—')))
            records=releases.get((r[0],r[2],r[4],r[5]),[])
            item=QTableWidgetItem(f'{len(records)}件（参考）' if records else '—'); item.setToolTip(release_history_text(records)); table.setItem(i,8,item)
        table.resizeColumnsToContents(); changed()
    def filter_parts(*_, refresh=False):
        previous=combo.currentText()
        numbers=candidate_part_numbers(all_rows,blocked,search.text(),candidates_only=candidate_only.isChecked())
        combo.blockSignals(True)
        combo.clear(); combo.addItems(numbers)
        if previous in numbers: combo.setCurrentText(previous)
        combo.blockSignals(False)
        part_count.setText(f'{len(numbers)}品番')
        if refresh or combo.currentText()!=previous or not previous:
            load()
        else:
            calculate()
    def save_setting():
        try: save_minimum(conn,combo.currentText(),minimum.value()); calculate(); QMessageBox.information(dlg,'保存','最小まとめ手配個数を保存しました。')
        except (ValueError,sqlite3.Error) as e: QMessageBox.warning(dlg,'保存不可',str(e))
    def refresh_drafts(target=None):
        drafts.clear()
        for did,name,part,updated in list_drafts(conn):
            drafts.addItem(f'{name} / {part} / {updated}',did)
        if target is not None: drafts.setCurrentIndex(drafts.findData(target))
    def draft_buttons(*_):
        enabled=drafts.currentData() is not None
        for button in (read,rename,remove): button.setEnabled(enabled)
    drafts.currentIndexChanged.connect(draft_buttons)
    def rename_selected():
        nonlocal baseline
        did=drafts.currentData()
        if did is None: return
        try:
            old=next((r[1] for r in list_drafts(conn) if r[0]==did),None)
            if old is None: raise ValueError('検討案が見つかりません。')
            name,ok=QInputDialog.getText(dlg,'検討案の名称変更','新しい検討案名：',QLineEdit.Normal,old)
            if not ok: return
            if did==active_id and draft_name.text()!=old and draft_name.text()!=name.strip():
                if QMessageBox.question(dlg,'名称変更確認','編集中の検討案名も新しい名称に変更しますか？',QMessageBox.Yes|QMessageBox.No,QMessageBox.No)!=QMessageBox.Yes: return
            rename_draft(conn,did,name)
            if did==active_id:
                draft_name.setText(name.strip())
                if baseline is not None: baseline=(*baseline[:-1],name.strip())
            refresh_drafts(did)
        except (ValueError,sqlite3.Error) as e: QMessageBox.warning(dlg,'名称変更不可',str(e))
    def delete_selected():
        nonlocal active_id,active_part,baseline
        did=drafts.currentData()
        if did is None: return
        try:
            label=drafts.currentText()
            if QMessageBox.question(dlg,'検討案の削除確認',f'「{label}」を削除しますか？\n削除は取り消せません。正式な手配情報は変更されません。',QMessageBox.Yes|QMessageBox.No,QMessageBox.No)!=QMessageBox.Yes: return
            delete_draft(conn,did)
            if did==active_id:
                active_id=None; active_part=None; update.setEnabled(False)
                history.setText('保存済み検討案を削除しました。画面上の検討内容は残っています。必要なら新規保存してください。')
                baseline=(None,)  # retained working copy is unsaved
            refresh_drafts(); draft_buttons()
        except (ValueError,sqlite3.Error) as e: QMessageBox.warning(dlg,'削除不可',str(e))
    rename.clicked.connect(rename_selected); remove.clicked.connect(delete_selected)
    def persist(overwrite=False):
        nonlocal active_id,active_part,baseline
        try:
            chosen=[r for r,c in zip(rows,checks) if c.isEnabled() and c.isChecked()]
            if overwrite and active_id is None: return
            if overwrite and QMessageBox.question(dlg,'上書き確認','読込中の検討案を上書きしますか？',QMessageBox.Yes|QMessageBox.No,QMessageBox.No)!=QMessageBox.Yes: return
            active_id=save_draft(conn,draft_name.text(),chosen,start.date().toPython(),duration.value() or None,active_id if overwrite else None)
            active_part=combo.currentText(); update.setEnabled(True); refresh_drafts(active_id); baseline=fingerprint(); history.setText('検討案を保存しました（正式手配ではありません）。')
        except (ValueError,sqlite3.Error) as e: QMessageBox.warning(dlg,'保存不可',str(e))
    def restore():
        nonlocal active_id,active_part,restoring,baseline,all_rows,blocked
        did=drafts.currentData()
        if did is None or not confirm_discard(): return
        try:
            name,part,chosen,day,n,changed,quantity_changed,old=load_draft(conn,did)
            fresh=search_requirements(conn)
            if not any(r[5]==part for r in fresh): raise ValueError('保存した品番が現在の要求に存在しません。')
            restoring=True
            all_rows=fresh
            blocked=unavailable_requirements(conn)
            search.blockSignals(True); search.clear(); search.blockSignals(False)
            if part not in candidate_part_numbers(all_rows,blocked):
                candidate_only.blockSignals(True); candidate_only.setChecked(False); candidate_only.blockSignals(False)
            filter_parts(refresh=True)
            idx=combo.findText(part)
            if idx<0: raise ValueError('保存した品番が現在の要求に存在しません。')
            combo.setCurrentIndex(idx)
            ids={r[0] for r in chosen}
            excluded=[r for r,c in zip(rows,checks) if r[0] in ids and not c.isEnabled()]
            for r,c in zip(rows,checks): c.setChecked(c.isEnabled() and r[0] in ids)
            if excluded: n=None; quantity_changed=True; changed=True
            start.setDate(QDate(day.year,day.month,day.day)); duration.setValue(n or 0); draft_name.setText(name)
            active_id=did; active_part=part; update.setEnabled(True); baseline=fingerprint()
            history.setText('保存時判定：'+old['state']+' ／ 最新情報で再判定済み。'+(' 要求情報に変更あり。' if changed else '')+(' 対象・数量変更のため必要日数を再入力してください。' if quantity_changed else '')+(' 正式登録済み・手配進行済みの対象は選択から除外しました。' if excluded else ''))
        except (ValueError,sqlite3.Error) as e: QMessageBox.warning(dlg,'読込不可',str(e))
        finally: restoring=False; calculate()
    def register_selected():
        nonlocal all_rows,blocked,baseline,active_id,active_part
        try:
            chosen=[r for r,c in zip(rows,checks) if c.isEnabled() and c.isChecked()]
            day=start.date().toPython(); n=duration.value(); name=draft_name.text()
            preview=preview_registration(conn,chosen,day,n,name)
            details='\n'.join(f'{r[1]} / {r[2]}：{r[3]}個（期限 {r[4]}）' for r in preview['demands'])
            warning='\n同一品番のMES製作指示：'+', '.join(r[1] for r in preview['mes']) if preview['mes'] else ''
            msg=(f"品番：{preview['part_no']} / {preview['quantity']}個\n着手：{preview['planned_start']} / 納品期限：{preview['planned_due']}\n"
                 f"必要稼働日数：{n}日\n\n{details}{warning}\n\n個別手配・設備能力・既存製作指示との重複を確認してください。"
                 "\n要求元は維持し、正式なまとめ手配計画を登録します。実発注・製作指示・引当は行いません。"
                 "\n登録後も計画取消が可能です。登録しますか？")
            if QMessageBox.question(dlg,'まとめ手配正式登録確認',msg,QMessageBox.Yes|QMessageBox.No,QMessageBox.No)!=QMessageBox.Yes: return
            number=register_bulk_order(conn,chosen,day,n,name,preview)
            QMessageBox.information(dlg,'正式登録完了',f'{number} を登録しました。まとめ手配登録一覧で確認できます。')
            all_rows=search_requirements(conn)
            blocked=unavailable_requirements(conn)
            filter_parts(refresh=True)
            active_id=None; active_part=None; update.setEnabled(False)
            draft_name.clear(); baseline=fingerprint()
            history.setText(f'正式登録済み：{number}（検討案とは独立）。登録済み部品は選択できません。')
        except (ValueError,sqlite3.Error) as e: QMessageBox.warning(dlg,'登録不可',str(e))
    register.clicked.connect(register_selected)
    new.clicked.connect(lambda: persist(False)); update.clicked.connect(lambda: persist(True)); read.clicked.connect(restore)
    combo.currentIndexChanged.connect(load); search.textChanged.connect(filter_parts); candidate_only.toggled.connect(filter_parts); save.clicked.connect(save_setting); start.dateChanged.connect(calculate); duration.valueChanged.connect(calculate)
    select.clicked.connect(lambda: [c.setChecked(True) for c in checks if c.isEnabled()]); clear.clicked.connect(lambda: [c.setChecked(False) for c in checks]); filter_parts(); refresh_drafts(); draft_buttons(); baseline=fingerprint(); dlg.exec()


def show_registered_orders(parent,conn):
    dlg=QDialog(parent); dlg.setWindowTitle('まとめ手配登録一覧'); dlg.resize(1100,650)
    root=QVBoxLayout(dlg)
    note=QLabel('正式登録済みの供給計画です。要求元は参考関連付けであり、完成部品の引当ではありません。計画取消は実発注の取消ではありません。工程別計画・実発注は未対応です。'); note.setWordWrap(True); root.addWidget(note)
    table=QTableWidget(0,8); table.setHorizontalHeaderLabels(['まとめ製番','品番','手配数量','計画着手','納品期限','必要日数','検討案名（参考）','登録日時']); root.addWidget(table,1)
    detail=QTableWidget(0,5); detail.setHorizontalHeaderLabels(['要求元製番','組立工程','登録時数量','登録時納品期限','現在情報']); root.addWidget(QLabel('要求元（引当ではありません）')); root.addWidget(detail,1)
    route=QTableWidget(0,5); route.setHorizontalHeaderLabels(['工程順','区分','加工内容','発注先','標準LT（参考）']); root.addWidget(QLabel('登録時の工程マスタ（参考・工程別計画未設定）')); root.addWidget(route,1)
    for t in (table,detail,route):
        t.setEditTriggers(QAbstractItemView.NoEditTriggers); t.setSelectionBehavior(QAbstractItemView.SelectRows); t.setSelectionMode(QAbstractItemView.SingleSelection); t.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
    orders=list_bulk_orders(conn)
    def fill(t,rows):
        t.setRowCount(len(rows))
        for i,r in enumerate(rows):
            for j,v in enumerate(r): t.setItem(i,j,QTableWidgetItem(str(v)))
        t.resizeColumnsToContents()
    def selected(*_):
        i=table.currentRow()
        if not 0<=i<len(orders): detail.setRowCount(0); route.setRowCount(0); return
        demands,master=order_details(conn,orders[i][0]); cal=WorkingCalendar.load(conn)
        fill(detail,[(r[0],r[1],r[2],r[3], '変更なし' if (r[2],orders[i][2],r[0],r[1],r[3])==(r[4],r[5],r[6],r[7],str(requirement_delivery_deadline(r[8],cal))) else '要求変更あり') for r in demands])
        fill(route,[r[:5] for r in master[2]])
    fill(table,[r[1:] for r in orders]); table.currentCellChanged.connect(selected)
    if orders: table.selectRow(0); selected()
    def cancel_selected():
        i=table.currentRow()
        if not 0<=i<len(orders): return
        try:
            oid=orders[i][0]
            preview=preview_cancellation(conn,oid)
            reason,ok=QInputDialog.getText(dlg,'計画取消理由','取消理由を入力してください。')
            if not ok: return
            if not reason.strip(): raise ValueError('取消理由を入力してください。')
            demands='\n'.join(f"{r['production_no']} / {r['assembly_process']}：{r['quantity']}個" for r in preview['demands'])
            restrictions=preview['remaining_restrictions']
            warning='\n'.join(f"{r['production_no']} / {r['assembly_process']}：{restrictions[str(r['part_id'])]}" for r in preview['demands'] if str(r['part_id']) in restrictions)
            msg=f"{orders[i][1]} の計画を取り消します。\n{demands}\n要求元・個別手配・実績は変更しません。実発注の取消ではありません。"
            if warning: msg+='\n以下は独立した業務情報があるため候補へ復帰しません。\n'+warning
            if QMessageBox.question(dlg,'計画取消確認',msg,QMessageBox.Yes|QMessageBox.No,QMessageBox.No)!=QMessageBox.Yes: return
            cancel_bulk_order(conn,oid,reason,preview)
            table.blockSignals(True)
            orders[:]=list_bulk_orders(conn)
            fill(table,[r[1:] for r in orders])
            table.clearSelection(); table.setCurrentCell(-1,-1)
            table.blockSignals(False)
            if orders: table.selectRow(0)
            selected()
            QMessageBox.information(dlg,'計画取消完了','取消履歴を保存しました。制限のない要求は候補へ復帰しました。')
        except (ValueError,sqlite3.Error) as e:
            QMessageBox.warning(dlg,'計画取消不可',str(e))
    def show_history():
        history=QDialog(dlg); history.setWindowTitle('まとめ手配取消履歴'); history.resize(1150,550)
        layout=QVBoxLayout(history)
        ht=QTableWidget(0,10); ht.setHorizontalHeaderLabels(['まとめ製番','品番','数量','計画着手','納品期限','必要日数','検討案','登録日時','取消日時','理由'])
        hd=QTableWidget(0,5); hd.setHorizontalHeaderLabels(['要求元製番','組立工程','数量','納品期限','部品ID'])
        for t in (ht,hd):
            t.setEditTriggers(QAbstractItemView.NoEditTriggers); t.setSelectionBehavior(QAbstractItemView.SelectRows); t.setSelectionMode(QAbstractItemView.SingleSelection); layout.addWidget(t)
        records=list_cancelled_orders(conn)
        fill(ht,[r[1:] for r in records])
        def history_selected(*_):
            i=ht.currentRow()
            if not 0<=i<len(records): hd.setRowCount(0); return
            data=cancellation_details(conn,records[i][0])
            fill(hd,[(r['production_no'],r['assembly_process'],r['quantity'],r['delivery_deadline'],r['part_id']) for r in data['demands']])
        ht.currentCellChanged.connect(history_selected)
        if records: ht.selectRow(0); history_selected()
        done=QPushButton('閉じる'); done.clicked.connect(history.accept); layout.addWidget(done); history.exec()
    def edit_selected():
        i=table.currentRow()
        if not 0<=i<len(orders): return
        try:
            oid=orders[i][0]
            if show_edit_plan(dlg,conn,oid):
                table.blockSignals(True)
                orders[:]=list_bulk_orders(conn)
                fill(table,[r[1:] for r in orders])
                table.blockSignals(False)
                index=next((i for i,r in enumerate(orders) if r[0]==oid),-1)
                if index>=0: table.selectRow(index)
                else: table.clearSelection(); table.setCurrentCell(-1,-1)
                selected()
        except (ValueError,sqlite3.Error) as e: QMessageBox.warning(dlg,'編集不可',str(e))
    def show_edit_history():
        history=QDialog(dlg); history.setWindowTitle('まとめ手配編集履歴'); history.resize(1100,650)
        layout=QVBoxLayout(history)
        ht=QTableWidget(0,4); ht.setHorizontalHeaderLabels(['まとめ製番','編集日時','理由','履歴ID']); layout.addWidget(ht)
        hd=QTableWidget(0,6); hd.setHorizontalHeaderLabels(['区分','製番','組立工程','数量','納品期限','部品ID']); layout.addWidget(hd)
        summary=QLabel(); summary.setWordWrap(True); layout.addWidget(summary)
        for t in (ht,hd):
            t.setEditTriggers(QAbstractItemView.NoEditTriggers); t.setSelectionBehavior(QAbstractItemView.SelectRows); t.setSelectionMode(QAbstractItemView.SingleSelection)
        records=list_edits(conn); fill(ht,[(r[1],r[2],r[3],r[0]) for r in records])
        def update_history(*_):
            i=ht.currentRow()
            if not 0<=i<len(records): return
            import json
            snapshots=[json.loads(raw) for raw in records[i][4:6]]
            fill(hd,[(label,r['production_no'],r['assembly_process'],r['quantity'],r['delivery_deadline'],r['part_id']) for label,snap in zip(('変更前','変更後'),snapshots) for r in snap['demands']])
            summary.setText('\n'.join(f"{label}：{o['quantity']}個 / 着手 {o['planned_start']} / 納期 {o['planned_due']} / {o['duration']}日" for label,o in zip(('変更前','変更後'),[s['order'] for s in snapshots])))
        ht.currentCellChanged.connect(update_history)
        if records: ht.selectRow(0); update_history()
        done=QPushButton('閉じる'); done.clicked.connect(history.accept); layout.addWidget(done); history.exec()
    buttons=QHBoxLayout()
    edit=QPushButton('構成編集'); edit.clicked.connect(edit_selected); buttons.addWidget(edit)
    edits=QPushButton('編集履歴'); edits.clicked.connect(show_edit_history); buttons.addWidget(edits)
    cancel=QPushButton('計画取消'); cancel.clicked.connect(cancel_selected); buttons.addWidget(cancel)
    history_btn=QPushButton('取消履歴'); history_btn.clicked.connect(show_history); buttons.addWidget(history_btn)
    close=QPushButton('閉じる'); close.clicked.connect(dlg.accept); buttons.addWidget(close); root.addLayout(buttons); dlg.exec()



def show_edit_plan(parent,conn,oid):
    original=edit_snapshot(conn,oid); order=original['order']
    old_ids={r['part_id'] for r in original['demands']}
    rows=[r for r in search_requirements(conn) if r[5]==order['part_no']]
    blocked=unavailable_requirements(conn,exclude_bulk_id=oid)
    dlg=QDialog(parent); dlg.setWindowTitle('まとめ手配構成編集：'+order['order_no']); dlg.resize(1050,600)
    root=QVBoxLayout(dlg)
    note=QLabel(f"品番：{order['part_no']} ／ 現計画：{order['quantity']}個 ／ 必要日数：{order['duration']}日。確定まで元計画は維持します。追加手配は集約せず別経路として保持します。実発注・実績は変更しません。計画解除履歴は参考情報です（マウスを合わせると詳細を表示）。"); note.setWordWrap(True); root.addWidget(note)
    table=HistoryTooltipTable(len(rows),8,history_column=7); table.setHorizontalHeaderLabels(['選択','製番','組立工程','必要数量','集結日','旧構成','選択可否','計画解除履歴']); table.setEditTriggers(QAbstractItemView.NoEditTriggers); root.addWidget(table)
    checks=[]
    releases=released_requirement_history(conn, [(r[0],r[2],r[4],r[5]) for r in rows])
    for i,r in enumerate(rows):
        c=QCheckBox(); checks.append(c); table.setCellWidget(i,0,c)
        allowed=r[0] not in blocked and not r[14] and r[11] not in ('完了','保留')
        c.setEnabled(allowed); c.setChecked(allowed and r[0] in old_ids)
        for j,v in enumerate((r[2],r[4],r[7],r[10],'登録済み' if r[0] in old_ids else '—',blocked.get(r[0],'選択可能' if allowed else '進行済み・完了・保留')),1): table.setItem(i,j,QTableWidgetItem(str(v or '—')))
        records=releases.get((r[0],r[2],r[4],r[5]),[])
        item=QTableWidgetItem(f'{len(records)}件（参考）' if records else '—'); item.setToolTip(release_history_text(records)); table.setItem(i,7,item)
    table.resizeColumnsToContents()
    bar=QHBoxLayout(); day=date.fromisoformat(order['earliest_start']); start=QDateEdit(QDate(day.year,day.month,day.day)); start.setCalendarPopup(True); start.setDisplayFormat('yyyy/MM/dd'); duration=QSpinBox(); duration.setRange(0,36500); duration.setSpecialValueText('未確認'); bar.addWidget(QLabel('生産可能開始日')); bar.addWidget(start); bar.addWidget(QLabel('必要稼働日数（再入力）')); bar.addWidget(duration); root.addLayout(bar)
    result=QLabel(); result.setWordWrap(True); root.addWidget(result)
    reason=QLineEdit(); reason.setPlaceholderText('編集理由（必須）'); root.addWidget(reason)
    bar=QHBoxLayout(); commit=QPushButton('編集確定'); close=QPushButton('中止'); bar.addWidget(commit); bar.addWidget(close); root.addLayout(bar); close.clicked.connect(dlg.reject)
    def chosen(): return [r for r,c in zip(rows,checks) if c.isEnabled() and c.isChecked()]
    def calculate(*_):
        commit.setEnabled(False)
        try:
            selected=chosen()
            if not selected: raise ValueError('要求を選択してください。全件解除の場合は計画取消を利用してください。')
            q,d,a,s,state=evaluate(selected,minimum_quantity(conn,order['part_no']),start.date().toPython(),duration.value() or None,WorkingCalendar.load(conn))
            result.setText(f'変更後：{q}個 ／ 納品期限：{d} ／ 確保可能日数：{a} ／ 着手：{s}\n{state}')
            if duration.value():
                preview_edit(conn,oid,selected,start.date().toPython(),duration.value(),original)
                commit.setEnabled(bool(reason.text().strip()))
        except (ValueError,sqlite3.Error) as e: result.setText(result.text().split('\n')[0]+'\n'+str(e))
    def changed(*_): duration.setValue(0); calculate()
    for c in checks: c.toggled.connect(changed)
    start.dateChanged.connect(calculate); duration.valueChanged.connect(calculate); reason.textChanged.connect(calculate)
    def save():
        try:
            selected=chosen(); day=start.date().toPython(); n=duration.value(); why=reason.text()
            preview=preview_edit(conn,oid,selected,day,n,original); plan=preview['plan']
            removed=old_ids-{r[0] for r in selected}; added={r[0] for r in selected}-old_ids
            msg=f"{order['order_no']}：{order['quantity']} → {plan['quantity']}個\n着手 {plan['planned_start']} / 納期 {plan['planned_due']} / {n}日\n追加 {len(added)}件 / 除外 {len(removed)}件\n"
            msg+='\n'.join(f'{r[1]} / {r[2]}：{r[3]}個' for r in plan['demands'])
            if plan['mes']: msg+='\n同一品番のMES製作指示（関連未確定）：'+', '.join(r[1] for r in plan['mes'])
            msg+='\n除外した要求の独立した手配・実績は維持します。差し替え発注ではなく計画編集です。確定しますか？'
            if QMessageBox.question(dlg,'構成編集確認',msg,QMessageBox.Yes|QMessageBox.No,QMessageBox.No)!=QMessageBox.Yes: return
            edit_bulk_order(conn,oid,selected,day,n,why,preview); dlg.accept()
        except (ValueError,sqlite3.Error) as e: QMessageBox.warning(dlg,'編集不可',str(e)); calculate()
    commit.clicked.connect(save); calculate(); return dlg.exec()==QDialog.Accepted
