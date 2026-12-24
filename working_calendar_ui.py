"""Calendar master maintenance UI; no schedule recalculation."""
from datetime import date
from tabular_entry_ui import show_tabular_entry
from tabular_entry import headed_cells, encode_cells
from pathlib import Path
from PySide6.QtCore import QDate, Qt, QUrl
from PySide6.QtGui import QColor, QTextCharFormat, QBrush, QDesktopServices
from PySide6.QtWidgets import (QWidget,QVBoxLayout,QHBoxLayout,QGroupBox,QLabel,QCheckBox,
    QPushButton,QCalendarWidget,QDateEdit,QComboBox,QLineEdit,QMessageBox,QFileDialog,QSizePolicy)
from working_calendar_store import (weekdays,save_weekdays,set_period,parse_holiday_csv,import_holidays,month_days)


class WorkingCalendarWidget(QWidget):
    def __init__(self, db):
        super().__init__(); self.conn=db.conn; self._painted=[]
        root=QVBoxLayout(self)
        root.addWidget(QLabel('自社標準稼働日カレンダー（日程試算の基準）'))
        week=QGroupBox('標準稼働曜日'); row=QHBoxLayout(week)
        self.week=[]
        for name in '月火水木金土日':
            check=QCheckBox(name); row.addWidget(check); self.week.append(check)
        save=QPushButton('曜日設定を保存'); row.addWidget(save); save.clicked.connect(self.save_week)
        root.addWidget(week)
        bar=QHBoxLayout()
        download=QPushButton('祝日CSVダウンロード'); download.clicked.connect(self.download_csv); bar.addWidget(download)
        download.setToolTip('内閣府の公式CSVを既定のブラウザで開きます。保存後、取り込みボタンで登録してください。')
        imp=QPushButton('内閣府祝日CSV取り込み'); imp.clicked.connect(self.load_csv); bar.addWidget(imp)
        paste=QPushButton('祝日Excel貼り付け'); paste.clicked.connect(self.paste_holidays); bar.addWidget(paste)
        self.coverage=QLabel(); bar.addWidget(self.coverage,1); root.addLayout(bar)
        self.cal=QCalendarWidget(); self.cal.setFirstDayOfWeek(Qt.DayOfWeek.Monday); self.cal.setGridVisible(True)
        root.addWidget(self.cal,1)
        self.summary=QLabel(); root.addWidget(self.summary)
        self.detail=QLabel(); self.detail.setWordWrap(True); root.addWidget(self.detail)
        group=QGroupBox('個別・期間設定（両端を含む）'); layout=QVBoxLayout(group)
        row=QHBoxLayout(); row.setSpacing(6)
        self.start=QDateEdit(QDate.currentDate()); self.end=QDateEdit(QDate.currentDate())
        for w in (self.start,self.end):
            w.setCalendarPopup(True); w.setDisplayFormat('yyyy-MM-dd')
            w.setSizePolicy(QSizePolicy.Policy.Fixed,QSizePolicy.Policy.Preferred)
        row.addWidget(QLabel('開始')); row.addWidget(self.start)
        row.addSpacing(16)
        row.addWidget(QLabel('終了')); row.addWidget(self.end)
        row.addSpacing(16)
        self.mode=QComboBox()
        self.mode.addItem('非稼働日',False); self.mode.addItem('稼働日',True)
        self.mode.setSizePolicy(QSizePolicy.Policy.Fixed,QSizePolicy.Policy.Preferred)
        row.addWidget(QLabel('設定')); row.addWidget(self.mode)
        row.addStretch(1)
        layout.addLayout(row)
        row=QHBoxLayout(); self.note=QLineEdit(); self.note.setPlaceholderText('休業・休日出勤等の理由（任意）'); row.addWidget(self.note,1)
        apply=QPushButton('期間設定を反映'); row.addWidget(apply); apply.clicked.connect(self.apply_period); layout.addLayout(row); root.addWidget(group)
        root.addWidget(QLabel('優先順位：個別設定 ＞ 登録済み祝日 ＞ 標準曜日。緑：稼働日／赤：非稼働日'))
        self.cal.clicked.connect(self.pick); self.cal.selectionChanged.connect(self.show_detail); self.cal.currentPageChanged.connect(self.paint)
        self.refresh()

    def refresh(self):
        values=weekdays(self.conn)
        for i,w in enumerate(self.week): w.setChecked(bool(values[i]))
        self.paint(self.cal.yearShown(),self.cal.monthShown())

    def pick(self, day):
        self.start.setDate(day); self.end.setDate(day)

    def paint(self, year, month):
        for d in self._painted: self.cal.setDateTextFormat(d,QTextCharFormat())
        self._painted=[]; rows=month_days(self.conn,year,month)
        for d,(work,source,note,holiday) in rows.items():
            q=QDate(d.year,d.month,d.day); fmt=QTextCharFormat()
            fmt.setBackground(QBrush(QColor('#d8f2df' if work else '#f7d9d9')))
            fmt.setForeground(QBrush(QColor('#185b31' if work else '#902626')))
            fmt.setToolTip(' / '.join(x for x in (source,note,holiday if holiday!=note else '') if x))
            self.cal.setDateTextFormat(q,fmt); self._painted.append(q)
        count=sum(v[0] for v in rows.values())
        annual=[v for m in range(1,13) for v in month_days(self.conn,year,m).values()]; total=sum(v[0] for v in annual)
        self.summary.setText(f'{year}年{month}月：稼働 {count}日／非稼働 {len(rows)-count}日　　年間：稼働 {total}日／非稼働 {len(annual)-total}日')
        n=self.conn.execute('SELECT count(*) FROM working_calendar_holidays WHERE day LIKE ?', (f'{year:04d}-%',)).fetchone()[0]
        self.coverage.setText(f'{year}年の登録祝日：{n}件' if n else f'{year}年の祝日未登録（標準曜日・個別設定のみ）')
        self.show_detail()

    def show_detail(self):
        q=self.cal.selectedDate(); d=date(q.year(),q.month(),q.day()); work,source,note,holiday=month_days(self.conn,d.year,d.month)[d]
        self.detail.setText(f'{d}：'+('稼働日' if work else '非稼働日')+f' ／ {source} ／ {note}' + (f' ／ 祝日：{holiday}' if holiday and holiday!=note else ''))

    def save_week(self):
        try: save_weekdays(self.conn,[w.isChecked() for w in self.week]); self.refresh()
        except Exception as exc: QMessageBox.warning(self,'保存できません',str(exc))

    def apply_period(self):
        start=date.fromisoformat(self.start.date().toString('yyyy-MM-dd')); end=date.fromisoformat(self.end.date().toString('yyyy-MM-dd'))
        if end<start or (end-start).days>3660:
            QMessageBox.warning(self,'期間指定','開始日・終了日を確認してください（最大3661日）。'); return
        working=self.mode.currentData()
        if type(working) is not bool:
            QMessageBox.warning(self,'期間設定','稼働日または非稼働日を選択してください。'); return
        if QMessageBox.question(self,'期間設定',f'{start} ～ {end} を「{self.mode.currentText()}」に設定します。既存の個別設定は置換されます。よろしいですか？')!=QMessageBox.StandardButton.Yes: return
        try: set_period(self.conn,start,end,working,self.note.text()); self.refresh()
        except Exception as exc: QMessageBox.warning(self,'保存できません',str(exc))

    def download_csv(self):
        url=QUrl('https://www8.cao.go.jp/chosei/shukujitsu/syukujitsu.csv')
        if not QDesktopServices.openUrl(url):
            QMessageBox.warning(self,'ダウンロード先を開けません','ブラウザで以下のURLを開いてください。\n'+url.toString())

    def load_csv(self):
        path,_=QFileDialog.getOpenFileName(self,'内閣府の祝日CSVを選択','','CSV (*.csv)')
        if not path: return
        try:
            rows=parse_holiday_csv(Path(path).read_bytes())
            self.confirm_holidays(rows)
        except Exception as exc: QMessageBox.warning(self,'取り込みできません',str(exc))

    def paste_holidays(self):
        headers = ("国民の祝日・休日月日", "国民の祝日・休日名称")
        text = show_tabular_entry(self, "祝日：Excel貼り付け", headers, fixed=True,
                                  aliases={headers[0]: ["月日"], headers[1]: ["名称"]},
                                  help_text="内閣府祝日CSVと同じ日付・名称を入力します。個別設定は維持します。")
        if text is None: return
        try:
            columns, rows = headed_cells(text, headers)
            self.confirm_holidays(parse_holiday_csv(encode_cells(columns, rows, delimiter=',').encode('utf-8')))
        except Exception as exc:
            QMessageBox.warning(self, '取り込みできません', str(exc))

    def confirm_holidays(self, rows):
        if QMessageBox.question(self,'祝日取り込み',f'{len(rows)}件（{min(rows)} ～ {max(rows)}）を登録・更新します。個別設定は維持します。よろしいですか？')!=QMessageBox.StandardButton.Yes: return
        import_holidays(self.conn,rows); self.refresh()
