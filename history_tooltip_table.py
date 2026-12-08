"""Display preloaded history tooltips without Qt's initial hover delay."""
from PySide6.QtCore import QEvent
from PySide6.QtWidgets import QTableWidget, QToolTip


class HistoryTooltipTable(QTableWidget):
    def __init__(self, rows, columns, *, history_column, parent=None):
        super().__init__(rows, columns, parent)
        self._history_column = history_column
        self._history_hover = None
        self.viewport().setMouseTracking(True)

    def viewportEvent(self, event):
        # A history tooltip is already populated when the table is refreshed.
        # Do not perform database reads or restart its display on every move.
        kind = event.type()
        if kind == QEvent.Type.MouseMove:
            pos = event.position().toPoint()
            item = self.itemAt(pos)
            if item is not None and item.column() == self._history_column and item.toolTip():
                key = (item.row(), item.column(), item.toolTip())
                if key != self._history_hover:
                    self._history_hover = key
                    QToolTip.showText(event.globalPosition().toPoint(), item.toolTip(),
                                      self.viewport(), self.visualItemRect(item))
            elif self._history_hover is not None:
                self._history_hover = None
                QToolTip.hideText()
        elif kind in (QEvent.Type.Leave, QEvent.Type.Hide, QEvent.Type.MouseButtonPress):
            if getattr(self, '_history_hover', None) is not None:
                self._history_hover = None
                QToolTip.hideText()
        return super().viewportEvent(event)
