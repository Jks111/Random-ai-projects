"""A local, content-free ledger of Codex response usage."""
from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
from compression import zstd
from datetime import datetime
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS files (
 id TEXT PRIMARY KEY, size INTEGER, mtime INTEGER, pos INTEGER, zipped INTEGER,
 owner TEXT, project TEXT, child INTEGER, current_turn TEXT, snapshot INTEGER,
 thread_total INTEGER, errors INTEGER, skips INTEGER, repeats INTEGER, conflicts INTEGER
);
CREATE TABLE IF NOT EXISTS turns (
 id TEXT PRIMARY KEY, root TEXT, owner TEXT, project TEXT, started REAL, ended REAL,
 status TEXT, model TEXT, effort TEXT, trigger TEXT, child INTEGER,
 prompt_file TEXT, prompt_pos INTEGER, window INTEGER, context INTEGER
);
CREATE TABLE IF NOT EXISTS responses (
 id TEXT PRIMARY KEY, turn TEXT, stamp REAL, model TEXT,
 total INTEGER, inp INTEGER, cached INTEGER, outp INTEGER, reasoning INTEGER, writes INTEGER
);
CREATE TABLE IF NOT EXISTS sightings (
 file TEXT, response TEXT, PRIMARY KEY(file,response)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS by_time ON responses(stamp);
CREATE INDEX IF NOT EXISTS by_turn ON responses(turn);
CREATE INDEX IF NOT EXISTS by_root ON turns(root);
CREATE INDEX IF NOT EXISTS by_response ON sightings(response);
CREATE TABLE IF NOT EXISTS preferences (name TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS accounts (
 number INTEGER PRIMARY KEY, id TEXT UNIQUE NOT NULL, nickname TEXT
);
CREATE TABLE IF NOT EXISTS thread_accounts (owner TEXT PRIMARY KEY, account TEXT);
CREATE TABLE IF NOT EXISTS task_accounts (root TEXT PRIMARY KEY, account TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS boundaries (file TEXT PRIMARY KEY, digest BLOB);
CREATE TABLE IF NOT EXISTS quota_scanned (file TEXT PRIMARY KEY);
CREATE VIEW IF NOT EXISTS activity AS
 SELECT r.*,t.root,t.owner,t.child,t.trigger,t.effort,t.started,t.ended,t.status,
 coalesce(a.project,t.project) AS project,
 coalesce(r.model,t.model,'Unknown') AS actual,
 CASE WHEN r.model IS NOT NULL THEN 'Reported'
      WHEN t.model IS NOT NULL THEN 'Turn settings' ELSE 'Unknown' END AS provenance,
 CASE WHEN t.trigger='guardian_review' THEN 'Auto review'
      WHEN t.child THEN 'Subagent' WHEN t.root!=t.id THEN 'Linked'
      ELSE 'Main' END AS role
 FROM responses r JOIN turns t ON r.turn=t.id LEFT JOIN turns a ON a.id=t.root;
CREATE VIEW IF NOT EXISTS account_activity AS
 SELECT a.*,coalesce(m.account,s.account,'') AS account,
 CASE WHEN m.account IS NOT NULL THEN 'Manual'
      WHEN s.account IS NOT NULL THEN 'Chat creator' ELSE 'Unknown' END AS account_source
 FROM activity a LEFT JOIN thread_accounts s ON s.owner=a.owner
 LEFT JOIN task_accounts m ON m.root=a.root;
"""
QUOTA_SCHEMA = """CREATE TABLE IF NOT EXISTS quota (
 file TEXT, pos INTEGER, turn TEXT, stamp REAL, used REAL, reset INTEGER,
 minutes INTEGER NOT NULL, PRIMARY KEY(file,pos,minutes)
) WITHOUT ROWID"""
FIELDS = ('total_tokens','input_tokens','cached_input_tokens','output_tokens',
          'reasoning_output_tokens','cache_write_input_tokens')
MAX_LINE = 16 * 1024 * 1024
# Skip parsing large unrelated tool output only when the leading fields are canonical.
HEADER = re.compile(rb'^\{"timestamp":"[^"\\]+",(?:"ordinal":\d+,)?"type":"([a-z_]+)","payload":\{(?:"type":"([a-z_]+)")?')
EVENTS = {b'task_started', b'task_complete', b'turn_aborted', b'token_count',
          b'item_completed', b'user_message'}
KINDS = {b'session_meta', b'turn_context', b'token_usage_record', b'event_msg'}


def connect(path):
    db = sqlite3.connect(path, timeout=15)
    db.row_factory = sqlite3.Row
    db.execute('PRAGMA journal_mode=WAL')
    db.executescript(SCHEMA)
    with db:
        db.execute('BEGIN IMMEDIATE')
        columns = {r['name'] for r in db.execute('PRAGMA table_info(quota)')}
        if columns and 'minutes' not in columns:
            # Preserve five-hour history even if the original rollout is gone.
            db.execute('ALTER TABLE quota RENAME TO old_quota')
            db.execute(QUOTA_SCHEMA)
            db.execute('INSERT INTO quota SELECT *,300 FROM old_quota')
            db.execute('DROP TABLE old_quota')
            db.execute('DELETE FROM quota_scanned')
        else:
            db.execute(QUOTA_SCHEMA)
        db.execute('CREATE INDEX IF NOT EXISTS quota_by_time ON quota(minutes,stamp)')
    return db


def key(value):
    if not isinstance(value, str) or not value:
        return None
    return hashlib.blake2b(value.encode(), digest_size=16).hexdigest()


def register_owner(db, meta):
    """Only the first session header identifies this thread, even in a fork."""
    owner = key(meta.get('id'))
    creator = meta.get('creator_account_id')
    if not owner:
        return
    account = key('account:'+creator) if isinstance(creator,str) and creator.strip() else None
    if account:
        db.execute('INSERT OR IGNORE INTO accounts(id) VALUES(?)',(account,))
    db.execute("""INSERT INTO thread_accounts(owner,account) VALUES(?,?)
        ON CONFLICT(owner) DO UPDATE SET account=coalesce(thread_accounts.account,excluded.account)""",
        (owner,account))


def label(value):
    if isinstance(value, str) and re.fullmatch(r'[\w./:+ -]{1,120}', value):
        return value


def project_key(cwd):
    return key(os.path.normcase(os.path.normpath(cwd))) if isinstance(cwd, str) and cwd else None


def number(n):
    return n if type(n) is int and 0 <= n < 2**63 else None


def usage(data):
    if not isinstance(data, dict):
        raise ValueError
    v = tuple(data.get(k) for k in FIELDS)
    if v[0] is None or any(n is not None and number(n) is None for n in v):
        raise ValueError
    total, inp, cached, out, reason, writes = v
    if (inp or 0) + (out or 0) > total or (None not in (inp,out) and inp+out != total):
        raise ValueError
    if (cached or 0) > (total if inp is None else inp) or (reason or 0) > (total if out is None else out):
        raise ValueError
    return v


def open_log(path):
    return zstd.open(path, 'rb') if path.suffix == '.zst' else path.open('rb')


def message(payload):
    item = payload.get('item') or {}
    if payload.get('type') == 'user_message':
        return payload.get('message') or ''
    if item.get('type') == 'UserMessage':
        return ' '.join(x.get('text','') for x in item.get('content',[]) if isinstance(x,dict))
    return ''


def preview(file, position):
    """Only invoked after the user enables previews. Never stored in SQLite."""
    file.seek(position)
    row = json.loads(file.readline(MAX_LINE))
    text = message(row['payload'])
    return ' '.join(text.split())[:120]


def discover(folder):
    """Never descend into symlinks or junctions. Prefer plain during rotation."""
    if not folder.is_dir():
        raise FileNotFoundError
    found = {}
    def fail(exc):
        raise exc
    for parent, dirs, names in folder.walk(on_error=fail):
        dirs[:] = [d for d in dirs if not (parent/d).is_symlink() and not (parent/d).is_junction()]
        for name in names:
            if not name.startswith('rollout-') or not name.endswith(('.jsonl','.jsonl.zst')):
                continue
            path = parent/name
            if path.is_symlink():
                continue
            fid = key(name.removesuffix('.zst'))
            if fid not in found or name.endswith('.jsonl'):
                found[fid] = path
    return found


def boundary(file, pos):
    start = max(0, pos-1024)
    file.seek(start)
    return hashlib.blake2b(file.read(pos-start),digest_size=16).digest()


def ingest(db, fid, path, stop=lambda: False, force=False):
    """Commit a complete file increment and its cursor atomically."""
    stat = path.stat()
    zipped = int(path.suffix == '.zst')
    old = db.execute('SELECT * FROM files WHERE id=?',(fid,)).fetchone()
    # Backfill existing databases from headers only, without replaying token history.
    registered = False
    if old and old['owner'] and not db.execute(
            'SELECT 1 FROM thread_accounts WHERE owner=?',(old['owner'],)).fetchone():
        with open_log(path) as stream:
            try:
                header = json.loads(stream.readline(MAX_LINE))
            except (ValueError,RecursionError):
                header = None
        if isinstance(header,dict) and header.get('type')=='session_meta':
            meta = header.get('payload')
            if isinstance(meta,dict) and key(meta.get('id'))==old['owner']:
                with db:
                    register_owner(db,meta)
                registered = True
    # Older installs have response checkpoints but no historical quota readings.
    if old and not db.execute('SELECT 1 FROM quota_scanned WHERE file=?',(fid,)).fetchone():
        force = True
    if old and not force and (old['size'], old['mtime'], old['zipped']) == (
            stat.st_size, stat.st_mtime_ns, zipped):
        return registered
    append = old and not force and not zipped and not old['zipped'] and stat.st_size > old['size']
    if append:
        saved = db.execute('SELECT digest FROM boundaries WHERE file=?',(fid,)).fetchone()
        with path.open('rb') as current:
            append = saved and saved[0] == boundary(current, old['pos'])
    state = dict(old) if append else dict(id=fid, pos=0, owner=None, project=None, child=0,
        current_turn=None, snapshot=None, thread_total=None, errors=0, skips=0, repeats=0,
        conflicts=0)
    state.update(size=stat.st_size, mtime=stat.st_mtime_ns, zipped=zipped)
    with db, open_log(path) as file:
        if append:
            file.seek(state['pos'])
        else:
            db.execute('DELETE FROM sightings WHERE file=?',(fid,))
            db.execute('DELETE FROM quota WHERE file=?',(fid,))
        while True:
            if stop():
                raise InterruptedError
            offset = state['pos']
            raw = file.readline(MAX_LINE)
            if not raw:
                break
            if len(raw) == MAX_LINE and not raw.endswith(b'\n'):
                header = HEADER.match(raw)
                while raw and not raw.endswith(b'\n'):
                    raw = file.readline(MAX_LINE)
                if raw:
                    state['pos'] = file.tell()
                    if not header or header.group(1) in KINDS:
                        state['errors'] += 1
                    continue
                break
            if not raw.endswith(b'\n') and not zipped:
                break
            state['pos'] += len(raw)
            match = HEADER.match(raw)
            if match:
                kind, event = match.groups()
                if kind not in KINDS or (kind == b'event_msg' and event and event not in EVENTS):
                    continue
                if event == b'item_completed' and b'"UserMessage"' not in raw:
                    continue
            try:
                row = json.loads(raw)
                if not isinstance(row, dict):
                    raise ValueError
                process(db, state, row, offset)
            except (ValueError, KeyError, TypeError, AttributeError, RecursionError, OverflowError):
                state['errors'] += 1
        if not zipped:
            db.execute('INSERT OR REPLACE INTO boundaries VALUES(?,?)',
                       (fid,boundary(file,state['pos'])))
        db.execute('INSERT OR IGNORE INTO quota_scanned VALUES(?)',(fid,))
        db.execute("""INSERT OR REPLACE INTO files VALUES
            (:id,:size,:mtime,:pos,:zipped,:owner,:project,:child,:current_turn,
             :snapshot,:thread_total,:errors,:skips,:repeats,:conflicts)""",state)
    return True


def process(db, s, row, offset):
    kind = row.get('type')
    if kind not in ('session_meta','event_msg','turn_context','token_usage_record'):
        return
    p = row['payload']
    if kind == 'session_meta':
        if not s['owner']:
            s['owner'] = key(p['id'])
            register_owner(db,p)
            s['project'] = project_key(p.get('cwd'))
            s['child'] = int(bool(p.get('parent_thread_id') or
                isinstance(p.get('source'),dict) and 'subagent' in p['source']))
        return
    event = p.get('type') if kind == 'event_msg' else kind
    if event not in ('task_started','task_complete','turn_aborted','turn_context',
                     'token_count','item_completed','user_message','token_usage_record'):
        return
    tid = key(p.get('turn_id')) or s['current_turn']
    if event == 'token_count':
        info = p.get('info') or {}
        val = number((info.get('total_token_usage') or {}).get('total_tokens'))
        if val is not None:
            s['snapshot'] = val
        ctx = number((info.get('last_token_usage') or {}).get('total_tokens'))
        if ctx is not None and tid:
            db.execute('UPDATE turns SET context=?, window=coalesce(?,window) WHERE id=?',
                       (ctx,number(info.get('model_context_window')),tid))
        rate = p.get('rate_limits') or {}
        if rate.get('limit_id') in (None,'codex'):
            for bucket in ('primary','secondary'):
                limit = rate.get(bucket) or {}
                used,reset = limit.get('used_percent'),number(limit.get('resets_at'))
                minutes = limit.get('window_minutes')
                if minutes not in (300,10080) or type(used) not in (int,float) or not 0<=used<=100:
                    continue
                stamp = datetime.fromisoformat(row['timestamp'])
                if stamp.tzinfo is not None:
                    db.execute('INSERT OR REPLACE INTO quota VALUES(?,?,?,?,?,?,?)',
                               (s['id'],offset,tid,stamp.timestamp(),used,reset,minutes))
        return
    if event in ('item_completed','user_message'):
        if tid and message(p).strip():
            db.execute("""UPDATE turns SET prompt_file=?,prompt_pos=?
                          WHERE id=? AND owner=? AND prompt_pos IS NULL""",
                       (s['id'],offset,tid,s['owner']))
        return
    if not tid or not s['owner']:
        raise ValueError
    stamp = datetime.fromisoformat(row['timestamp'])
    if stamp.tzinfo is None:
        raise ValueError
    when = stamp.timestamp()
    root = key(p.get('root_turn_id'))
    if event == 'token_usage_record':
        rid = key(p.get('response_id'))
        if not rid or not key(p.get('turn_id')) or key(p.get('thread_id')) != s['owner']:
            s['skips'] += 1
            return
        values = usage(p.get('usage'))
        previous = db.execute('SELECT turn,total,inp,cached,outp,reasoning,writes FROM responses WHERE id=?',
                              (rid,)).fetchone()
        if previous:
            if tuple(previous) != (tid,*values):
                s['conflicts'] += 1
                return
            s['repeats'] += int(db.execute('SELECT 1 FROM sightings WHERE file=? AND response=?',
                                           (s['id'],rid)).fetchone() is not None)
    if event in ('turn_context','task_started'):
        s['current_turn'] = tid
    db.execute("""INSERT OR IGNORE INTO turns(id,root,owner,project,started,child,status)
                  VALUES(?,?,?,?,?,?,'Open')""",
               (tid,root or tid,s['owner'],s['project'],when,s['child']))
    if root and root != tid:
        db.execute('UPDATE turns SET root=? WHERE id=? AND owner=?',(root,tid,s['owner']))
    if event == 'task_started':
        trigger = label((p.get('turn_attribution') or {}).get('turn_trigger'))
        db.execute('UPDATE turns SET trigger=?,started=?,window=? WHERE id=? AND owner=?',
                   (trigger,when,number(p.get('model_context_window')),tid,s['owner']))
    elif event == 'turn_context':
        db.execute("""UPDATE turns SET model=coalesce(?,model),effort=coalesce(?,effort),
                      project=coalesce(?,project) WHERE id=? AND owner=?""",
                   (label(p.get('model')),label(p.get('effort')),project_key(p.get('cwd')),tid,s['owner']))
    elif event in ('task_complete','turn_aborted'):
        db.execute('UPDATE turns SET ended=?,status=? WHERE id=? AND owner=?',
                   (when,'Complete' if event=='task_complete' else 'Stopped',tid,s['owner']))
    elif event == 'token_usage_record':
        if not previous:
            db.execute('INSERT INTO responses VALUES(?,?,?,?,?,?,?,?,?,?)',
                       (rid,tid,when,label(p.get('model')),*values))
        db.execute('INSERT OR IGNORE INTO sightings VALUES(?,?)',(s['id'],rid))
        s['thread_total'] = number((p.get('thread_token_usage') or {}).get('total_tokens'))


def coverage(db):
    return db.execute("""SELECT f.*,sum(r.total) recorded,count(r.id) n FROM files f
        LEFT JOIN sightings s ON f.id=s.file LEFT JOIN responses r ON s.response=r.id
        GROUP BY f.id ORDER BY f.mtime DESC""").fetchall()
