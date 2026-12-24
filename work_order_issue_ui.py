"""Explicit supply selection and preview before atomic issuance."""
import sqlite3
from PySide6.QtWidgets import (QDialog, QVBoxLayout, QFormLayout, QComboBox, QLabel,
    QLineEdit, QSpinBox, QPlainTextEdit, QDialogButtonBox, QMessageBox, QPushButton)
from work_order_issue import supply_choices, issue_from_supply, FULLY_ISSUED, issue_status, suggest_work_order_number
from work_order_sources import SourceError
from issue_recovery import repair_steps


def show_issue_dialog(parent, conn, selection, *, edit_step=None, add_step=None):
    dlg = QDialog(parent)
    dlg.setWindowTitle('手配から製作指示を発行')
    dlg.resize(700, 500)
    layout = QVBoxLayout(dlg)
    form = QFormLayout(); layout.addLayout(form)
    choices = supply_choices(conn, selection)
    combo = QComboBox()
    for i, (key, source, remaining, ops, error) in enumerate(choices):
        name = '追加手配' if key.kind.endswith('additional') else '通常手配'
        if source:
            name += f" / {source['quantity']}個 / 未指示 {remaining}個"
            if key.kind.endswith('additional'):
                name += f" / {source.get('reason','')} / {source.get('remarks','')}"
        if error: name += '（全数発行済み）' if error == FULLY_ISSUED else '（発行不可）'
        combo.addItem(f'{i+1}. {name}', i)
    form.addRow('手配経路', combo)
    repair = QComboBox(); form.addRow('修正対象工程', repair)
    edit = QPushButton('選択工程を編集'); form.addRow('', edit)
    add = QPushButton('手配工程を登録'); form.addRow('', add)
    number = QLineEdit(suggest_work_order_number(conn)); form.addRow('製作指示番号（変更可能）', number)
    quantity = QSpinBox(); quantity.setRange(1, 999999999); form.addRow('指示数量', quantity)
    notes = QPlainTextEdit(); notes.setMaximumHeight(85); form.addRow('備考', notes)
    preview = QPlainTextEdit(); preview.setReadOnly(True); layout.addWidget(preview, 1)
    buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
    issue = buttons.button(QDialogButtonBox.Ok); issue.setText('製作指示を発行'); issue.setAutoDefault(False)
    buttons.button(QDialogButtonBox.Cancel).setDefault(True)
    layout.addWidget(buttons)
    result = []
    def refresh(*_, keep_quantity=False):
        key, source, remaining, ops, error = choices[combo.currentIndex()]
        quantity.setRange(0 if error else remaining, 0 if error else remaining)
        quantity.setValue(0 if error else remaining)
        repair.clear()
        if error != FULLY_ISSUED:
            for pid, label in repair_steps(key, source, conn=conn): repair.addItem(label, pid)
        edit.setEnabled(bool(edit_step and repair.count() and repair.currentData() is not None))
        add.setEnabled(bool(add_step and key.kind == 'individual' and source is None and error == '対象の手配工程が存在しません。'))
        quantity.setEnabled(False)
        lines = []
        if source:
            lines += [f"製番：{source.get('production_no',source.get('order_no',''))}　組立工程：{source.get('assembly_process','まとめ手配')}",
                      f"品番：{source['part_no']}　手配数量：{source['quantity']}　指示済：{source['quantity']-remaining}　未指示：{remaining}"]
        if source and key.kind == 'bulk':
            lines.append(f"まとめ手配計画：{source.get('planned_start') or '未設定'} ～ {source.get('planned_due') or '未設定'}（工程別日程は未管理）")
        elif source and key.kind == 'bulk_additional':
            lines.append('追加まとめ手配の工程別日程管理は未対応です。通常まとめ手配の日程を流用しません。')
        elif source and key.kind.startswith('individual'):
            lines.append('全工程の計画納期が必要です。着手予定日は設定されている場合に引き継ぎます。')
        lines += [f'{seq}：{name} / {owner} {who} / {start or "未設定"} ～ {finish or "未設定"}' for seq,name,owner,who,start,finish,pid in ops]
        lines.append('判定：'+issue_status(source, remaining, error))
        if error and error != FULLY_ISSUED:
            lines.extend(label for _, label in repair_steps(key, source, conn=conn))
            if key.kind.startswith('bulk'):
                lines.append('まとめ手配工程は現段階では参照のみです。元の手配情報またはマスタを確認してください。')
            elif source:
                lines.append('修正対象工程を選択し「選択工程を編集」で元の手配情報を修正できます。')
        lines.append('指示数量は手配数量の全数です。部分加工・分納は実績で管理してください。')
        lines.append('加工実績や手配状態は発行だけでは更新しません。')
        preview.setPlainText('\n'.join(lines)); issue.setEnabled(not error and bool(number.text().strip()))
    def update_enabled():
        issue.setEnabled(not choices[combo.currentIndex()][4] and bool(number.text().strip()))
    def reload_after_repair():
        key = choices[combo.currentIndex()][0]
        index = repair.currentIndex()
        choices[:] = supply_choices(conn, selection)
        combo.blockSignals(True)
        combo.clear()
        for i, (k, source, remaining, ops, error) in enumerate(choices):
            name = '追加手配' if k.kind.endswith('additional') else '通常手配'
            if source:
                name += f" / {source['quantity']}個 / 未指示 {remaining}個"
                if k.kind.endswith('additional'):
                    name += f" / {source.get('reason','')} / {source.get('remarks','')}"
            combo.addItem(f'{i+1}. {name}' + ('（全数発行済み）' if error == FULLY_ISSUED else '（発行不可）' if error else ''), i)
        combo.setCurrentIndex(next((i for i, c in enumerate(choices) if c[0] == key), 0))
        combo.blockSignals(False)
        refresh(keep_quantity=True)
        if 0 <= index < repair.count(): repair.setCurrentIndex(index)
    def edit_selected():
        pid = repair.currentData()
        if edit_step and pid is not None:
            edit_step(choices[combo.currentIndex()][0], pid, dlg)
            reload_after_repair()
    def add_selected():
        if add_step and add.isEnabled():
            add_step(choices[combo.currentIndex()][0], dlg)
            reload_after_repair()
    edit.clicked.connect(edit_selected); add.clicked.connect(add_selected)
    repair.currentIndexChanged.connect(lambda: edit.setEnabled(bool(edit_step and repair.currentData() is not None)))
    def submit():
        key, source, _, _, error = choices[combo.currentIndex()]
        if error: return
        try:
            oid = issue_from_supply(conn,key,source,number.text(),quantity.value(),notes.toPlainText())
        except (SourceError,sqlite3.Error) as exc:
            QMessageBox.warning(dlg,'発行できません',str(exc)); return
        result.append(oid); dlg.accept()
    combo.currentIndexChanged.connect(refresh); number.textChanged.connect(update_enabled)
    buttons.accepted.connect(submit); buttons.rejected.connect(dlg.reject)
    refresh(); dlg.exec()
    return result[0] if result else None
