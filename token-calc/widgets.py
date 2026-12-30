"""Small native Qt widgets shared by the dashboard and inspectors."""
from datetime import datetime
from PySide6.QtCore import Qt, QRectF, Signal
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPixmap, QPen
from PySide6.QtWidgets import (QApplication,QWidget,QLabel,QFrame,QVBoxLayout,QHBoxLayout,
    QTableWidget,QTableWidgetItem,QAbstractItemView,QHeaderView,QPushButton,QToolTip,QComboBox)
from reports import fmt, amount, breakdown, groups

R = Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
L = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
COLORS = {}


def theme(dark):
    bg, paper, ink, mute, edge, green, light, tint, purple = (
        ('#131a20','#1c252c','#eaf1f4','#a6b8bf','#34424a','#57d8b8','#357f72','#203f3c','#b3a5ff')
        if dark else
        ('#f4f7f8','#ffffff','#152931','#597079','#dee7e9','#087662','#83d5c1','#e0f5ef','#7961c7'))
    COLORS.update(bg=bg,paper=paper,ink=ink,mute=mute,edge=edge,green=green,light=light,tint=tint,purple=purple)
    QApplication.instance().setStyleSheet(f"""
        QWidget {{color:{ink};font: 10pt "Segoe UI";}}
        QMainWindow,QDialog,QWidget#base {{background:{bg}}}
        QFrame#card,QFrame#header {{background:{paper};border:1px solid {edge};border-radius:14px;}}
        QFrame#header {{border:0;border-bottom:1px solid {edge};border-radius:0}}
        QLabel {{background:transparent;border:none;}}
        QLabel#brand {{font:700 15pt "Segoe UI";letter-spacing:-.7px}}
        QLabel#title {{font:600 14pt "Segoe UI";}}
        QLabel#eyebrow {{color:{mute};font:600 9pt "Segoe UI";letter-spacing:1px}}
        QLabel#muted,QCheckBox {{color:{mute};font:9.5pt "Segoe UI"}}
        QLabel#num {{font:600 25pt "Segoe UI";letter-spacing:-1px}}
        QLabel#value {{font:600 12pt "Segoe UI"}}
        QLabel#good {{color:{green};font:600 10pt "Segoe UI"}}
        QLineEdit,QComboBox,QDateEdit,QPushButton,QToolButton {{
          padding:6px 12px;border:1px solid {edge};background:{paper};border-radius:7px;min-height:20px}}
        QComboBox {{padding-right:22px;}}
        QComboBox::drop-down {{border:0;width:24px;}}
        QComboBox QAbstractItemView,QMenu {{background:{paper};color:{ink};selection-background-color:{tint};selection-color:{ink};padding:4px;}}
        QPushButton:disabled {{color:{mute};background:{bg}}}
        QPushButton:hover,QToolButton:hover,QPushButton:checked,QMenu::item:selected {{background:{tint};color:{green};}}
        QPushButton:focus,QComboBox:focus,QLineEdit:focus,QToolButton:focus,QCheckBox:focus {{border:1px solid {green}}}
        QPushButton#tab {{border:0;padding:7px 12px;background:transparent;color:{mute};font-weight:600;}}
        QPushButton#tab:checked,QPushButton#tab:hover {{background:{tint};color:{green}}}
        QPushButton#tab:focus {{border:1px solid {green}}}
        QPushButton#primary {{background:#087662;color:white;font-weight:600;border:0}}
        QPushButton#primary:hover {{background:#095d51;}}
        QTableWidget,QTableView,QHeaderView {{background:{paper};border:0;outline:0;gridline-color:{edge};}}
        QTableWidget::item {{padding:5px;border-bottom:1px solid {edge}}}
        QTableWidget::item:selected,QTableWidget::item:hover {{background:{tint};color:{ink};}}
        QHeaderView::section {{background:{bg};padding:8px 6px;border:0;color:{mute};font:600 9pt "Segoe UI";}}
        QToolTip {{color:{ink};background:{paper};border:1px solid {edge};padding:5px}}
        QScrollBar:vertical {{width:10px;background:{bg};}}
        QScrollBar::handle:vertical {{background:{edge};border-radius:4px;min-height:24px;}}
        QScrollBar::add-line:vertical,QScrollBar::sub-line:vertical {{height:0}}
    """)


def icon():
    pm = QPixmap(128,128)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor('#087662'))
    p.drawRoundedRect(2,2,124,124,30,30)
    for i,h in enumerate([36,76,54]):
        p.setBrush(QColor('#96f5d6' if i==2 else '#ffffff'))
        p.drawRoundedRect(29+i*26,101-h,18,h,6,6)
    p.end()
    return QIcon(pm)


def label(text='', style='', wrap=False):
    w = QLabel()
    w.setTextFormat(Qt.TextFormat.PlainText)
    w.setText(str(text))
    w.setObjectName(style)
    w.setWordWrap(wrap)
    return w


