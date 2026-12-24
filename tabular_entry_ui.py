"""Editable grid for CSV-equivalent manual and Excel entries."""
import csv
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QApplication, QDialog, QDialogButtonBox, QHBoxLayout,
    QLabel, QMessageBox, QPushButton, QTableWidgetItem, QVBoxLayout, QWidget,
    QHeaderView, QAbstractItemView)
from manual_part_entry_ui import PasteTable
from tabular_entry import decode_cells, headed_cells, encode_cells


class EntryTable(PasteTable):
    def paste_cells(self):
        try:
            rows = decode_cells(QApplication.clipboard().text(), delimiter="\t")
            r, c = max(0, self.currentRow()), max(0, self.currentColumn())
            if any(len(row) + c > self.columnCount() for row in rows):
                raise ValueError("貼り付け先の列数を超えています。見出し付きの範囲は専用ボタンを使用してください。")
        except (ValueError, csv.Error) as exc:
            QMessageBox.warning(self, "貼り付けエラー", str(exc))
            return
        self.setRowCount(max(self.rowCount(), r + len(rows)))
        for i, row in enumerate(rows):
            for j, value in enumerate(row):
                self.setItem(r+i, c+j, QTableWidgetItem(value))


class TabularEntryEditor(QWidget):
    def __init__(self, headers, *, fixed=False, aliases=None):
        super().__init__()
        self.default_headers = list(headers)
        self.headers = list(headers)
        self.fixed = fixed
        self.aliases = aliases
        self.explicit_headers = False
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        hint = QLabel("セルに直接入力・修正できます。Ctrl+V はデータ行のみ。列見出しを含む範囲は「見出し付き貼り付け」を使用してください。")
        hint.setWordWrap(True); root.addWidget(hint)
        self.table = EntryTable(8, len(headers))
        self.table.setHorizontalHeaderLabels(self.headers)
        self.table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
        self.table.horizontalHeader().setTextElideMode(Qt.TextElideMode.ElideRight)
        self.fit_column_headers()
        self.table.setAlternatingRowColors(True)
        root.addWidget(self.table, 1)
        bar = QHBoxLayout()
        for label, callback in (
            ("行追加", lambda: self.table.insertRow(self.table.rowCount())),
            ("選択行削除", self.delete_rows),
            ("貼り付け", self.table.paste_cells),
            ("見出し付き貼り付け", self.paste_with_headers),
            ("初期の列に戻す", self.reset),
        ):
            btn = QPushButton(label); btn.clicked.connect(callback); bar.addWidget(btn)
        bar.addStretch(); root.addLayout(bar)
        self.table.setCurrentCell(0, 0)

    def fit_column_headers(self):
        """Keep editable column widths at least as wide as their header text."""
        header = self.table.horizontalHeader()
        for col in range(self.table.columnCount()):
            width = max(self.table.columnWidth(col), header.sectionSizeHint(col) + 12)
            self.table.setColumnWidth(col, width)

    def delete_rows(self):
        for r in sorted({i.row() for i in self.table.selectedIndexes()}, reverse=True):
            self.table.removeRow(r)
        if self.table.rowCount() == 0:
            self.table.insertRow(0)

    def has_data(self):
        return any(self.table.item(r,c) and self.table.item(r,c).text().strip()
                   for r in range(self.table.rowCount()) for c in range(self.table.columnCount()))

    def confirm_replace(self):
        return not self.has_data() or QMessageBox.question(
            self, "入力内容の置換", "現在の入力内容を置き換えますか？") == QMessageBox.Yes

    def load(self, headers, rows, explicit):
        self.headers = list(headers)
        self.explicit_headers = explicit
        self.table.clear()
        self.table.setColumnCount(len(headers))
        self.table.setHorizontalHeaderLabels(headers)
        self.fit_column_headers()
        self.table.setRowCount(max(8, len(rows)))
        for r, row in enumerate(rows):
            for c, value in enumerate(row):
                self.table.setItem(r,c,QTableWidgetItem(value))
        self.table.setCurrentCell(0,0)

    def setPlainText(self, text):
        headers, rows = headed_cells(text, self.default_headers if self.fixed else None, self.aliases)
        self.load(headers, rows, True)

    def paste_with_headers(self):
        try:
            headers, rows = headed_cells(QApplication.clipboard().text(),
                self.default_headers if self.fixed else None, self.aliases)
        except (ValueError, csv.Error) as exc:
            QMessageBox.warning(self, "貼り付けエラー", str(exc)); return
        if self.confirm_replace():
            self.load(headers, rows, True)

    def reset(self):
        if self.confirm_replace():
            self.load(self.default_headers, [], False)

    def setFocus(self):
        self.table.setFocus()

    def toPlainText(self):
        # Untouched optional columns must not be mapped as empty updates.
        cols = list(range(self.table.columnCount())) if self.fixed or self.explicit_headers else [
            c for c in range(self.table.columnCount())
            if any(self.table.item(r,c) is not None for r in range(self.table.rowCount()))]
        if not self.has_data():
            return ""
        rows = [[self.table.item(r,c).text() if self.table.item(r,c) else '' for c in cols]
                for r in range(self.table.rowCount())]
        return encode_cells([self.headers[c] for c in cols], rows)


def show_tabular_entry(parent, title, headers, *, fixed=False, aliases=None, help_text=""):
    dlg = QDialog(parent); dlg.setWindowTitle(title); dlg.resize(1100, 620)
    root = QVBoxLayout(dlg)
    if help_text:
        label = QLabel(help_text); label.setWordWrap(True); root.addWidget(label)
    editor = TabularEntryEditor(headers, fixed=fixed, aliases=aliases)
    root.addWidget(editor, 1)
    buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
    buttons.button(QDialogButtonBox.Ok).setText("入力内容を確認")
    buttons.button(QDialogButtonBox.Cancel).setText("キャンセル")
    result = []
    def confirm():
        text = editor.toPlainText()
        if not text:
            QMessageBox.warning(dlg, "入力内容", "登録対象がありません。"); return
        result.append(text); dlg.accept()
    buttons.accepted.connect(confirm); buttons.rejected.connect(dlg.reject)
    root.addWidget(buttons); editor.setFocus()
    return result[0] if dlg.exec() and result else None
