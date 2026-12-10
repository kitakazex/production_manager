"""Small registration dialog; target is fixed by the caller."""
from PySide6.QtWidgets import (QDialog, QFormLayout, QLabel, QSpinBox, QComboBox,
                               QTextEdit, QListWidget, QListWidgetItem, QDialogButtonBox,
                               QMessageBox)
from PySide6.QtCore import Qt
from additional_procurement import REASONS, register_additional_procurement
import sqlite3
from bulk_additional_procurement import register_bulk_addition


class AdditionalProcurementDialog(QDialog):
    def __init__(self, db, part, steps, parent=None, *, bulk_expected=None):
        super().__init__(parent)
        self.db = db
        self.part_id = part['id']
        self.bulk_expected = bulk_expected
        self.setWindowTitle('追加手配登録')
        form = QFormLayout(self)
        target = QLabel(f"{part['production_no']} / {part['assembly_process']}\n{part['part_no']}  {part['part_name']}\n{'当初まとめ手配数量' if bulk_expected else '必要数量'}：{part['quantity']} 個")
        target.setTextFormat(Qt.PlainText)
        form.addRow('対象部品', target)
        self.quantity = QSpinBox(); self.quantity.setRange(1, 2147483647)
        form.addRow('追加数量', self.quantity)
        self.reason = QComboBox(); self.reason.addItem(''); self.reason.addItems(list(REASONS))
        form.addRow('理由（必須）', self.reason)
        people = db.master_values('person')
        self.proposer = QComboBox(); self.approver = QComboBox()
        for combo in (self.proposer, self.approver):
            combo.setEditable(True); combo.setInsertPolicy(QComboBox.NoInsert)
            combo.addItem(''); combo.addItems(people); combo.setCurrentIndex(0)
        form.addRow('起案者（必須）', self.proposer)
        form.addRow('承認者（必須）', self.approver)
        self.remarks = QTextEdit(); self.remarks.setMaximumHeight(100)
        form.addRow('備考（任意）', self.remarks)
        self.steps = QListWidget()
        for step in steps:
            item = QListWidgetItem(f"{step['process_order']} / {step['procurement_type']} / {step['processing_details']} / {step['vendor']}")
            item.setData(Qt.UserRole, step['id']); item.setCheckState(Qt.Checked)
            self.steps.addItem(item)
        self.steps.setMaximumHeight(120)
        form.addRow('複製元工程', self.steps)
        hint = QLabel('工程定義のみを複製します。発注状態・日程・実績は引き継ぎません。')
        hint.setWordWrap(True); form.addRow(hint)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText('登録')
        buttons.accepted.connect(self.save); buttons.rejected.connect(self.reject); form.addRow(buttons)

    def save(self):
        ids = [self.steps.item(i).data(Qt.UserRole) for i in range(self.steps.count())
               if self.steps.item(i).checkState() == Qt.Checked]
        try:
            register = register_additional_procurement if self.bulk_expected is None else register_bulk_addition
            target = {'part_id':self.part_id} if self.bulk_expected is None else {'bulk_order_id':self.part_id,'expected':self.bulk_expected}
            self.route_id = register(self.db.conn, **target,
                quantity=self.quantity.value(), reason=self.reason.currentText(),
                proposer=self.proposer.currentText(), approver=self.approver.currentText(),
                remarks=self.remarks.toPlainText(), source_step_ids=ids)
        except (ValueError, RuntimeError, sqlite3.Error) as exc:
            QMessageBox.warning(self, '追加手配登録', str(exc)); return
        self.accept()
