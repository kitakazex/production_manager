"""Item master maintenance, separate from execution records."""
from tabular_entry_ui import TabularEntryEditor
import sqlite3
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QWidget,QVBoxLayout,QHBoxLayout,QLineEdit,QLabel,QPushButton,
    QTableWidget,QTableWidgetItem,QHeaderView,QDialog,QDialogButtonBox,QFormLayout,
    QMessageBox,QFileDialog,QTextEdit,QCheckBox)
from item_master import (HEADERS,list_items,save_item,delete_item,register_items,
    candidate_items,register_candidates,read_item_file,parse_item_rows)


class ItemMastersWidget(QWidget):
    def __init__(self, db, on_change, parent=None):
        super().__init__(parent)
        self.conn,self.on_change=db.conn,on_change
        root=QVBoxLayout(self)
        root.addWidget(QLabel('品目の標準情報です。変更しても登録済みの部品表・実績は書き換えません。'))
        bar=QHBoxLayout()
        for label,slot,kind in [
            ('追加',self.add,'primary'),('編集',self.edit,'normal'),('削除',self.delete,'danger'),
            ('CSV・XLSX取り込み',self.load,'normal'),('Excel貼り付け',self.paste,'normal'),
            ('既存品番から登録候補',self.candidates,'primary')]:
            b=QPushButton(label);b.setProperty('mesKind',kind);b.setMinimumHeight(34);b.clicked.connect(slot);bar.addWidget(b)
        bar.addStretch();root.addLayout(bar)
        self.search=QLineEdit();self.search.setPlaceholderText('品番・品名・材質で検索');self.search.setClearButtonEnabled(True)
        root.addWidget(self.search)
        self.table=QTableWidget(0,3);self.table.setHorizontalHeaderLabels(list(HEADERS))
        self.table.setEditTriggers(QTableWidget.NoEditTriggers);self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.setSelectionMode(QTableWidget.SingleSelection)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setStretchLastSection(True);root.addWidget(self.table)
        self.search.textChanged.connect(self.refresh);self.table.doubleClicked.connect(self.edit)

    def selected(self):
        selected=self.table.selectedItems()
        if not selected:return None
        i=selected[0].row()
        if i<0 or not self.table.item(i,0):return None
        return tuple(self.table.item(i,j).text() for j in range(3))

    def refresh(self,*_):
        selected=self.selected()
        terms=self.search.text().casefold().split()
        rows=[r for r in list_items(self.conn) if all(any(t in str(v).casefold() for v in r) for t in terms)]
        self.table.clearSelection();self.table.setRowCount(len(rows))
        for i,row in enumerate(rows):
            for j,v in enumerate(row):self.table.setItem(i,j,QTableWidgetItem(str(v)))
            if selected and selected[0]==row[0]:self.table.selectRow(i)

    def _edit(self,row=None):
        dlg=QDialog(self);dlg.setWindowTitle('品目編集' if row else '品目登録')
        form=QFormLayout(dlg);fields=[QLineEdit(v) for v in (row or ('','',''))]
        fields[0].setReadOnly(row is not None)
        for h,w in zip(HEADERS,fields):form.addRow(h,w)
        buttons=QDialogButtonBox(QDialogButtonBox.Save|QDialogButtonBox.Cancel)
        def save():
            try: save_item(self.conn,*(w.text() for w in fields),edit=row is not None)
            except (ValueError,sqlite3.Error) as exc:QMessageBox.warning(dlg,'登録エラー',str(exc));return
            dlg.accept()
        buttons.accepted.connect(save);buttons.rejected.connect(dlg.reject);form.addRow(buttons)
        if dlg.exec():self.on_change()

    def add(self,*_):self._edit()
    def edit(self,*_):
        row=self.selected()
        if row:self._edit(row)
    def delete(self,*_):
        row=self.selected()
        if not row:return
        if QMessageBox.question(self,'削除確認',f'{row[0]} を削除しますか？')!=QMessageBox.Yes:return
        try:delete_item(self.conn,row[0])
        except (ValueError,sqlite3.Error) as exc:QMessageBox.warning(self,'削除できません',str(exc));return
        self.on_change()

    def load(self,*_):
        path,_=QFileDialog.getOpenFileName(self,'品目マスタ取り込み','','表形式 (*.csv *.xlsx)')
        if path:
            try:self._preview(read_item_file(path))
            except Exception as exc:QMessageBox.warning(self,'取り込みエラー',str(exc))

    def paste(self,*_):
        dlg=QDialog(self);dlg.setWindowTitle('品目マスタ：Excel貼り付け');dlg.resize(800,560)
        root=QVBoxLayout(dlg);root.addWidget(QLabel('直接入力またはExcel貼り付け（新規登録専用）。'))
        editor=TabularEntryEditor(HEADERS);root.addWidget(editor)
        buttons=QDialogButtonBox(QDialogButtonBox.Ok|QDialogButtonBox.Cancel)
        buttons.accepted.connect(dlg.accept);buttons.rejected.connect(dlg.reject);root.addWidget(buttons)
        if dlg.exec():
            try:self._preview(parse_item_rows(editor.toPlainText(),'\t'))
            except Exception as exc:QMessageBox.warning(self,'取り込みエラー',str(exc))

    def _preview(self,rows):
        dlg=QDialog(self);dlg.setWindowTitle('品目マスタ：新規登録確認');dlg.resize(720,420)
        root=QVBoxLayout(dlg);root.addWidget(QLabel(f'{len(rows)}行を確認します。既存品番・重複行はスキップし、既存品目は変更しません。'))
        table=QTableWidget(len(rows),3);table.setHorizontalHeaderLabels(list(HEADERS));table.setEditTriggers(QTableWidget.NoEditTriggers)
        table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents);table.horizontalHeader().setStretchLastSection(True)
        for i,row in enumerate(rows):
            for j,v in enumerate(row):table.setItem(i,j,QTableWidgetItem(v))
        root.addWidget(table)
        buttons=QDialogButtonBox(QDialogButtonBox.Ok|QDialogButtonBox.Cancel)
        buttons.accepted.connect(dlg.accept);buttons.rejected.connect(dlg.reject);root.addWidget(buttons)
        if dlg.exec():
            skipped=[]
            count=register_items(self.conn,rows,skipped=skipped);self.on_change()
            QMessageBox.information(self,'登録結果',f'新規 {count}件、重複スキップ {len(skipped)}件。'+('\n'+'\n'.join(skipped[:20]) if skipped else ''))

    def candidates(self,*_):
        rows=candidate_items(self.conn)
        if not rows:QMessageBox.information(self,'登録候補','未登録品番はありません。');return
        dlg=QDialog(self);dlg.setWindowTitle('既存品番から登録候補');dlg.resize(880,480)
        root=QVBoxLayout(dlg);root.addWidget(QLabel('一致する既存情報を確認して選択してください。品名未登録や相違がある品番は手動で登録してください。'))
        table=QTableWidget(len(rows),5);table.setHorizontalHeaderLabels(['選択',*HEADERS,'確認事項']);table.setEditTriggers(QTableWidget.NoEditTriggers)
        table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents);table.horizontalHeader().setStretchLastSection(True)
        checks=[]
        for i,row in enumerate(rows):
            check=QCheckBox();check.setEnabled(not row[3]);check.setChecked(not row[3]);table.setCellWidget(i,0,check);checks.append(check)
            for j,v in enumerate(row,1):table.setItem(i,j,QTableWidgetItem(v))
        root.addWidget(table)
        buttons=QDialogButtonBox(QDialogButtonBox.Ok|QDialogButtonBox.Cancel)
        buttons.accepted.connect(dlg.accept);buttons.rejected.connect(dlg.reject);root.addWidget(buttons)
        if dlg.exec():
            try:register_candidates(self.conn,[r[:3] for r,c in zip(rows,checks) if c.isChecked()])
            except (ValueError,sqlite3.Error) as exc:QMessageBox.warning(self,'登録エラー',str(exc));return
            self.on_change()
