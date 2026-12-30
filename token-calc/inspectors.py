from datetime import datetime
from PySide6.QtWidgets import QDialog, QGridLayout, QLineEdit
from widgets import box, card, label, button, metrics, fill, table, Picker
from reports import fmt, groups, amount, count, assign_task
from ledger import coverage


def local(stamp):
    return datetime.fromtimestamp(stamp).strftime('%d %b %Y  %H:%M:%S')


class AccountNames(QDialog):
    def __init__(self,parent):
        super().__init__(parent)
        self.setWindowTitle('Account names · TokenCalc')
        self.resize(540,320)
        body = box(self,pad=20,gap=12)
        body.addWidget(label('Name your accounts','title'))
        body.addWidget(label('Use the most recent chat and time to identify each account. Names are saved only in TokenCalc. Leave a name blank to restore its default.','muted',True))
        self.fields = {}
        self.defaults = {}
        for r in parent.db.execute('SELECT * FROM accounts ORDER BY number').fetchall():
            account = r['id']
            default = f"Account {r['number']}"
            self.defaults[account] = default
            panel = card(body,12)
            line = box(horizontal=True)
            panel.addLayout(line)
            line.addWidget(label(default,'value'))
            edit = QLineEdit(r['nickname'] or '')
            edit.setMaxLength(32)
            edit.setPlaceholderText('Choose a local name')
            edit.setAccessibleName(default)
            line.addWidget(edit)
            self.fields[account] = edit
            recent = parent.recent.get(account)
            if recent:
                panel.addWidget(label(f"{local(recent['stamp'])}  ·  {parent.task_title(recent['root'])}",'muted',True))
            else:
                panel.addWidget(label('No recorded responses','muted'))
        self.error = label('','muted',True)
        body.addWidget(self.error)
        line = box(horizontal=True)
        body.addLayout(line)
        line.addStretch()
        line.addWidget(button('Cancel',self.reject))
        line.addWidget(button('Save names',self.save,'primary'))

    def save(self):
        used = {'all accounts','unknown','mixed','partly unknown'}
        updates = []
        for account,edit in self.fields.items():
            name = edit.text().strip()
            display = (name or self.defaults[account]).casefold()
            if display in used:
                self.error.setText('Choose different names for each account and avoid reserved labels.')
                return
            used.add(display)
            updates.append((name or None,account))
        db = self.parent().db
        with db:
            db.executemany('UPDATE accounts SET nickname=? WHERE id=?',updates)
        self.parent().load()
        self.accept()


