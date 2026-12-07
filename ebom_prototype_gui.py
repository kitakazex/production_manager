"""Independent PySide6 EBOM kit assembly prototype. Doesn't import or alter MES DB."""
import csv
import json
import sys
from pathlib import Path

from PySide6.QtWidgets import (
    QApplication, QCheckBox, QFileDialog, QFormLayout, QGroupBox,
    QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMainWindow, QMessageBox,
    QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
    QComboBox,
)
from ebom_engine import expand_ebom, bom_csv_rows

HERE = Path(__file__).resolve().parent


class EbomPrototype(QMainWindow):
    def __init__(self):
        super().__init__()
        self.catalog = json.loads((HERE / 'catalog_demo.json').read_text(encoding='utf-8'))
        self.snapshot = None
        self.setWindowTitle('製番別EBOM構成 試作 — MES本体とは独立')
        self.resize(960, 650)
        root = QWidget()
        self.setCentralWidget(root)
        layout = QVBoxLayout(root)
        msg = QLabel('機種テンプレートと部分キットを組み合わせ、製番別EBOMをプレビューします。MESのDBは変更しません。')
        msg.setWordWrap(True)
        layout.addWidget(msg)

        group = QGroupBox('① 製番・機種テンプレート')
        fields = QFormLayout(group)
        self.production_no = QLineEdit('DEMO-EBOM-001')
        self.assembly = QLineEdit('No.1')
        self.model = QComboBox()
        for key, model in self.catalog['models'].items():
            self.model.addItem(f"{key} — {model['name']}", key)
        self.model.currentIndexChanged.connect(self.build_options)
        fields.addRow('製番', self.production_no)
        fields.addRow('組立工程', self.assembly)
        fields.addRow('機種', self.model)
        layout.addWidget(group)

        self.option_group = QGroupBox('② オプションスニペットの採否')
        self.option_layout = QVBoxLayout(self.option_group)
        self.base_info = QLabel()
        self.option_layout.addWidget(self.base_info)
        layout.addWidget(self.option_group)
        self.option_checks = {}
        self.build_options()

        buttons = QHBoxLayout()
        self.preview_button = QPushButton('③ 製番別EBOMをプレビュー')
        self.preview_button.clicked.connect(self.preview)
        buttons.addWidget(self.preview_button)
        self.save_csv = QPushButton('BOM取込CSVを出力…')
        self.save_csv.clicked.connect(self.export_csv)
        self.save_csv.setEnabled(False)
        buttons.addWidget(self.save_csv)
        self.save_json = QPushButton('構成スナップショットを保存…')
        self.save_json.clicked.connect(self.export_json)
        self.save_json.setEnabled(False)
        buttons.addWidget(self.save_json)
        layout.addLayout(buttons)
        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(['品番', '品名', '数量', '図番', '材質', '構成元キット'])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        layout.addWidget(self.table, 1)
        self.summary = QLabel('プレビュー前です')
        layout.addWidget(self.summary)
        self.production_no.textChanged.connect(self.invalidate)
        self.assembly.textChanged.connect(self.invalidate)
        self.model.currentIndexChanged.connect(self.invalidate)

    def invalidate(self, *_):
        self.snapshot = None
        self.save_csv.setEnabled(False)
        self.save_json.setEnabled(False)
        self.summary.setText('構成を変更しました。再度プレビューしてください。')

    def build_options(self, *_):
        for checkbox in getattr(self, 'option_checks', {}).values():
            self.option_layout.removeWidget(checkbox)
            checkbox.deleteLater()
        self.option_checks = {}
        model = self.catalog['models'][self.model.currentData()]
        self.base_info.setText('必須の共通キット：' + '、'.join(self.catalog['kits'][k]['name'] for k in model['base_kits']))
        for kid in model['optional_kits']:
            kit = self.catalog['kits'][kid]
            checkbox = QCheckBox(f"{kit['name']}  (v{kit['version']})")
            checkbox.stateChanged.connect(self.invalidate)
            self.option_layout.addWidget(checkbox)
            self.option_checks[kid] = checkbox

    def preview(self):
        try:
            self.snapshot = expand_ebom(
                self.catalog, self.model.currentData(), self.production_no.text(),
                self.assembly.text(), [k for k, v in self.option_checks.items() if v.isChecked()],
            )
        except ValueError as exc:
            QMessageBox.warning(self, 'EBOM展開エラー', str(exc))
            return
        self.table.setRowCount(len(self.snapshot['parts']))
        for index, item in enumerate(self.snapshot['parts']):
            values = [item['part_no'], item['part_name'], str(item['quantity']),
                      item['drawing_no'], item['material'], ', '.join(s['kit_id'] for s in item['sources'])]
            for col, value in enumerate(values):
                self.table.setItem(index, col, QTableWidgetItem(value))
        count = sum(item['quantity'] for item in self.snapshot['parts'])
        self.summary.setText(f"{self.snapshot['production_no']}：{len(self.snapshot['parts'])}品番／合計{count}個。プレビュー内容をCSV・JSONに出力できます。")
        self.save_csv.setEnabled(True)
        self.save_json.setEnabled(True)

    def export_csv(self):
        if not self.snapshot:
            return
        path, _ = QFileDialog.getSaveFileName(self, 'BOM取込CSVの保存',
                str(HERE / (self.snapshot['production_no'] + '_ebom_demo.csv')), 'CSV (*.csv)')
        if path:
            try:
                with open(path, 'w', newline='', encoding='utf-8-sig') as f:
                    csv.writer(f).writerows(bom_csv_rows(self.snapshot))
            except OSError as exc:
                QMessageBox.critical(self, '保存失敗', str(exc))
            else:
                QMessageBox.information(self, '保存完了', 'CSVを出力しました。実運用データへ取り込む前に内容を確認してください。')

    def export_json(self):
        if not self.snapshot:
            return
        path, _ = QFileDialog.getSaveFileName(self, 'EBOM構成保存',
                str(HERE / (self.snapshot['production_no'] + '_ebom_snapshot.json')), 'JSON (*.json)')
        if path:
            try:
                Path(path).write_text(json.dumps(self.snapshot, ensure_ascii=False, indent=2), encoding='utf-8')
            except OSError as exc:
                QMessageBox.critical(self, '保存失敗', str(exc))
            else:
                QMessageBox.information(self, '保存完了', '製番別EBOMと構成元キット・版数を保存しました。')


if __name__ == '__main__':
    app = QApplication(sys.argv)
    window = EbomPrototype()
    window.show()
    sys.exit(app.exec())
