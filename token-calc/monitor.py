"""Background scanner. All writes happen on this thread."""
from __future__ import annotations

from collections import defaultdict
import json
from pathlib import Path
from threading import Event
import time

from PySide6.QtCore import QThread, Signal
from compression import zstd
from ledger import connect, discover, ingest, open_log, preview, project_key, key

IO_ERRORS = (OSError, EOFError, zstd.ZstdError, ValueError, KeyError, TypeError, AttributeError)


def clean_name(value):
    return ' '.join(value.split()) if isinstance(value,str) else ''


def read_names(home, folders):
    """Resolve UI labels only. The ledger and its keys stay unchanged."""
    chats, projects, assignments, roots = {}, {}, {}, {}
    index = home/'session_index.jsonl'
    state = home/'.codex-global-state.json'
    if index.is_file() and not index.is_symlink():
        with index.open('rb') as stream:
            for line in stream:
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if isinstance(row,dict):
                    owner = key(row.get('id'))
                    title = clean_name(row.get('thread_name'))
                    if owner and title:
                        chats[owner] = title
    if state.is_file() and not state.is_symlink():
        data = json.loads(state.read_bytes())
        for pid,project in (data.get('local-projects') or {}).items():
            if not isinstance(project,dict):
                continue
            name = clean_name(project.get('name'))
            if not name:
                continue
            code = key('project:'+pid)
            projects[code] = name
            for path in project.get('rootPaths') or []:
                folder = project_key(path)
                if folder:
                    # A shared folder alone cannot identify either project.
                    if folder in roots and roots[folder]!=code:
                        roots[folder] = None
                    else:
                        roots[folder] = code
        for tid,info in (data.get('thread-project-assignments') or {}).items():
            if isinstance(info,dict) and isinstance(info.get('projectId'),str):
                code = key('project:'+info['projectId'])
                if code in projects:
                    assignments[key(tid)] = code
    return {**folders,**projects}, chats, assignments, roots


def signatures(home):
    dates = []
    for path in (home/'session_index.jsonl',home/'.codex-global-state.json'):
        try:
            s = path.stat()
            dates.append((s.st_mtime_ns,s.st_size))
        except OSError:
            dates.append(None)
    return dates


class Monitor(QThread):
    progress = Signal(int,int)
    checked = Signal(object)
    titles = Signal(object)
    names = Signal(object)
    failure = Signal(str)

    def __init__(self, base, dbpath):
        super().__init__()
        self.base = base
        self.dbpath = dbpath
        self.wakeup = Event()
        self.paused = self.previews = False
        self.recheck = Event()

    def run(self):
        try:
            db = connect(self.dbpath)
            try:
                self.watch(db)
            finally:
                db.close()
        except Exception as exc:
            self.failure.emit('Monitor stopped · '+type(exc).__name__)

    def watch(self, db):
        first = True
        folders, prompts = {}, {}
        last_signature = last_labels = None
        previews_loaded = False
        while not self.isInterruptionRequested():
            if self.paused:
                self.wakeup.wait(2)
                self.wakeup.clear()
                continue
            try:
                files = discover(self.base)
                archive = self.base.parent/'archived_sessions'
                if self.base.name=='sessions' and archive.is_dir() and not archive.is_symlink() and not archive.is_junction():
                    files = {**discover(archive), **files}
            except OSError:
                self.failure.emit('Source unavailable · showing saved records')
                self.wakeup.wait(5)
                self.wakeup.clear()
                continue
            if first:
                try:
                    files = dict(sorted(files.items(),key=lambda x:x[1].stat().st_mtime,reverse=True))
                except OSError:
                    pass
            force = self.recheck.is_set()
            self.recheck.clear()
            failures, changed = 0, False
            last = 0
            for i,(fid,path) in enumerate(files.items()):
                if self.isInterruptionRequested():
                    return
                if self.paused:
                    break
                try:
                    changed |= ingest(db,fid,path,self.isInterruptionRequested,force)
                except InterruptedError:
                    return
                except IO_ERRORS:
                    failures += 1
                if (first or force) and time.monotonic()-last > .45:
                    self.progress.emit(i+1,len(files))
                    last = time.monotonic()
            if self.paused:
                continue
            before = len(folders)
            if first or changed or force:
                self.folder_names(db,files,folders)
            signature = signatures(self.base.parent)
            if signature != last_signature or len(folders)!=before or force:
                try:
                    labels = read_names(self.base.parent,folders)
                    last_signature = signature
                except IO_ERRORS:
                    labels = last_labels or (folders.copy(),{},{},{})
                if last_labels != labels:
                    self.names.emit(labels)
                    last_labels = labels
            if not self.paused:
                self.checked.emit((first or force or changed,len(files),failures))
                first = False
            if not self.previews:
                prompts.clear()
                previews_loaded = False
            elif not previews_loaded or changed or force:
                self.load_titles(db,files,prompts)
                if self.previews:
                    self.titles.emit(prompts.copy())
                    previews_loaded = True
            self.wakeup.wait(2)
            self.wakeup.clear()

    def folder_names(self, db, files, folders):
        for fid,project in db.execute('SELECT id,project FROM files WHERE project IS NOT NULL'):
            if self.isInterruptionRequested() or self.paused:
                return
            if project in folders or fid not in files:
                continue
            try:
                with open_log(files[fid]) as f:
                    header = json.loads(f.readline(2**22))
                    if header['type']=='session_meta':
                        cwd = header['payload'].get('cwd')
                        if cwd and project_key(cwd)==project:
                            folders[project] = Path(cwd).name or 'Root'
            except IO_ERRORS:
                continue

    def load_titles(self, db, files, prompts):
        # Read each compressed stream forwards once even when it contains many tasks.
        pending = defaultdict(list)
        for t in db.execute("""SELECT id,prompt_file,prompt_pos FROM turns
                               WHERE prompt_pos IS NOT NULL AND id=root ORDER BY prompt_pos"""):
            if t['id'] not in prompts:
                pending[t['prompt_file']].append((t['prompt_pos'],t['id']))
        for fid,entries in pending.items():
            if self.isInterruptionRequested() or not self.previews or self.paused:
                return
            try:
                with open_log(files[fid]) as f:
                    for offset,tid in entries:
                        if self.isInterruptionRequested() or not self.previews:
                            return
                        prompts[tid] = preview(f,offset)
            except IO_ERRORS:
                continue