class Task(QDialog):
    def __init__(self,parent,root,rows,title):
        super().__init__(parent)
        self.resize(965,765)
        self.setWindowTitle('Task details · TokenCalc')
        self.rows = rows
        body = box(self,pad=20,gap=12)
        top = box(horizontal=True)
        body.addLayout(top)
        top.addWidget(label('TASK  /  '+root[:6].upper(),'eyebrow'))
        top.addStretch()
        top.addWidget(button('Close',self.accept))
        body.addWidget(label(title,'title',True))
        meta = parent.db.execute('SELECT * FROM turns WHERE id=?',(root,)).fetchone()
        if meta:
            start,end = meta['started'],meta['ended']
            duration = f"  ·  {max(0,round(end-start)):,} seconds" if end else ''
            state = meta['status'] if end else 'No end recorded'
            subtitle = f"{local(start)}  ·  {state}{duration}  ·  {meta['model'] or 'Model unspecified'}"
            if meta['effort']:
                subtitle += '  ·  '+meta['effort']+' effort'
        else:
            subtitle = 'Root turn unavailable. Only linked responses are available.'
        body.addWidget(label(subtitle,'muted',True))
        account = box(horizontal=True)
        body.addLayout(account)
        self.root = root
        source = ', '.join(sorted({r['account_source'] for r in rows}))
        split = groups(rows,'account')
        description = parent.account_title(rows)+'  ·  '+source
        account.addWidget(label(description,'value',True))
        account.addStretch()
        self.assignment = Picker()
        self.assignment.setAccessibleName('Correct task account')
        self.assignment.addItem('Automatic · chat creator',None)
        for code,name in parent.accounts.items():
            self.assignment.addItem(name,code)
        self.assignment.addItem('Unknown','')
        existing = parent.db.execute('SELECT account FROM task_accounts WHERE root=?',(root,)).fetchone()
        if existing:
            self.assignment.setCurrentIndex(self.assignment.findData(existing[0]))
        account.addWidget(self.assignment)
        apply = button('Set task account',self.change_account)
        apply.setToolTip('Applies to all responses and linked work in this task. Choose Automatic to undo.')
        account.addWidget(apply)
        if len(split)>1:
            body.addWidget(label('   ·   '.join(f'{parent.account_name(code)}   {fmt(amount(items))} tokens'
                                                 for code,items in split.items()),'muted',True))
        for name,history in [('5h',parent.meters),('Weekly',parent.weekly)]:
            text = (parent.account_name(history[root].account)+'  ·  '+history[root].detail()
                    if root in history else f'{name} used  ·  No recorded reading')
            body.addWidget(label(text,'good',True))
        body.addWidget(label('Account-wide changes can include concurrent work. A dash means the change could not be measured.','muted',True))
        summary = card(body,16)
        main = [r for r in rows if r['role']=='Main']
        line = box(horizontal=True)
        summary.addLayout(line)
        line.addWidget(label(fmt(amount(rows)),'num'))
        line.addWidget(label('full task tokens','muted'))
        line.addStretch()
        line.addWidget(label(f"{fmt(amount(main))} main   +   {fmt(amount(rows)-amount(main))} linked",'good'))
        grid = QGridLayout()
        grid.setVerticalSpacing(8)
        summary.addLayout(grid)
        metrics(grid,rows)
        nav = box(horizontal=True)
        body.addLayout(nav)
        self.models = button('Models and roles',self.show_models,'tab')
        self.calls = button('Responses',self.show_calls,'tab')
        for b in (self.models,self.calls):
            b.setCheckable(True)
            nav.addWidget(b)
        nav.addStretch()
        nav.addWidget(button('Export task',lambda:parent.save(rows)))
        self.table = table(body)
        self.show_models()
        note = 'Full task across all dates and filters, as of opening. Cached input and reasoning are already included. A dash means unavailable.'
        if meta and meta['context'] is not None:
            note += f"  Last main context estimate {fmt(meta['context'])} / {fmt(meta['window'])}."
        body.addWidget(label(note,'muted',True))

    def change_account(self):
        assign_task(self.parent().db,self.root,self.assignment.currentData())
        self.parent().load()
        self.accept()

    def show_models(self):
        self.models.setChecked(True)
        self.calls.setChecked(False)
        data = []
        for (role,name,source),rs in groups(self.rows,lambda r:(r['role'],r['actual'],r['provenance'])).items():
            data.append([role,name,source,len(rs),fmt(count(rs,'inp')),fmt(count(rs,'outp')),fmt(amount(rs))])
        data.sort(key=lambda r:r[0]!='Main')
        fill(self.table,['Role','Model','Source','Calls','Input','Output','Tokens'],
             [108,0,120,64,111,93,115],data,(3,4,5,6),(1,6))

    def show_calls(self):
        self.calls.setChecked(True)
        self.models.setChecked(False)
        data = [[local(r['stamp']),self.parent().account_name(r['account']),r['actual'],r['role'],fmt(r['inp']),fmt(r['cached']),
                 fmt(r['outp']),fmt(r['reasoning']),fmt(r['total']),r['provenance'],r['id'][:10]]
                for r in self.rows]
        fill(self.table,['Local time','Account','Model','Role','Input','Cached','Output','Reasoning','Tokens','Source','Reference'],
             [172,120,160,103,84,86,79,90,90,126,112],data,(4,5,6,7,8),(8,))


class Coverage(QDialog):
    def __init__(self,parent):
        super().__init__(parent)
        self.resize(895,590)
        self.setWindowTitle('Coverage · TokenCalc')
        body = box(self,pad=20,gap=15)
        files = coverage(parent.db)
        n = len(files)
        empty = sum(not r['n'] for r in files)
        body.addWidget(label('Coverage & reconciliation','title'))
        body.addWidget(label(f"{n:,} indexed files   ·   {sum(r['zipped'] for r in files):,} compressed   ·   "
                            f"{empty:,} without response records   ·   {sum(r['repeats'] for r in files):,} repeats",'good',True))
        missing = parent.db.execute("""SELECT count(distinct root) FROM activity
            WHERE root NOT IN (SELECT id FROM turns)""").fetchone()[0]
        body.addWidget(label(f"{parent.health.text()}   ·   {missing} tasks without a local root turn. "
            "Saved counts survive file deletion. Ephemeral and unsaved work are outside this history.",'muted',True))
        data = []
        for r in files:
            total = r['recorded']
            issues = [f"{r[k]} {name}" for k,name in [('errors','unreadable'),('skips','unowned'),
                      ('conflicts','conflicts')] if r[k]]
            if total is None and r['snapshot'] is not None:
                issues.append('Snapshot only')
            for k,name in [('thread_total','Thread'),('snapshot','Snapshot')]:
                if total is not None and r[k] is not None and total != r[k]:
                    issues.append(f"{name} {r[k]-total:+,}")
            if issues:
                data.append([r['id'][:9],fmt(total),fmt(r['thread_total']),fmt(r['snapshot']),', '.join(issues)])
        body.addWidget(label(f'{len(data)} files to review','value'))
        fill(table(body),['File key','Recorded','Thread check','Snapshot','Difference or issue'],
             [112,112,126,116,0],data,(1,2,3))
        body.addWidget(label('The ledger counts each valid response ID once. Checks compare distinct responses in each file with its last running totals. A difference does not change the recorded sum. Snapshot-only files are excluded.','muted',True))
        bottom = box(horizontal=True)
        body.addLayout(bottom)
        bottom.addWidget(button('Recheck all files',lambda:(parent.refresh(True),self.accept())))
        bottom.addStretch()
        bottom.addWidget(button('Done',self.accept,'primary'))
