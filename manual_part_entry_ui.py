"""Table-based direct entry for new part requirements."""
import csv
import io
import sqlite3
from PySide6.QtCore import Qt
from PySide6.QtGui import QKeySequence
from PySide6.QtWidgets import (QApplication, QComboBox, QDialog, QDialogButtonBox,
    QHBoxLayout, QLabel, QMessageBox, QPushButton, QTableWidget, QTableWidgetItem,
    QVBoxLayout, QHeaderView, QAbstractItemView)
from item_master import get_item
from manual_part_entry import FIELDS, PartEntryError, preview_parts, insert_parts


class PasteTable(QTableWidget):
    def paste_cells(self):
        raw = QApplication.clipboard().text()
        if not raw:
            return
        try:
            rows = list(csv.reader(io.StringIO(raw), delimiter='\t', strict=True))
        except csv.Error as exc:
            QMessageBox.warning(self, '貼り付けエラー', str(exc)); return
        start_row = max(0, self.currentRow())
        start_col = max(0, self.currentColumn())
        if any(len(row) + start_col > self.columnCount() for row in rows):
            QMessageBox.warning(self, '貼り付けエラー', '貼り付け先の列数を超えています。'); return
        self.setRowCount(max(self.rowCount(), start_row + len(rows)))
        for i, row in enumerate(rows):
            for j, value in enumerate(row):
                self.setItem(start_row+i, start_col+j, QTableWidgetItem(value))

    def keyPressEvent(self, event):
        if event.matches(QKeySequence.StandardKey.Paste):
            self.paste_cells(); return
        if event.key() in (Qt.Key_Delete, Qt.Key_Backspace):
            for index in self.selectedIndexes():
                self.takeItem(index.row(), index.column())
            return
        super().keyPressEvent(event)


