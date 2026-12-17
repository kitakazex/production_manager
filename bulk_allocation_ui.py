"""Allocation dialog: explicit source, demand, quantity and guarded cancellation."""
from PySide6.QtWidgets import (QDialog,QVBoxLayout,QLabel,QTableWidget,QTableWidgetItem,
    QAbstractItemView,QHBoxLayout,QPushButton,QComboBox,QSpinBox,QMessageBox,QInputDialog,QHeaderView)
from PySide6.QtCore import Qt
from bulk_allocation import allocation_snapshot, register_allocation, cancel_allocation, AllocationError
import sqlite3
from datetime import date
from bulk_issue import issue_snapshot,register_issue,cancel_issue


def show_bulk_allocation_dialog(parent,conn,bulk_id,mode,selected_part=None):
    dlg=QDialog(parent); dlg.setWindowTitle('まとめ手配の引当・出庫管理'); dlg.resize(1040,760)
    root=QVBoxLayout(dlg)
    title=QLabel(); title.setWordWrap(True); root.addWidget(title)
    root.addWidget(QLabel('供給元：納品済み数量から引当'))
    source=QComboBox();root.addWidget(source)
    root.addWidget(QLabel('要求元：製番・組立工程'))
    demand=QComboBox();root.addWidget(demand)
    bar=QHBoxLayout();bar.addWidget(QLabel('今回の引当数量'));quantity=QSpinBox();quantity.setRange(1,999999999);bar.addWidget(quantity)
    add=QPushButton('引当を登録…');bar.addWidget(add);bar.addStretch();root.addLayout(bar)
    root.addWidget(QLabel('引当履歴（取消済みを含む）'))
    table=QTableWidget(0,8);table.setHorizontalHeaderLabels(['供給元製作指示','要求元製番','組立工程','引当数量','出庫済','登録日時','状態','取消理由'])
    table.setSelectionBehavior(QAbstractItemView.SelectRows);table.setSelectionMode(QAbstractItemView.SingleSelection);table.setEditTriggers(QAbstractItemView.NoEditTriggers)
    table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents);table.horizontalHeader().setStretchLastSection(True);root.addWidget(table)
    actions=QHBoxLayout();cancel=QPushButton('選択した引当を取消…');actions.addWidget(cancel)
    ship=QPushButton('選択した引当から出庫…');actions.addWidget(ship);actions.addStretch();root.addLayout(actions)
    root.addWidget(QLabel('出庫履歴（取消済みを含む）'))
    issue_table=QTableWidget(0,7)
    issue_table.setHorizontalHeaderLabels(['供給元製作指示','要求元製番','組立工程','出庫日','出庫数量','状態','取消理由'])
    issue_table.setSelectionBehavior(QAbstractItemView.SelectRows);issue_table.setSelectionMode(QAbstractItemView.SingleSelection);issue_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
    issue_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents);issue_table.horizontalHeader().setStretchLastSection(True);root.addWidget(issue_table)
    actions=QHBoxLayout();undo_issue=QPushButton('選択した出庫を取消…');actions.addWidget(undo_issue);actions.addStretch()
    close=QPushButton('閉じる');actions.addWidget(close);root.addLayout(actions)
    changed=False; snapshot=None
    def refresh():
        nonlocal snapshot
        snapshot=allocation_snapshot(conn,bulk_id)
        order,sources,demands=snapshot
        title.setText(f'{order[0]} / {order[1]} / まとめ手配 {order[2]}個\n引当と出庫は別々に記録します。出庫するには引当履歴を選択してください。')
        old_source=source.currentData(); old_demand=demand.currentData()
        if old_demand is None: old_demand=selected_part
        source.clear();demand.clear()
        for wid,no,planned,delivered,allocated in sources:
            source.addItem(f'{no}：納品 {delivered}個 / 引当済 {allocated}個 / 未引当 {delivered-allocated}個',wid)
        for pid,no,assembly,qty,current,allocated in demands:
            note='' if qty==current else f' （現在要求 {current}個・不一致）'
            demand.addItem(f'{no} / {assembly}：要求 {qty}個 / 引当済 {allocated}個 / 残 {qty-allocated}個'+note,pid)
        idx=source.findData(old_source);source.setCurrentIndex(max(0,idx))
        idx=demand.findData(old_demand);demand.setCurrentIndex(max(0,idx))
        rows=conn.execute("""SELECT a.id,w.work_order_no,d.production_no,d.assembly_process,a.quantity,a.created_at,a.cancelled_at,a.cancel_reason,
          (SELECT COALESCE(SUM(i.quantity),0) FROM bulk_allocation_issues i WHERE i.allocation_id=a.id AND i.cancelled_at IS NULL)
          FROM bulk_allocations a JOIN mes_work_orders w ON w.id=a.work_order_id
          JOIN bulk_procurement_demands d ON d.bulk_order_id=a.bulk_order_id AND d.part_id=a.part_id
          WHERE a.bulk_order_id=? ORDER BY a.id DESC""",(bulk_id,)).fetchall()
        table.setRowCount(len(rows))
        for i,r in enumerate(rows):
            vals=[r[1],r[2],r[3],r[4],r[8],r[5],'取消済 '+r[6] if r[6] else '有効',r[7] or '']
            for j,v in enumerate(vals):
                item=QTableWidgetItem(str(v)); item.setData(Qt.UserRole,r[0]);table.setItem(i,j,item)
        issue_rows=conn.execute('''SELECT i.id,w.work_order_no,d.production_no,d.assembly_process,i.issued_on,i.quantity,i.cancelled_at,i.cancel_reason
          FROM bulk_allocation_issues i JOIN bulk_allocations a ON a.id=i.allocation_id
          JOIN mes_work_orders w ON w.id=a.work_order_id
          JOIN bulk_procurement_demands d ON d.bulk_order_id=a.bulk_order_id AND d.part_id=a.part_id
          WHERE a.bulk_order_id=? ORDER BY i.id DESC''',(bulk_id,)).fetchall()
        issue_table.setRowCount(len(issue_rows))
        for i,r in enumerate(issue_rows):
            for j,v in enumerate([r[1],r[2],r[3],r[4],r[5],'取消済 '+r[6] if r[6] else '有効',r[7] or '']):
                item=QTableWidgetItem(str(v));item.setData(Qt.UserRole,r[0]);issue_table.setItem(i,j,item)
        add.setEnabled(bool(sources and demands))
    def submit():
        nonlocal changed
        wid=source.currentData();pid=demand.currentData()
        if wid is None or pid is None:return
        try:
            if QMessageBox.question(dlg,'引当の確認',f'{source.currentText()}\n→ {demand.currentText()}\n今回 {quantity.value()}個を引き当てますか？',QMessageBox.Yes|QMessageBox.No,QMessageBox.No)!=QMessageBox.Yes:return
            register_allocation(conn,bulk_id,wid,pid,quantity.value(),expected=snapshot)
        except (ValueError,sqlite3.Error) as exc:
            QMessageBox.warning(dlg,'引当できません',str(exc));refresh();return
        changed=True;refresh()
    def undo():
        nonlocal changed
        row=table.currentRow()
        if row<0: QMessageBox.information(dlg,'引当取消','引当履歴を選択してください。');return
        aid=table.item(row,0).data(Qt.UserRole)
        if not getattr(mode,'enabled',False): QMessageBox.warning(dlg,'引当取消','管理者モードが必要です。');return
        old=conn.execute('SELECT bulk_order_id,work_order_id,part_id,quantity,created_at FROM bulk_allocations WHERE id=? AND cancelled_at IS NULL',(aid,)).fetchone()
        if old is None: QMessageBox.warning(dlg,'引当取消','この引当は取消済みです。');return
        reason,ok=QInputDialog.getText(dlg,'引当取消','取消理由')
        if not ok:return
        try:
            if QMessageBox.question(dlg,'取消確認',f'引当 {old[3]}個を取り消しますか？履歴は保持します。',QMessageBox.Yes|QMessageBox.No,QMessageBox.No)!=QMessageBox.Yes:return
            cancel_allocation(conn,aid,expected=old,reason=reason,mode=mode)
        except (ValueError,sqlite3.Error) as exc:
            QMessageBox.warning(dlg,'取消できません',str(exc));refresh();return
        changed=True;refresh()
    def issue_selected():
        nonlocal changed
        row=table.currentRow()
        if row<0: QMessageBox.information(dlg,'出庫','出庫する引当履歴を選択してください。');return
        aid=table.item(row,0).data(Qt.UserRole)
        try:
            current=issue_snapshot(conn,aid)
            if current[5] is not None: raise AllocationError('取消済みの引当は出庫できません。')
            available=current[4]-current[6]
            if available<=0: raise AllocationError('この引当に未出庫数量はありません。')
            day,ok=QInputDialog.getText(dlg,'出庫日','出庫日（YYYY-MM-DD）',text=date.today().isoformat())
            if not ok:return
            qty,ok=QInputDialog.getInt(dlg,'出庫数量',f'未出庫 {available}個。今回の出庫数量',available,1,available)
            if not ok:return
            label=table.item(row,1).text()+' / '+table.item(row,2).text()
            if QMessageBox.question(dlg,'出庫の確認',f'{label} へ {day} に {qty}個を出庫しますか？',QMessageBox.Yes|QMessageBox.No,QMessageBox.No)!=QMessageBox.Yes:return
            register_issue(conn,aid,day,qty,expected=current)
        except (ValueError,sqlite3.Error) as exc:
            QMessageBox.warning(dlg,'出庫できません',str(exc));refresh();return
        changed=True;refresh()
    def undo_issue_selected():
        nonlocal changed
        row=issue_table.currentRow()
        if row<0: QMessageBox.information(dlg,'出庫取消','出庫履歴を選択してください。');return
        if not getattr(mode,'enabled',False): QMessageBox.warning(dlg,'出庫取消','管理者モードが必要です。');return
        iid=issue_table.item(row,0).data(Qt.UserRole)
        old=conn.execute('SELECT allocation_id,issued_on,quantity,created_at FROM bulk_allocation_issues WHERE id=? AND cancelled_at IS NULL',(iid,)).fetchone()
        if old is None: QMessageBox.warning(dlg,'出庫取消','この出庫は取消済みです。');return
        reason,ok=QInputDialog.getText(dlg,'出庫取消','取消理由')
        if not ok:return
        try:
            if QMessageBox.question(dlg,'取消確認',f'出庫 {old[2]}個を取り消しますか？履歴は保持します。',QMessageBox.Yes|QMessageBox.No,QMessageBox.No)!=QMessageBox.Yes:return
            cancel_issue(conn,iid,expected=old,reason=reason,mode=mode)
        except (ValueError,sqlite3.Error) as exc:
            QMessageBox.warning(dlg,'取消できません',str(exc));refresh();return
        changed=True;refresh()
    ship.clicked.connect(issue_selected);undo_issue.clicked.connect(undo_issue_selected)
    add.clicked.connect(submit);cancel.clicked.connect(undo);close.clicked.connect(dlg.accept)
    refresh();dlg.exec()
    return changed
