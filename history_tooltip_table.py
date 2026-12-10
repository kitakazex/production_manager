"""Display preloaded item tooltips without Qt's initial hover delay."""
from PySide6.QtCore import QEvent
from PySide6.QtWidgets import QTableWidget, QTreeWidget, QToolTip


class _ImmediateTooltipMixin:
    def _init_hover(self, column):
        self._history_column = column
        self._history_hover = None
        self.viewport().setMouseTracking(True)

    def viewportEvent(self, event):
        # Qt can dispatch events during widget construction.
        if not hasattr(self, '_history_column'):
            return super().viewportEvent(event)
        kind = event.type()
        if kind == QEvent.Type.MouseMove:
            pos = event.position().toPoint()
            target = self._tooltip_target(pos)
            if target:
                key, text, rect = target
                if key != self._history_hover or not QToolTip.isVisible():
                    self._history_hover = key
                    QToolTip.showText(event.globalPosition().toPoint(), text,
                                      self.viewport(), rect)
            elif self._history_hover is not None:
                self._history_hover = None
                QToolTip.hideText()
        elif kind in (QEvent.Type.Leave, QEvent.Type.Hide, QEvent.Type.MouseButtonPress, QEvent.Type.Wheel):
            if self._history_hover is not None:
                self._history_hover = None
                QToolTip.hideText()
        return super().viewportEvent(event)


class HistoryTooltipTable(_ImmediateTooltipMixin, QTableWidget):
    def __init__(self, rows, columns, *, history_column, parent=None):
        super().__init__(rows, columns, parent)
        self._init_hover(history_column)

    def _tooltip_target(self, pos):
        item = self.itemAt(pos)
        if item is not None and (self._history_column is None or item.column() == self._history_column) and item.toolTip():
            text = item.toolTip()
            return (item.row(), item.column(), text), text, self.visualItemRect(item)
        return None


class ImmediateTooltipTree(_ImmediateTooltipMixin, QTreeWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._init_hover(None)

    def _tooltip_target(self, pos):
        item = self.itemAt(pos)
        column = self.columnAt(pos.x())
        if item is not None and column >= 0 and item.toolTip(column):
            text = item.toolTip(column)
            return (id(item), column, text), text, self.visualItemRect(item)
        return None
