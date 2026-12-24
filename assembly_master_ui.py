"""機種別組立工程マスタのGUI（初期段階はマスタ保守のみ）。"""
from __future__ import annotations
from tabular_entry_ui import TabularEntryEditor

import sqlite3
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QFormLayout, QLabel, QLineEdit,
    QSpinBox, QTextEdit, QDialog, QDialogButtonBox, QMessageBox,
    QTableWidget, QTableWidgetItem, QPushButton, QHeaderView, QComboBox, QFileDialog,
)
from assembly_master_store import (
    list_assembly_masters, save_assembly_master, delete_assembly_master,
    format_assembly_master_id, save_schedule_batch, ASSEMBLY_KINDS, save_assembly_supply,
)


from assembly_master_import import HEADERS, KEYS, parse_rows, read_import_file, register_rows


class AssemblyMasterDialog(QDialog):
    def __init__(self, row=None, parent=None):
        super().__init__(parent)
        self.setWindowTitle('組立工程マスタ' + ('編集' if row else '追加'))
        form = QFormLayout(self)
        if row is not None:
            form.addRow('工程ID（自動採番）', QLabel(format_assembly_master_id(row['id'])))
        self.series = QLineEdit()
        self.series.setPlaceholderText('例：MODEL-A')
        self.order = QSpinBox()
        self.order.setRange(0, 99990)
        self.order.setSingleStep(10)
        self.order.setValue(10)
        self.name = QLineEdit()
        self.name.setPlaceholderText('例：基礎組立')
        self.lead = QSpinBox()
        self.lead.setRange(0, 3650)
        self.lead.setSuffix(' 日')
        self.lead.setReadOnly(False)
        self.lead.setButtonSymbols(QSpinBox.UpDownArrows)
        self.lead.setSingleStep(1)
        self.lead.setMinimumHeight(34)
        self.schedule_fields = {}
        for key in ('collection_gap_days', 'issue_lead_days', 'assembly_gap_days'):
            spin = QSpinBox()
            spin.setRange(-1, 3650)
            spin.setSpecialValueText('未設定')
            spin.setSuffix(' 日')
            spin.setReadOnly(False)
            spin.setButtonSymbols(QSpinBox.UpDownArrows)
            spin.setSingleStep(1)
            spin.setMinimumHeight(34)
            spin.setValue(-1)
            self.schedule_fields[key] = spin
        self.notes = QTextEdit()
        self.notes.setMaximumHeight(75)
        for label, w in (
            ('機種', self.series),
            ('標準工程順', self.order), ('工程名', self.name),
            ('標準組立LT', self.lead),
            ('部品集結→出庫開始', self.schedule_fields['collection_gap_days']),
            ('部品出庫作業LT', self.schedule_fields['issue_lead_days']),
            ('出庫完了→組立開始', self.schedule_fields['assembly_gap_days']),
            ('備考', self.notes),
        ):
            form.addRow(label, w)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)
        if row is not None:
            self.series.setText(row['series'])
            self.order.setValue(row['process_order'])
            self.name.setText(row['process_name'])
            self.lead.setValue(row['lead_time_days'])
            self.notes.setPlainText(row['notes'])
            for key, spin in self.schedule_fields.items():
                spin.setValue(-1 if row[key] is None else row[key])

    def accept(self):
        if not self.series.text().strip() or not self.name.text().strip():
            QMessageBox.warning(self, '必須項目', '機種と工程名を入力してください。')
            return
        super().accept()

    def data(self):
        return dict(series=self.series.text(),
                    process_order=self.order.value(), process_name=self.name.text(),
                    lead_time_days=self.lead.value(), notes=self.notes.toPlainText(),
                    **{k: None if w.value() == -1 else w.value() for k, w in self.schedule_fields.items()})


