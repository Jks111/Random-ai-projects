"""Pure grouping, local calendar boundaries, and privacy-safe exports."""
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, date, time, timedelta, timezone
from pathlib import Path
import csv
import json


@dataclass(frozen=True)
class Meter:
    used: float
    stamp: float
    reset: int | None
    baseline: float | None = None
    minutes: int = 300
    account: str = ''

    @property
    def name(self):
        return '5h' if self.minutes==300 else 'Weekly'

    def change(self):
        if self.baseline is None:
            return '—'
        delta = round(self.used-self.baseline,6)
        return f'{delta:+g}%' if delta else '0%'

    def cell(self):
        return f'{self.change()}\n{self.span()}'

    def span(self):
        if self.baseline is None:
            return f'{self.used:g}%'
        return f'{self.baseline:g}% → {self.used:g}%'

    def detail(self):
        when = datetime.fromtimestamp(self.stamp).strftime('%d %b %H:%M')
        change = 'Change unavailable' if self.baseline is None else self.change()
        return f'{self.name} used  ·  {self.span()}  ·  {change}  ·  Last reading {when}'


def account_meters(db, minutes=300):
    """Partition both current readings and consecutive-task baselines by account."""
    readings = db.execute("""SELECT q.used,q.stamp,q.reset,q.turn,t.owner,t.root,t.started,
        coalesce(m.account,s.account,'') AS account
        FROM quota q LEFT JOIN turns t ON t.id=q.turn
        LEFT JOIN thread_accounts s ON s.owner=t.owner
        LEFT JOIN task_accounts m ON m.root=t.root
        WHERE q.minutes=? ORDER BY q.stamp,q.pos""",(minutes,))
    by_account = {}
    tasks, previous, crossed = {}, {}, set()
    for r in readings:
        account = r['account']
        latest = Meter(r['used'],r['stamp'],r['reset'],minutes=minutes,account=account)
        by_account[account] = latest
        if not r['turn'] or r['turn']!=r['root']:
            continue
        root = r['root']
        prior = tasks.get(root)
        if prior is None:
            # A previous task days ago would include unrelated work in the gap.
            candidate = previous.get((account,r['owner']))
            if candidate and 0<=r['started']-candidate.stamp<=300:
                prior = candidate
        baseline = None
        if (prior and prior.reset and latest.reset and abs(prior.reset-latest.reset)<=5
                and prior.reset>latest.stamp and prior.used<=latest.used):
            baseline = prior.baseline if root in tasks else prior.used
            if baseline is None and root in tasks and root not in crossed:
                baseline = prior.used
        elif root in tasks:
            crossed.add(root)
        tasks[root] = Meter(latest.used,latest.stamp,latest.reset,baseline,minutes,account)
        previous[account,r['owner']] = latest
    return by_account,tasks


def meters(db, minutes=300):
    readings,tasks = account_meters(db,minutes)
    return (next(iter(readings.values())) if len(readings)==1 else None),tasks


def window_tokens(db, meter, now):
    """Local responses in the account's active reset window, independent of filters."""
    if not meter or not meter.account or not meter.reset or meter.minutes!=300:
        return None
    start = meter.reset - meter.minutes*60
    if not (start <= now < meter.reset and meter.stamp <= now):
        return None
    return db.execute("""SELECT coalesce(sum(total),0) FROM account_activity
        WHERE account=? AND stamp>=? AND stamp<=?""",
        (meter.account,start,now)).fetchone()[0]


def account_labels(db):
    return {r['id']:r['nickname'] or f"Account {r['number']}" for r in
            db.execute('SELECT * FROM accounts ORDER BY number')}


def assign_task(db, root, account):
    with db:
        if account is None:
            db.execute('DELETE FROM task_accounts WHERE root=?',(root,))
        else:
            if account and not db.execute('SELECT 1 FROM accounts WHERE id=?',(account,)).fetchone():
                raise ValueError('Unknown account')
            db.execute('INSERT OR REPLACE INTO task_accounts VALUES(?,?)',(root,account))


def midnight(day):
    return datetime.combine(day, time.min).timestamp()


def interval(days, today=None):
    today = today or date.today()
    return (midnight(today-timedelta(days=days-1)) if days else 0,
            midnight(today+timedelta(days=1)))


def rows_for(db, start, end):
    return db.execute('SELECT * FROM account_activity WHERE stamp>=? AND stamp<? ORDER BY stamp DESC,id',
                      (start,end)).fetchall()


def groups(rows, field):
    grouped = defaultdict(list)
    for r in rows:
        grouped[field(r) if callable(field) else r[field]].append(r)
    return grouped


def amount(rows, column='total'):
    return sum(r[column] or 0 for r in rows)


def fmt(n):
    return f'{n:,}' if n is not None else '—'


def count(rows, field):
    return amount(rows,field) if all(r[field] is not None for r in rows) else None


def breakdown(rows):
    inp, cache, out, reason, writes = [count(rows,k) for k in ('inp','cached','outp','reasoning','writes')]
    return [('Input',fmt(inp)), ('Cached input',fmt(cache)),
            ('Uncached input',fmt(inp-cache if None not in (inp,cache) else None)),
            ('Input cached',f'{cache/inp:.1%}' if inp and cache is not None else '—'),
            ('Cache writes',fmt(writes)), ('Output',fmt(out)), ('Reasoning',fmt(reason)),
            ('Other output',fmt(out-reason if None not in (out,reason) else None)),
            ('Responses',fmt(len(rows))), ('Mean / response',fmt(round(amount(rows)/len(rows)) if rows else None)),
            ('Largest response',fmt(max((r['total'] for r in rows),default=None))),
            ('Threads',fmt(len(groups(rows,'owner'))))]


def model_name(rows):
    main = [r for r in rows if r['role']=='Main'] or rows
    models = list(dict.fromkeys(r['actual'] for r in reversed(main)))
    if len(models)>1:
        return f'{models[0]} +{len(models)-1}'
    return models[0] if models else 'Unknown'


def export(path, rows):
    """Export the exact filtered response set. Never include chat or raw identifiers."""
    def record(r):
        return dict(task=r['root'][:12], project=(r['project'] or 'unknown')[:12],
                    account=(r['account'] or 'unknown')[:12],account_source=r['account_source'],
                    response=r['id'][:12], time_local=datetime.fromtimestamp(r['stamp']).astimezone().isoformat(),
                    time_utc=datetime.fromtimestamp(r['stamp'],timezone.utc).isoformat(),
                    model=r['actual'], model_source=r['provenance'], role=r['role'], effort=r['effort'],
                    **{k:r[k] for k in ('total','inp','cached','outp','reasoning','writes')})
    data = [record(r) for r in rows]
    if Path(path).suffix.lower() == '.json':
        Path(path).write_text(json.dumps(data,indent=2),encoding='utf8')
    else:
        with open(path,'w',encoding='utf-8-sig',newline='') as f:
            if data:
                writer = csv.DictWriter(f, fieldnames=data[0].keys())
                writer.writeheader()
                for item in data:
                    writer.writerow({k:("'"+v if isinstance(v,str) and v.lstrip().startswith(
                        ('=','+','-','@')) else v) for k,v in item.items()})