def button(text, fn, style=''):
    w = QPushButton(text)
    w.setObjectName(style)
    w.clicked.connect(fn)
    w.setCursor(Qt.CursorShape.PointingHandCursor)
    return w


def box(parent=None, horizontal=False, pad=0, gap=10):
    layout = (QHBoxLayout if horizontal else QVBoxLayout)(parent)
    layout.setContentsMargins(pad,pad,pad,pad)
    layout.setSpacing(gap)
    return layout


def card(layout, pad=18, stretch=0, horizontal=False):
    f = QFrame()
    f.setObjectName('card')
    layout.addWidget(f, stretch)
    return box(f,horizontal,pad)


def table(parent):
    t = QTableWidget()
    t.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    t.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
    t.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    t.setShowGrid(False)
    t.verticalHeader().hide()
    t.verticalHeader().setDefaultSectionSize(43)
    t.setWordWrap(False)
    t.horizontalHeader().setHighlightSections(False)
    t.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
    parent.addWidget(t,1)
    return t


def fill(t, headers, widths, rows, numeric=(), emphasis=()):
    old = t.verticalScrollBar().value()
    t.setUpdatesEnabled(False)
    t.clear()
    t.setColumnCount(len(headers))
    t.setHorizontalHeaderLabels(headers)
    t.setRowCount(len(rows))
    for j,w in enumerate(widths):
        t.horizontalHeaderItem(j).setTextAlignment(R if j in numeric else L)
        t.horizontalHeader().setSectionResizeMode(j,QHeaderView.ResizeMode.Interactive if w else QHeaderView.ResizeMode.Stretch)
        if w:
            t.setColumnWidth(j,w)
    for i,row in enumerate(rows):
        for j,value in enumerate(row):
            item = QTableWidgetItem(str(value))
            item.setTextAlignment(R if j in numeric else L)
            if j in emphasis:
                f = QFont(t.font())
                f.setWeight(QFont.Weight.DemiBold)
                item.setFont(f)
                if j in numeric:
                    item.setForeground(QColor(COLORS['green']))
            t.setItem(i,j,item)
    t.verticalScrollBar().setValue(old)
    t.setUpdatesEnabled(True)


class Picker(QComboBox):
    def paintEvent(self,event):
        super().paintEvent(event)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        x,y = self.width()-14,self.height()//2
        p.setPen(QPen(QColor(COLORS['mute']),1.6))
        p.drawLine(x-4,y-2,x,y+2)
        p.drawLine(x,y+2,x+4,y-2)
        p.end()


class Trend(QWidget):
    picked = Signal(int)

    def __init__(self):
        super().__init__()
        self.bins = []
        self.selected = None
        self.setMouseTracking(True)
        self.setMinimumSize(250,126)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAccessibleName('Usage trend. Select a period to filter the table.')

    def set_bins(self,bins,selected):
        self.bins, self.selected = bins,selected
        self.update()

    def paintEvent(self, event):
        if not self.bins:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        span = self.width()/len(self.bins)
        w,h = min(span*.64,42),self.height()-27
        high = max(1,max(b[1] for b in self.bins))
        painter.setPen(QColor(COLORS['edge']))
        for ratio in [0,.5,1]:
            painter.drawLine(0,int(h*ratio),self.width(),int(h*ratio))
        step = max(1,round(46/span))
        for i,(name,total,fresh,cache,out,_) in enumerate(self.bins):
            painter.setOpacity(1 if self.selected in (None,i) else .28)
            x,y = span*(i+.5),h
            for value,color in ((fresh,'green'),(cache,'light'),(out,'purple')):
                height = h*value/high
                y -= height
                painter.fillRect(QRectF(x-w/2,y,w,height),QColor(COLORS[color]))
            painter.setOpacity(1)
            if i%step==0 or i==self.selected:
                if self.selected is not None and i!=self.selected and abs(i-self.selected)*span<38:
                    continue
                painter.setPen(QColor(COLORS['green' if self.selected==i else 'mute']))
                painter.drawText(QRectF(max(0,min(self.width()-54,x-27)),h+3,54,23),
                                 Qt.AlignmentFlag.AlignCenter,name)
        painter.end()

    def index(self,e):
        return min(len(self.bins)-1,int(e.position().x()*len(self.bins)/self.width()))

    def mousePressEvent(self,e):
        if self.bins:
            self.picked.emit(self.index(e))

    def mouseMoveEvent(self,e):
        if self.bins:
            _,total,fresh,cache,out,name = self.bins[self.index(e)]
            QToolTip.showText(e.globalPosition().toPoint(),f'{name}\n{total:,} recorded tokens',self)


def metrics(layout,rows):
    for i,(key,value) in enumerate(breakdown(rows)):
        cell = box(gap=1)
        cell.addWidget(label(key,'muted'))
        cell.addWidget(label(value,'value'))
        layout.addLayout(cell,i//4,i%4)