class AssemblyMastersWidget(QWidget):
    def __init__(self, db, on_change, parent=None):
        super().__init__(parent)
        self.db, self.on_change = db, on_change
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel('機種ごとに組立工程と標準リードタイムを登録します。日程設定はこの画面で編集でき、試算・確定時にも未登録分を登録できます。'))
        buttons = QHBoxLayout()
        add = QPushButton('組立工程を追加')
        edit = QPushButton('編集')
        delete = QPushButton('削除')
        batch = QPushButton('日程設定の一括編集')
        supply = QPushButton('組立区分・供給先を設定…')
        csv_import = QPushButton('CSV・XLSX取り込み')
        paste_import = QPushButton('Excel貼り付け')
        for button, kind in ((add, 'primary'), (edit, 'normal'), (supply, 'primary'), (batch, 'normal'), (csv_import, 'normal'), (paste_import, 'normal'), (delete, 'danger')):
            button.setMinimumHeight(34)
            button.setProperty('mesKind', kind)
            buttons.addWidget(button)
        buttons.addStretch()
        layout.addLayout(buttons)
        self.table = QTableWidget(0, 11)
        self.table.setHorizontalHeaderLabels(['工程ID', '機種', '標準工程順', '工程名', '組立区分', '供給先Assy', '標準組立LT（日）', '集結→出庫（日）', '出庫LT（日）', '出庫→組立（日）', '備考'])
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.setSelectionMode(QTableWidget.SingleSelection)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setStretchLastSection(True)
        layout.addWidget(self.table)
        add.clicked.connect(self.add_item)
        edit.clicked.connect(self.edit_item)
        batch.clicked.connect(self.edit_schedule_batch)
        supply.clicked.connect(self.edit_supply)
        csv_import.clicked.connect(self.import_csv)
        paste_import.clicked.connect(self.import_paste)
        delete.clicked.connect(self.delete_item)
        self.table.doubleClicked.connect(lambda *_: self.edit_item())

    def selected_id(self):
        items = self.table.selectedItems()
        return items[0].data(Qt.UserRole) if items else None

    def refresh(self):
        old_id = self.selected_id()
        rows = list_assembly_masters(self.db.conn)
        self.table.setRowCount(len(rows))
        by_id = {r['id']: r for r in rows}
        for i, r in enumerate(rows):
            dest = by_id.get(r['supply_to_master_id'])
            destination = f"{format_assembly_master_id(dest['id'])} / {dest['process_name']}" if dest else ('未設定' if r['assembly_kind'] == 'Sub Assy' else '—')
            values = [format_assembly_master_id(r['id']), r['series'], r['process_order'],
                      r['process_name'], r['assembly_kind'] or '未設定', destination, r['lead_time_days'], *[r[k] if r[k] is not None else '未設定' for k in ('collection_gap_days', 'issue_lead_days', 'assembly_gap_days')], r['notes']]
            for j, value in enumerate(values):
                item = QTableWidgetItem(str(value))
                item.setData(Qt.UserRole, r['id'])
                self.table.setItem(i, j, item)
            if r['id'] == old_id:
                self.table.selectRow(i)

    def add_item(self):
        dialog = AssemblyMasterDialog(parent=self)
        if dialog.exec() == QDialog.Accepted:
            self._save(dialog)

    def edit_item(self):
        item_id = self.selected_id()
        if item_id is None:
            return
        row = self.db.conn.execute('SELECT * FROM assembly_process_masters WHERE id=?', (item_id,)).fetchone()
        if row is None:
            return
        dialog = AssemblyMasterDialog(row, self)
        if dialog.exec() == QDialog.Accepted:
            self._save(dialog, item_id)

    def _save(self, dialog, item_id=None):
        try:
            save_assembly_master(self.db.conn, item_id=item_id, **dialog.data())
        except (ValueError, sqlite3.IntegrityError) as exc:
            QMessageBox.warning(self, '登録エラー', '組立工程マスタを保存できませんでした。\n' + str(exc))
            return
        self.on_change()

    def edit_supply(self):
        item_id = self.selected_id()
        rows = list_assembly_masters(self.db.conn)
        row = next((r for r in rows if r['id'] == item_id), None)
        if row is None:
            QMessageBox.information(self, '組立区分', '組立工程を選択してください。')
            return
        dlg = QDialog(self)
        dlg.setWindowTitle('組立区分・供給先設定')
        form = QFormLayout(dlg)
        form.addRow('対象工程', QLabel(f"{row['series']} / {format_assembly_master_id(item_id)} / {row['process_name']}"))
        kind = QComboBox()
        kind.addItem('未設定', None)
        for value in ASSEMBLY_KINDS:
            kind.addItem(value, value)
        kind.setCurrentIndex(max(0, kind.findData(row['assembly_kind'])))
        target = QComboBox()
        target.addItem('未設定', None)
        for candidate in rows:
            if (candidate['series'] == row['series'] and candidate['id'] != item_id and
                    candidate['assembly_kind'] == 'Assy' and candidate['process_order'] > row['process_order']):
                target.addItem(f"{format_assembly_master_id(candidate['id'])} / 工程順 {candidate['process_order']} / {candidate['process_name']}", candidate['id'])
        target.setCurrentIndex(max(0, target.findData(row['supply_to_master_id'])))
        def sync_target(*_):
            target.setEnabled(kind.currentData() == 'Sub Assy')
        kind.currentIndexChanged.connect(sync_target)
        sync_target()
        form.addRow('組立区分', kind)
        form.addRow('供給先Assy', target)
        note = QLabel('供給先候補は、同じ機種で工程順が後のAssyです。先に供給先をAssyとして登録してください。')
        note.setWordWrap(True); form.addRow(note)
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        def save():
            try:
                save_assembly_supply(self.db.conn, item_id, kind.currentData(),
                    target.currentData() if kind.currentData() == 'Sub Assy' else None,
                    expected=(row['assembly_kind'], row['supply_to_master_id']))
            except (ValueError, sqlite3.Error) as exc:
                QMessageBox.warning(dlg, '供給設定', str(exc)); return
            dlg.accept()
        buttons.accepted.connect(save); buttons.rejected.connect(dlg.reject); form.addRow(buttons)
        if dlg.exec() == QDialog.Accepted:
            self.on_change()

    def import_csv(self):
        path, _ = QFileDialog.getOpenFileName(self, '組立工程マスタファイルを選択', '', '表形式ファイル (*.csv *.xlsx)')
        if path:
            try:
                self._preview_import(read_import_file(path))
            except (ValueError, OSError, sqlite3.Error) as exc:
                QMessageBox.warning(self, '取り込みエラー', str(exc))
            except Exception as exc:
                QMessageBox.warning(self, '取り込みエラー', str(exc))

    def import_paste(self):
        dlg = QDialog(self)
        dlg.setWindowTitle('組立工程マスタ：Excel貼り付け')
        dlg.resize(1150, 600)
        layout = QVBoxLayout(dlg)
        label = QLabel('直接入力またはExcelから貼り付けてください。新規登録専用です。工程IDは空欄でも可（入力時はファイル内参照用）。供給先Assyは工程IDまたは同一機種の一意な後工程Assy名を指定できます。\n必須：機種、標準工程順、工程名、標準組立LT（日）\n組立区分：Sub Assy / Assy。供給先Assyは例：総合組立 または ID-002。')
        label.setWordWrap(True)
        layout.addWidget(label)
        editor = TabularEntryEditor(("工程ID", *HEADERS))
        layout.addWidget(editor)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(dlg.accept)
        buttons.rejected.connect(dlg.reject)
        layout.addWidget(buttons)
        if dlg.exec() == QDialog.Accepted:
            try:
                self._preview_import(parse_rows(editor.toPlainText(), '\t'))
            except Exception as exc:
                QMessageBox.warning(self, '取り込みエラー', str(exc))

    def _preview_import(self, rows):
        dlg = QDialog(self)
        dlg.setWindowTitle('組立工程マスタ：新規登録確認')
        dlg.resize(1280, 480)
        layout = QVBoxLayout(dlg)
        layout.addWidget(QLabel(f'{len(rows)}行を確認し、重複工程はスキップします。工程IDは自動採番（入力IDは参照用）。既存マスタ・生産計画は更新しません。'))
        table = QTableWidget(len(rows), len(HEADERS)+1)
        table.setHorizontalHeaderLabels(["工程ID（入力）", *HEADERS])
        table.setEditTriggers(QTableWidget.NoEditTriggers)
        table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        for i, row in enumerate(rows):
            for j, key in enumerate(("source_id", *KEYS)):
                value = row.get(key)
                table.setItem(i, j, QTableWidgetItem('未設定' if value is None else str(value)))
        layout.addWidget(table)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText('新規登録')
        buttons.accepted.connect(dlg.accept)
        buttons.rejected.connect(dlg.reject)
        layout.addWidget(buttons)
        if dlg.exec() == QDialog.Accepted:
            skipped=[]
            ids = register_rows(self.db.conn, rows, skipped=skipped)
            self.on_change()
            QMessageBox.information(self, '登録結果', f'新規 {len(ids)}件、重複スキップ {len(skipped)}件。'+('\n'+'\n'.join(skipped[:20]) if skipped else ''))

    def edit_schedule_batch(self):
        item_id = self.selected_id()
        if item_id is None:
            QMessageBox.warning(self, '日程設定', '対象機種の工程を1行選択してください。')
            return
        all_rows = list_assembly_masters(self.db.conn)
        selected = next((r for r in all_rows if r['id'] == item_id), None)
        if selected is None:
            return
        series = selected['series']
        rows = [r for r in all_rows if r['series'] == series]
        keys = ('collection_gap_days', 'issue_lead_days', 'assembly_gap_days')
        original = {r['id']: tuple(r[k] for k in keys) for r in rows}
        dlg = QDialog(self)
        dlg.setWindowTitle('日程設定の一括編集')
        dlg.resize(940, 420)
        layout = QVBoxLayout(dlg)
        layout.addWidget(QLabel(f'機種：{series} ／ 全{len(rows)}工程'))
        layout.addWidget(QLabel('コピー後に個別調整できます。保存すると標準マスタだけを更新します。'))
        bar = QHBoxLayout()
        bar.addWidget(QLabel('コピー元工程'))
        source = QComboBox()
        bar.addWidget(source, 1)
        copy = QPushButton('全工程にコピー')
        bar.addWidget(copy)
        layout.addLayout(bar)
        table = QTableWidget(len(rows), 7)
        table.setHorizontalHeaderLabels(['工程ID', '工程順', '工程名', '組立LT', '集結→出庫', '出庫LT', '出庫→組立'])
        table.setEditTriggers(QTableWidget.NoEditTriggers)
        table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        table.verticalHeader().setDefaultSectionSize(42)
        editors = {}
        for i, r in enumerate(rows):
            mid = r['id']
            source.addItem(f"{r['process_order']} / {r['process_name']}", mid)
            if mid == item_id:
                source.setCurrentIndex(i)
            for j, val in enumerate((format_assembly_master_id(mid), r['process_order'], r['process_name'], r['lead_time_days'])):
                table.setItem(i, j, QTableWidgetItem(str(val)))
            editors[mid] = []
            for j, k in enumerate(keys, 4):
                spin = QSpinBox()
                spin.setRange(-1, 3650)
                spin.setSpecialValueText('未設定')
                spin.setSuffix(' 日')
                spin.setSingleStep(1)
                spin.setReadOnly(False)
                spin.setButtonSymbols(QSpinBox.UpDownArrows)
                spin.setMinimumHeight(34)
                spin.setValue(-1 if r[k] is None else r[k])
                table.setCellWidget(i, j, spin)
                editors[mid].append(spin)
        layout.addWidget(table)
        def copy_settings():
            src = editors[source.currentData()]
            for w in src:
                w.interpretText()
            values = [w.value() for w in src]
            if any(v < 0 for v in values):
                QMessageBox.warning(dlg, '日程設定', 'コピー元の3項目を設定してください。0日も指定できます。')
                return
            for ws in editors.values():
                for w, v in zip(ws, values):
                    w.setValue(v)
        copy.clicked.connect(copy_settings)
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Save).setText('マスタに保存')
        buttons.button(QDialogButtonBox.Cancel).setText('キャンセル')
        def save():
            for ws in editors.values():
                for w in ws:
                    w.interpretText()
            settings = {mid: tuple(None if w.value() == -1 else w.value() for w in ws) for mid, ws in editors.items()}
            changed = sum(settings[mid] != original[mid] for mid in settings)
            if not changed:
                dlg.accept()
                return
            if QMessageBox.question(dlg, '保存確認', f'{series} の{changed}工程の日程設定を更新しますか？\n既存生産計画の日付は変更しません。') != QMessageBox.Yes:
                return
            try:
                save_schedule_batch(self.db.conn, series, original, settings)
            except (ValueError, sqlite3.Error) as exc:
                QMessageBox.warning(dlg, '保存エラー', str(exc))
                return
            dlg.accept()
        buttons.accepted.connect(save)
        buttons.rejected.connect(dlg.reject)
        layout.addWidget(buttons)
        if dlg.exec() == QDialog.Accepted:
            self.on_change()

    def delete_item(self):
        item_id = self.selected_id()
        if item_id is None:
            return
        if QMessageBox.question(self, '削除確認',
              '選択した組立工程マスタを削除しますか？\n既存の生産計画は変更しません。') == QMessageBox.Yes:
            try:
                delete_assembly_master(self.db.conn, item_id)
            except (ValueError, sqlite3.Error) as exc:
                QMessageBox.warning(self, '削除できません', str(exc)); return
            self.on_change()
