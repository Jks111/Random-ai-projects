"""TokenCalc desktop entry point."""
from __future__ import annotations

import os
import sys
from pathlib import Path
from datetime import datetime, date, timedelta

from PySide6.QtCore import Qt, QDate, QLockFile, QTimer
from PySide6.QtWidgets import (QApplication,QMainWindow,QWidget,QComboBox,QLineEdit,QFrame,
    QCheckBox,QFileDialog,QMenu,QMessageBox,QSystemTrayIcon,QDialog,QDateEdit,QDialogButtonBox)
from PySide6.QtGui import QGuiApplication

from ledger import connect
from monitor import Monitor
from reports import (interval, midnight, rows_for, fmt, amount, breakdown, groups, count,
                     model_name, export, account_meters, account_labels, window_tokens)
from widgets import box, card, label, button, table, fill, theme, icon, Trend, Picker, COLORS
from inspectors import Task, Coverage, AccountNames


class Dashboard(QMainWindow):
    def __init__(self,dbpath,source,start=True):
        super().__init__()
        self.db = connect(dbpath)
        self.worker = Monitor(source,dbpath)
        self.setWindowTitle('TokenCalc  ·  Codex usage')
        self.resize(1110,805)
        self.setMinimumSize(945,670)
        self.day = date.today()
        self.start,self.end = interval(1)
        self.rows = []
        self.prompts,self.names = {},{}
        self.chats,self.assignments,self.roots = {},{},{}
        self.mode = 'Tasks'
        self.slot = None
        self.scope = None
        self.dark = QGuiApplication.styleHints().colorScheme()==Qt.ColorScheme.Dark
        self.tray = None
        self.make_ui()
        self.set_theme()
        self.make_tray()
        self.load()
        self.worker.progress.connect(self.progress)
        self.worker.checked.connect(self.checked)
        self.worker.failure.connect(self.failed)
        self.worker.titles.connect(self.receive_titles)
        self.worker.names.connect(self.receive_names)
        if start:
            self.worker.start()
        self.stopped = False

    def make_ui(self):
        base = QWidget()
        base.setObjectName('base')
        self.setCentralWidget(base)
        layout = box(base,gap=0)
        head = QFrame()
        head.setObjectName('header')
        layout.addWidget(head)
        bar = box(head,True)
        bar.setContentsMargins(23,13,23,13)
        mark = label()
        mark.setPixmap(icon().pixmap(32,32))
        bar.addWidget(mark)
        bar.addWidget(label('TokenCalc','brand'))
        bar.addSpacing(8)
        bar.addWidget(label('Codex  /  This PC','muted'))
        bar.addStretch()
        self.health = label('Looking for local history…','muted')
        bar.addWidget(self.health)
        self.health.setMinimumWidth(90)
        bar.addWidget(button('Coverage',lambda:Coverage(self).exec()))
        self.options = button('Settings',self.settings)
        bar.addWidget(self.options)
        body = box(pad=22,gap=15)
        layout.addLayout(body,1)
        tools = box(horizontal=True)
        body.addLayout(tools)
        tools.addWidget(label('Token usage','title'))
        tools.addStretch()
        self.dates = Picker()
        self.dates.addItems(['Today','Last 7 days','Last 30 days','All history','Custom dates…'])
        self.dates.setAccessibleName('Time range')
        self.date_idx = 0
        self.dates.activated.connect(self.change_range)
        tools.addWidget(self.dates)
        self.account = Picker()
        self.account.setAccessibleName('Filter by account')
        self.account.setFixedWidth(150)
        self.account.activated.connect(self.reset_scope)
        tools.addWidget(self.account)
        self.project = Picker()
        self.model = Picker()
        for w,title in [(self.project,'All projects'),(self.model,'All models')]:
            w.addItem(title,None)
            w.setAccessibleName(title)
            w.setFixedWidth(154)
            w.activated.connect(self.reset_scope)
            tools.addWidget(w)
        self.savebtn = button('Export',lambda:self.save(self.visible))
        tools.addWidget(self.savebtn)
        hero = card(body,18,horizontal=True)
        summary = box(gap=5)
        hero.addLayout(summary,4)
        summary.addWidget(label('RECORDED TOKENS','eyebrow'))
        self.total = label('0','num')
        summary.addWidget(self.total)
        self.sub = label('','muted',True)
        summary.addWidget(self.sub)
        self.allowances = {}
        for name in ('5h','Weekly'):
            quota = box(horizontal=True,gap=8)
            percent = label(name+' used  —','good')
            reset_time = label('','muted')
            self.allowances[name] = percent,reset_time
            quota.addWidget(percent)
            quota.addStretch()
            quota.addWidget(reset_time)
            summary.addLayout(quota)
        self.parts = []
        for title in ['Uncached input','Cached input','Output']:
            line = box(horizontal=True,gap=6)
            summary.addLayout(line)
            swatch = label('●')
            value = label()
            self.parts.append((swatch,value))
            line.addWidget(swatch)
            line.addWidget(label(title,'muted'))
            line.addStretch()
            line.addWidget(value)
        hero.addSpacing(18)
        chart = box(gap=4)
        hero.addLayout(chart,7)
        chart_top = box(horizontal=True)
        self.chart_label = label('','muted')
        chart_top.addWidget(self.chart_label)
        chart_top.addStretch()
        self.reset = button('Clear selection',self.reset_scope,'tab')
        chart_top.addWidget(self.reset)
        chart.addLayout(chart_top)
        self.trend = Trend()
        self.trend.picked.connect(self.select_bin)
        chart.addWidget(self.trend)
        listing = card(body,14,1)
        tabs = box(horizontal=True,gap=4)
        listing.addLayout(tabs)
        self.tabs = {}
        for title in ('Tasks','Accounts','Projects','Models','Statistics'):
            b = button(title,lambda checked=False,m=title:self.switch(m),'tab')
            b.setCheckable(True)
            tabs.addWidget(b)
            self.tabs[title] = b
        tabs.addStretch()
        self.rename = button('Name accounts',self.name_accounts)
        tabs.addWidget(self.rename)
        self.reveal = QCheckBox('Show prompt previews')
        self.reveal.setToolTip('Display short local previews in memory until disabled or closed. Exports omit them.')
        self.reveal.toggled.connect(self.show_names)
        tabs.addWidget(self.reveal)
        tabs.addSpacing(8)
        self.search = QLineEdit()
        self.search.setClearButtonEnabled(True)
        self.search.setPlaceholderText('Find a chat or task…')
        self.search.setFixedWidth(176)
        self.debounce = QTimer(self)
        self.debounce.setSingleShot(True)
        self.debounce.timeout.connect(self.reset_scope)
        self.search.textChanged.connect(lambda:self.debounce.start(180))
        tabs.addWidget(self.search)
        self.hint = label('','muted',True)
        listing.addWidget(self.hint)
        self.listing = table(listing)
        self.listing.setAccessibleName('Recorded usage')
        self.listing.cellClicked.connect(self.inspect)
        self.listing.cellActivated.connect(self.activate)
        self.empty = label('','muted')
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        listing.addWidget(self.empty,1)
        self.tabs['Tasks'].setChecked(True)

    def set_theme(self):
        theme(self.dark)
        for (dot,_),k in zip(self.parts,['green','light','purple']):
            dot.setStyleSheet('color:'+COLORS[k]+';font-size:15px')
        self.trend.update()

    def make_tray(self):
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return
        tray = self.tray = QSystemTrayIcon(icon(),self)
        menu = QMenu(self)
        menu.addAction('Open TokenCalc',self.restore)
        self.pause_action = menu.addAction('Pause monitoring',self.pause)
        menu.addAction('Quit',QApplication.quit)
        tray.setContextMenu(menu)
        tray.activated.connect(lambda why:self.restore() if why==QSystemTrayIcon.ActivationReason.Trigger else None)
        tray.show()

    def restore(self):
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def settings(self):
        menu = QMenu(self)
        menu.addAction('Account names',self.name_accounts)
        menu.addAction('Resume monitoring' if self.worker.paused else 'Pause monitoring',self.pause)
        menu.addAction('Check now',lambda:self.refresh(False))
        menu.addAction('Use light theme' if self.dark else 'Use dark theme',self.toggle_theme)
        if self.tray:
            menu.addAction('Hide in system tray',self.hide)
        menu.addSeparator()
        menu.addAction('Source & privacy',self.privacy)
        menu.addAction('Quit',QApplication.quit)
        menu.exec(self.options.mapToGlobal(self.options.rect().bottomLeft()))

    def privacy(self):
        msg = QMessageBox(self)
        msg.setWindowTitle('Local data')
        msg.setTextFormat(Qt.TextFormat.PlainText)
        msg.setText(f"Read-only source\n{self.worker.base}\n\nLocal SQLite history\n{self.worker.dbpath}\n\n"
                    "The app indexes token counts, times, model settings and hashed IDs. Account attribution uses the saved chat creator unless you manually correct a task. Local account names and corrections stay in SQLite. Chat titles, project names and optional prompt previews stay in memory. The database is not encrypted.\n\nClosing exits. Use Settings → Hide in system tray to keep monitoring. Reopening imports saved work since the last check.")
        msg.exec()

    def toggle_theme(self):
        self.dark = not self.dark
        self.set_theme()
        self.render()

    def pause(self):
        self.worker.paused = not self.worker.paused
        self.health.setText('Paused · saved history' if self.worker.paused else 'Checking…')
        if self.tray:
            self.pause_action.setText('Resume monitoring' if self.worker.paused else 'Pause monitoring')
        self.worker.wakeup.set()

    def refresh(self,force=False):
        if self.worker.paused:
            self.pause()
        if force:
            self.worker.recheck.set()
        self.worker.wakeup.set()

    def progress(self,i,n):
        if not self.worker.paused:
            self.health.setText(f'Indexing {i:,} / {n:,} · partial')
            if i==1 or not self.rows:
                self.load()

    def checked(self,result):
        changed,n,failures = result
        if not self.worker.paused:
            now = datetime.now().strftime('%H:%M:%S')
            msg = f'{n:,} files · Checked {now}' if n else 'No files found · saved history'
            self.health.setText(f'{failures} unreadable · partial' if failures else msg)
        if date.today()!=self.day:
            self.day = date.today()
            if self.date_idx!=4:
                self.change_range(self.date_idx)
            changed=True
        if changed:
            self.load()
        else:
            self.display_meter()
            if self.mode=='Accounts':
                self.refresh_windows()

    def account_name(self,code):
        return self.accounts.get(code,'Unknown')

    def account_title(self,rows):
        keys = {r['account'] for r in rows}
        if len(keys)==1:
            return self.account_name(next(iter(keys)))
        return 'Partly unknown' if '' in keys else 'Mixed'

    def task_meter(self,history,root):
        meter = history.get(root)
        selected = self.account.currentData()
        if meter and selected in (None,meter.account):
            return meter

    def name_accounts(self):
        AccountNames(self).exec()

    @staticmethod
    def current_percent(meter):
        if meter and meter.reset and meter.stamp<=datetime.now().timestamp()<meter.reset:
            return f'{meter.used:g}%'
        return '—'

    def display_meter(self):
        code = self.account.currentData()
        if code is None and len(self.accounts)>1:
            for key,(percent,reset_time) in zip(self.accounts,self.allowances.values()):
                short = self.latest_meter.get(key)
                week = self.latest_week.get(key)
                name = self.account_name(key)
                percent.setText(name[:18]+'…' if len(name)>19 else name)
                reset_time.setText(f'5h {self.current_percent(short)}   ·   Week {self.current_percent(week)}')
                tip = name+'  ·  Select this account to see its reset times.'
                percent.setToolTip(tip)
                reset_time.setToolTip(tip)
            if len(self.accounts)>2:
                self.allowances['Weekly'][0].setText('More accounts')
                self.allowances['Weekly'][1].setText('See Accounts tab')
            return
        if code is None:
            code = next(iter(self.accounts),None)
        for name,readings in [('5h',self.latest_meter),('Weekly',self.latest_week)]:
            meter = readings.get(code) if code else None
            percent,reset_time = self.allowances[name]
            if self.current_percent(meter)!='—':
                reset = datetime.fromtimestamp(meter.reset).strftime('%d %b %H:%M')
                percent.setText(f'{name} used  {meter.used:g}%')
                reset_time.setText(f'Resets {reset}')
            else:
                percent.setText(f'{name} used  —')
                reset_time.setText('No current reading')
            tip = ('Account-wide reading saved '+datetime.fromtimestamp(meter.stamp).strftime('%d %b %H:%M')
                   if meter else 'Waiting for a saved Codex reading.')
            percent.setToolTip(tip)
            reset_time.setToolTip(tip)

    def failed(self,msg):
        self.health.setText(msg)

    def show_names(self,on):
        self.worker.previews = on
        if not on:
            self.prompts.clear()
            self.search.clear()
            self.load()
        else:
            self.reveal.setText('Loading previews…')
        self.worker.wakeup.set()
        if not on:
            self.reveal.setText('Show prompt previews')

    def receive_names(self,labels):
        self.names,self.chats,self.assignments,self.roots = labels
        self.load()

    def receive_titles(self,prompts):
        if self.reveal.isChecked():
            self.reveal.setText('Show prompt previews')
            self.prompts = prompts
            self.load()

    def project_title(self,k):
        return self.names.get(k) or 'Unknown folder'

    def task_title(self,k):
        return self.prompts.get(k) or self.task_names.get(k,'Linked task')

    def change_range(self,i):
        if i==4:
            dialog = QDialog(self)
            dialog.setWindowTitle('Custom dates')
            layout = box(dialog,pad=18)
            dates = []
            for name in ['From','Through']:
                layout.addWidget(label(name))
                w = QDateEdit(QDate.currentDate())
                w.setCalendarPopup(True)
                w.setDisplayFormat('dd MMM yyyy')
                layout.addWidget(w)
                dates.append(w)
            dates[0].dateChanged.connect(dates[1].setMinimumDate)
            buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok|QDialogButtonBox.StandardButton.Cancel)
            buttons.accepted.connect(dialog.accept)
            buttons.rejected.connect(dialog.reject)
            layout.addWidget(buttons)
            if not dialog.exec():
                self.dates.setCurrentIndex(self.date_idx)
                return
            a,b = [w.date().toPython() for w in dates]
            self.start,self.end=midnight(a),midnight(b+timedelta(days=1))
        else:
            self.start,self.end = interval([1,7,30,0][i])
        self.date_idx = i
        self.dates.setCurrentIndex(i)
        self.slot=None
        self.load()

    def load(self):
        self.accounts = account_labels(self.db)
        self.latest_meter,self.meters = account_meters(self.db)
        self.latest_week,self.weekly = account_meters(self.db,10080)
        self.recent = {r['account']:r for r in self.db.execute(
            """SELECT account,root,max(stamp) stamp FROM account_activity GROUP BY account""")}
        selected = self.account.currentData()
        self.account.clear()
        self.account.addItem('All accounts',None)
        for code,name in self.accounts.items():
            self.account.addItem(name,code)
        if '' in self.recent:
            self.account.addItem('Unknown','')
        self.account.setCurrentIndex(max(0,self.account.findData(selected)))
        self.task_names = {}
        owners = {}
        for r in self.db.execute("""SELECT id,owner,started,
                row_number() OVER (PARTITION BY owner ORDER BY started,id) num
                FROM turns WHERE id=root"""):
            owners[r['id']] = r['owner']
            chat = self.chats.get(r['owner']) or datetime.fromtimestamp(r['started']).strftime('%d %b %Y %H:%M')
            self.task_names[r['id']] = f"Task {r['num']}  ·  {chat}"
        self.rows = []
        for row in rows_for(self.db,self.start,self.end):
            owner = owners.get(row['root'],row['owner'])
            project = self.assignments.get(owner) or self.roots.get(row['project'])
            self.rows.append(dict(row,project=project) if project else row)
        for w,field,display in [(self.project,'project',self.project_title),(self.model,'actual',str)]:
            choice,title = w.currentData(),w.itemText(0)
            w.clear()
            w.addItem(title,None)
            keys = {r[field] for r in self.rows}
            for k in sorted(keys,key=display):
                w.addItem(display(k),k or '')
            w.setCurrentIndex(max(0,w.findData(choice)))
        if self.tray:
            today = self.db.execute('SELECT sum(total) FROM responses WHERE stamp>=? AND stamp<?',interval(1)).fetchone()[0]
            self.tray.setToolTip(f"TokenCalc · {fmt(today or 0)} tokens today")
        self.render()

    def reset_scope(self,*args):
        self.slot=None
        self.render()

    def select_bin(self,index):
        self.slot=None if self.slot==index else index
        self.render()

    def switch(self,mode):
        self.mode=mode
        for name,b in self.tabs.items():
            b.setChecked(mode==name)
        self.listing.verticalScrollBar().setValue(0)
        self.draw_table()

    def render(self):
        self.display_meter()
        code = self.account.currentData()
        project,model = self.project.currentData(),self.model.currentData()
        q = self.search.text().strip().casefold()
        rows = [r for r in self.rows if (project is None or (r['project'] or '')==project)
                and (model is None or r['actual']==model)
                and (code is None or r['account']==code)]
        if q:
            matches = {r['root'] for r in rows if q in
                       (self.task_names.get(r['root'],'')+' '+self.prompts.get(r['root'],'')+' '+r['root'][:6]+' '+self.project_title(r['project'])+' '+r['actual']).casefold()}
            rows = [r for r in rows if r['root'] in matches]
        start = datetime.fromtimestamp(self.start).date() if self.start else (
            datetime.fromtimestamp(rows[-1]['stamp']).date() if rows else self.day)
        end = datetime.fromtimestamp(self.end-1).date()
        days = (end-start).days+1
        active_hours = {datetime.fromtimestamp(r['stamp']).hour for r in rows} if days==1 else set()
        zoom_hour = next(iter(active_hours)) if len(active_hours)==1 else None
        if days==1:
            hours = True
            span = 1
            buckets = [[] for _ in range(12 if zoom_hour is not None else 24)]
        else:
            hours = False
            span = max(1,(days+29)//30)
            buckets = [[] for _ in range(max(1,(days+span-1)//span))]
        for r in rows:
            d = datetime.fromtimestamp(r['stamp'])
            index = d.hour if hours else (d.date()-start).days//span
            buckets[d.minute//5 if zoom_hour is not None else index].append(r)
        bins = []
        for i,rs in enumerate(buckets):
            if zoom_hour is not None:
                tick = f'{zoom_hour:02}:{i*5:02}'
                desc = f'{tick} – {zoom_hour:02}:{i*5+4:02}'
            elif hours:
                tick,desc = f'{i:02}h',f'{i:02}:00 – {i:02}:59'
            else:
                d = start+timedelta(days=i*span)
                tick,desc = d.strftime('%d %b'),d.strftime('%d %b %Y')
                if span>1:
                    desc += ' – '+min(end,d+timedelta(days=span-1)).strftime('%d %b %Y')
            cached,out = amount(rs,'cached'),amount(rs,'outp')
            bins.append((tick,amount(rs),amount(rs)-cached-out,cached,out,desc))
        if self.slot is not None and self.slot>=len(buckets):
            self.slot=None
        self.trend.set_bins(bins,self.slot)
        self.reset.setVisible(self.slot is not None)
        self.chart_label.setText(bins[self.slot][-1] if self.slot is not None else (
            start.strftime('%d %b %Y')+('  ·  5-minute intervals' if zoom_hour is not None else '  ·  Hourly') if hours else
            start.strftime('%d %b %Y')+'  –  '+end.strftime('%d %b %Y')))
        self.visible = rows if self.slot is None else buckets[self.slot]
        self.total.setText(fmt(amount(self.visible)))
        self.savebtn.setEnabled(bool(self.visible))
        self.sub.setText(f"{len(groups(self.visible,'root')):,} tasks   ·   {len(self.visible):,} responses")
        values = breakdown(self.visible)
        for (_,w),i in zip(self.parts,[2,1,5]):
            w.setText(values[i][1])
        self.draw_table()

    def draw_table(self):
        rs = self.visible
        t = self.listing
        comparing = self.mode=='Accounts'
        self.rename.setVisible(comparing)
        self.reveal.setVisible(not comparing)
        has_rows = bool(rs) or (comparing and bool(self.accounts or self.recent))
        t.setVisible(has_rows)
        self.empty.setVisible(not has_rows)
        self.empty.setText('No recorded responses in this selection')
        self.keys = []
        t.verticalHeader().setDefaultSectionSize(55 if self.mode=='Tasks' else 43)
        if self.mode=='Tasks':
            self.hint.setText('Select a task to change its account. A rise from 26% to 39% shows as +13%. Other chats can contribute to that change.')
            rows = []
            tasks = groups(rs,'root')
            for k,items in tasks.items():
                self.keys.append(k)
                stamp = items[0]['stamp']
                meter = self.task_meter(self.meters,k)
                week = self.task_meter(self.weekly,k)
                rows.append([self.task_title(k)+'\n'+self.account_title(items),self.project_title(items[0]['project']),model_name(items),
                    datetime.fromtimestamp(stamp).strftime('%d %b  %H:%M'),len(items),fmt(amount(items)),
                    meter.cell() if meter else '—',week.cell() if week else '—'])
            fill(t,['Prompt' if self.reveal.isChecked() else 'Task / chat','Project','Main model','Latest','Calls','Tokens','5h change','Weekly'],
                 [0,116,138,110,53,112,100,100],rows,(4,5,6,7),(0,5,6,7))
            for i,k in enumerate(self.keys):
                source = ', '.join(sorted({r['account_source'] for r in tasks[k]}))
                t.item(i,0).setToolTip(self.task_names.get(k,'Linked task')+'\n'+self.account_title(tasks[k])+' · '+source)
                t.item(i,1).setToolTip(t.item(i,1).text())
                for column,history in [(6,self.meters),(7,self.weekly)]:
                    meter = self.task_meter(history,k)
                    tip = (self.account_name(meter.account)+' · '+meter.detail() if meter
                           else 'No main task reading for this account.')
                    t.item(i,column).setToolTip(tip)
                t.item(i,2).setToolTip(' / '.join(sorted({r['actual']+' ('+r['provenance']+')' for r in tasks[k]})))
        elif comparing:
            self.hint.setText('Tokens follow your filters. 5h tokens count all local responses in each active window. The account meter can include other activity.')
            by_account = groups(rs,'account')
            rows = []
            for code in [*self.accounts]+([''] if '' in self.recent else []):
                if self.account.currentData() not in (None,code):
                    continue
                self.keys.append(code)
                recent = self.recent.get(code)
                items = by_account.get(code,[])
                last = self.task_title(recent['root']) if recent else '—'
                stamp = datetime.fromtimestamp(recent['stamp']).strftime('%d %b %H:%M') if recent else '—'
                rows.append([self.account_name(code),last,stamp,len(groups(items,'root')),fmt(amount(items)),
                             '—','—','—'])
            fill(t,['Account','Latest chat','Last seen','Tasks','Tokens','5h tokens','5h used','Weekly'],
                 [120,0,110,56,120,115,74,72],rows,(3,4,5,6,7),(0,4,5))
            self.refresh_windows(force=True)
            for i,row in enumerate(rows):
                t.item(i,0).setToolTip(row[0])
                t.item(i,1).setToolTip(row[1])
        elif self.mode in ('Projects','Models'):
            field = 'project' if self.mode=='Projects' else 'actual'
            self.hint.setText('Select a row to see its tasks. Model names come from response records or their turn settings.')
            rows = []
            for k,items in sorted(groups(rs,field).items(),key=lambda x:-amount(x[1])):
                self.keys.append(k)
                rows.append([self.project_title(k) if field=='project' else k,len(groups(items,'root')),len(items),
                             fmt(count(items,'inp')),fmt(count(items,'cached')),fmt(count(items,'outp')),fmt(amount(items))])
            fill(t,[self.mode[:-1],'Tasks','Calls','Input','Cached','Output','Tokens'],
                 [0,78,78,123,123,105,138],rows,(1,2,3,4,5,6),(0,6))
        else:
            self.hint.setText('Reasoning is part of output. Cached tokens are part of input. A dash indicates missing information.')
            detail = breakdown(rs)
            detail += [('Largest task in range',fmt(max((amount(g) for g in groups(rs,'root').values()),default=0))),
                       ('Active days',len(groups(rs,lambda r:datetime.fromtimestamp(r['stamp']).date()))),
                       ('Model from settings',sum(r['provenance']=='Turn settings' for r in rs)),
                       ('Unknown model',sum(r['actual']=='Unknown' for r in rs))]
            fill(t,['Metric','Value','Metric','Value'],[0,163,0,163],
                 [[*a,*b] for a,b in zip(detail[:8],detail[8:])],(1,3),(1,3))

    def refresh_windows(self,force=False):
        now = datetime.now().timestamp()
        for i,code in enumerate(self.keys):
            meter = self.latest_meter.get(code) if code else None
            weekly = self.latest_week.get(code) if code else None
            pct = self.current_percent(meter)
            if force or self.listing.item(i,6).text()!=pct:
                total = window_tokens(self.db,meter,now)
                item = self.listing.item(i,5)
                item.setText(fmt(total))
                if total is None:
                    item.setToolTip('No active five-hour window recorded for this account.')
                else:
                    start = datetime.fromtimestamp(meter.reset-18000).strftime('%d %b %H:%M')
                    end = datetime.fromtimestamp(meter.reset).strftime('%d %b %H:%M')
                    item.setToolTip(f'Local tokens recorded so far · {start} – {end}. The allowance has no fixed token equivalent.')
            self.listing.item(i,6).setText(pct)
            self.listing.item(i,7).setText(self.current_percent(weekly))

    def activate(self,i,j):
        if not QApplication.mouseButtons() and self.listing.hasFocus():
            self.inspect(i,j)

    def inspect(self,i,j):
        if i>=len(self.keys):
            return
        k = self.keys[i]
        if self.mode=='Tasks':
            rows = self.db.execute('SELECT * FROM account_activity WHERE root=? ORDER BY stamp DESC',(k,)).fetchall()
            name = self.task_names.get(k,'Linked task')
            title = self.listing.item(i,1).text()+'  /  '+name
            if self.prompts.get(k):
                title += '\n'+self.prompts[k]
            Task(self,k,rows,title).exec()
        else:
            combo = {'Projects':self.project,'Models':self.model,'Accounts':self.account}[self.mode]
            combo.setCurrentIndex(combo.findData(k or ''))
            self.switch('Tasks')
            self.render()

    def save(self,rows):
        path,kind = QFileDialog.getSaveFileName(self,'Export responses','TokenCalc','CSV (*.csv);;JSON (*.json)')
        if path:
            if not path.lower().endswith(('.csv','.json')):
                path += '.json' if 'JSON' in kind else '.csv'
            try:
                export(path,rows)
            except OSError:
                QMessageBox.warning(self,'Export failed','Choose a writable location and try again.')

    def shutdown(self):
        if self.stopped:
            return
        self.stopped=True
        self.worker.requestInterruption()
        self.worker.wakeup.set()
        self.worker.wait()
        if self.tray:
            self.tray.hide()
        self.db.close()


def main():
    verify = '--verify' in sys.argv
    if verify:
        os.environ['QT_QPA_PLATFORM']='offscreen'
    qt = QApplication(sys.argv)
    qt.setStyle('Fusion')
    qt.setWindowIcon(icon())
    qt.setApplicationName('TokenCalc')
    base = Path(os.environ.get('LOCALAPPDATA',Path.home()))/'TokenCalc'
    base.mkdir(exist_ok=True,parents=True)
    lock = QLockFile(str(base/'instance.lock'))
    if not lock.tryLock(100):
        QMessageBox.information(None,'TokenCalc','TokenCalc is already running. Check the system tray.')
        return 0
    source = Path(os.environ.get('CODEX_HOME',Path.home()/'.codex'))/'sessions'
    win = Dashboard(base/'usage.sqlite',source,start=False)
    qt.aboutToQuit.connect(win.shutdown)
    if verify:
        win.worker.checked.connect(lambda result:qt.exit(1 if result[2] else 0))
        win.worker.failure.connect(lambda reason:qt.exit(2))
        QTimer.singleShot(120000,lambda:qt.exit(3))
    else:
        win.show()
    win.worker.start()
    return qt.exec()


if __name__=='__main__':
    sys.exit(main())