def show_manual_part_entry(parent, db, initial_order_id=None, initial_prod=None, *, on_additional=None):
    dlg = QDialog(parent)
    dlg.setWindowTitle('新規部品手配（新規部品要求）')
    dlg.resize(1000, 600)
    layout = QVBoxLayout(dlg)
    note = QLabel('新規の部品要求を登録します。既存部品・手配は更新しません。'
                  '既存部品の追加手配は専用ボタンから登録できます。'
                  '工程は登録後に手配工程追加または品番工程マスタで展開してください。')
    note.setWordWrap(True); layout.addWidget(note)
    target = QComboBox(); target.addItem('製番・組立工程を選択', None)
    for order in db.list_orders():
        target.addItem(f'{order["production_no"]} / {order["assembly_process"]}', order['id'])
    if initial_order_id is not None:
        idx = target.findData(initial_order_id)
        if idx >= 0: target.setCurrentIndex(idx)
    elif initial_prod:
        matches = [i for i in range(1,target.count()) if target.itemText(i).split(' / ',1)[0] == initial_prod]
        if len(matches)==1: target.setCurrentIndex(matches[0])
    layout.addWidget(QLabel('登録先：製番／組立工程')); layout.addWidget(target)
    table = PasteTable(8, len(FIELDS))
    table.setHorizontalHeaderLabels(['品番','品名','数量','図番','材質','備考'])
    table.setSelectionMode(QAbstractItemView.ExtendedSelection)
    table.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
    for i, width in enumerate((150,200,80,140,120,240)): table.setColumnWidth(i,width)
    table.setAlternatingRowColors(True)
    layout.addWidget(QLabel('品番・数量は必須。品名・材質の空欄は品目マスタで補完します。Excelから Ctrl+V できます。'))
    layout.addWidget(table,1)
    bar = QHBoxLayout(); add = QPushButton('行追加'); delete = QPushButton('選択行削除'); paste = QPushButton('貼り付け'); lookup = QPushButton('既存品番の情報を参照')
    add.clicked.connect(lambda: table.insertRow(table.rowCount()))
    def delete_rows():
        for i in sorted({x.row() for x in table.selectedIndexes()}, reverse=True): table.removeRow(i)
    delete.clicked.connect(delete_rows); paste.clicked.connect(table.paste_cells)
    def lookup_parts():
        indices = sorted({x.row() for x in table.selectedIndexes()})
        if not indices: return
        unresolved = []
        for i in indices:
            item = table.item(i,0)
            no = item.text().strip() if item else ''
            if not no: continue
            master = get_item(db.conn,no)
            if master:
                for j,v in ((1,master[1]),(4,master[2])):
                    old=table.item(i,j)
                    if (not old or not old.text().strip()) and v:
                        table.setItem(i,j,QTableWidgetItem(str(v)))
                continue
            matches = db.conn.execute('SELECT DISTINCT part_name,drawing_no,material FROM parts WHERE part_no=?',(no,)).fetchall()
            if len(matches) != 1:
                unresolved.append(str(i+1)); continue
            for j,v in zip((1,3,4),matches[0]):
                old = table.item(i,j)
                if (not old or not old.text().strip()) and v:
                    table.setItem(i,j,QTableWidgetItem(str(v)))
        if unresolved:
            QMessageBox.information(dlg,'品番情報参照','未登録または複数候補のため補完しなかった行：'+', '.join(unresolved))
    lookup.clicked.connect(lookup_parts)
    for b in (add,delete,paste,lookup): bar.addWidget(b)
    if on_additional is not None:
        extra = QPushButton('既存部品の追加手配へ')
        def open_additional():
            oid = target.currentData()
            if oid is None:
                QMessageBox.information(dlg, '追加手配', '製番・組立工程を選択してください。'); return
            on_additional(oid, dlg)
        extra.clicked.connect(open_additional)
        bar.addWidget(extra)
    bar.addStretch(); layout.addLayout(bar)
    result = []
    buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
    buttons.button(QDialogButtonBox.Ok).setText('登録内容を確認'); buttons.rejected.connect(dlg.reject)
    def register():
        oid = target.currentData()
        if oid is None:
            QMessageBox.information(dlg,'入力確認','製番・組立工程を選択してください。'); return
        rows = [{k: table.item(i,j).text() if table.item(i,j) else '' for j,k in enumerate(FIELDS)} for i in range(table.rowCount())]
        try:
            valid, errors = preview_parts(db.conn,oid,rows)
            if not valid:
                QMessageBox.information(dlg,'登録可能な明細なし','\n'.join(f'{i}行目：{s}' for i,s in errors) or '部品を入力してください。'); return
            review = QDialog(dlg); review.setWindowTitle('登録内容の確認'); review.resize(850,500)
            vl = QVBoxLayout(review)
            vl.addWidget(QLabel(f'{target.currentText()}：登録可能 {len(valid)}件、対象外 {len(errors)}件'))
            preview = QTableWidget(len(valid),7); preview.setHorizontalHeaderLabels(['入力行','品番','品名','数量','図番','材質','備考'])
            preview.setEditTriggers(QAbstractItemView.NoEditTriggers)
            for i,(line,values) in enumerate(valid):
                for j,v in enumerate((line,*values)): preview.setItem(i,j,QTableWidgetItem(str(v)))
            vl.addWidget(preview)
            if errors:
                err = QTableWidget(len(errors),2); err.setHorizontalHeaderLabels(['対象外行','理由']); err.setEditTriggers(QAbstractItemView.NoEditTriggers); err.horizontalHeader().setStretchLastSection(True)
                for i,(line,msg) in enumerate(errors):
                    err.setItem(i,0,QTableWidgetItem(str(line))); err.setItem(i,1,QTableWidgetItem(msg))
                vl.addWidget(err)
            bb = QDialogButtonBox(QDialogButtonBox.Ok|QDialogButtonBox.Cancel); bb.button(QDialogButtonBox.Ok).setText('表示された登録可能行を追加'); bb.accepted.connect(review.accept); bb.rejected.connect(review.reject); vl.addWidget(bb)
            if not review.exec(): return
            result.extend(insert_parts(db.conn,oid,rows,valid))
        except (PartEntryError, sqlite3.Error) as exc:
            QMessageBox.warning(dlg,'登録できません',str(exc)); return
        dlg.accept()
    buttons.accepted.connect(register); layout.addWidget(buttons)
    dlg.exec()
    return result
