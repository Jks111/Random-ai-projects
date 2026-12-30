import os
import json
os.environ['QT_QPA_PLATFORM']='offscreen'
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from PySide6.QtWidgets import QApplication
from PySide6.QtTest import QSignalSpy, QTest
from TokenCalc import Dashboard
from inspectors import Task, Coverage, AccountNames
from reports import assign_task
from test_ledger import task, response, meta, SECRET, row, NOW
from ledger import key,project_key
from monitor import read_names


class DesktopTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_project_paths_and_shared_roots(self):
        with TemporaryDirectory() as name:
            home = Path(name)
            (home/'.codex-global-state.json').write_text(json.dumps({
                'local-projects':{
                    'a':{'name':'Design','rootPaths':['C:/common','C:/design']},
                    'b':{'name':'Operations','rootPaths':['C:/common']}},
                'thread-project-assignments':{'host':{'projectId':'b'}}}))
            (home/'session_index.jsonl').write_text('{"id":"host","thread_name":"Chat title"}\n{')
            names,chats,assigned,roots = read_names(home,{})
            self.assertEqual(chats[key('host')],'Chat title')
            self.assertEqual(names[assigned[key('host')]],'Operations')
            self.assertEqual(names[roots[project_key('C:/design')]],'Design')
            self.assertIsNone(roots[project_key('C:/common')])

    def test_worker_tasks_filters_and_privacy(self):
        with TemporaryDirectory() as name:
            folder = Path(name)
            source = folder/'sessions'
            source.mkdir()
            index = folder/'session_index.jsonl'
            index.write_text(json.dumps({'id':'host','thread_name':'First chat'})+'\n')
            path = source/'rollout-alpha.jsonl'
            reset = int(NOW.timestamp())+3600
            def sample(pct):
                return row('event_msg',type='token_count',rate_limits={
                    'primary':dict(window_minutes=300,used_percent=pct*2,resets_at=reset),
                    'secondary':dict(window_minutes=10080,used_percent=pct,resets_at=reset+3600)})
            path.write_bytes(meta(creator_account_id='demo')+task()+response('1',120)+sample(3)+sample(6)+task('b',model='second')+
                             response('2',50,'b',model=None))
            win = Dashboard(folder/'test.db',source,False)
            try:
                win.show()
                self.app.processEvents()
                self.assertEqual(win.total.text(),'0')
                win.worker.start()
                self.wait(lambda:win.total.text()=='170' and 'Checked' in win.health.text())
                self.assertEqual(win.listing.rowCount(),2)
                self.assertEqual(win.allowances['Weekly'][0].text(),'Weekly used  6%')
                self.assertEqual(win.allowances['5h'][0].text(),'5h used  12%')
                self.assertIn('+3%',win.listing.item(win.keys.index(key('a')),7).text())
                self.assertIn('+6%',win.listing.item(win.keys.index(key('a')),6).text())
                self.assertIn('First chat',win.listing.item(0,0).text())
                self.assertEqual(win.listing.item(0,1).text(),'plan')
                self.assertEqual(win.project.itemText(1),'plan')
                (folder/'.codex-global-state.json').write_text(json.dumps({
                    'local-projects':{'p':{'name':'Custom project','rootPaths':[]}},
                    'thread-project-assignments':{'host':{'projectId':'p'}}}))
                with index.open('a') as f:
                    f.write(json.dumps({'id':'host','thread_name':'Updated chat'})+'\n')
                win.refresh()
                self.wait(lambda:win.project.itemText(1)=='Custom project')
                self.assertIn('Updated chat',win.listing.item(0,0).text())
                self.assertEqual(win.listing.item(0,1).text(),'Custom project')
                self.assertEqual(win.listing.item(win.keys.index(key('b')),2).text(),'second')
                win.reveal.setChecked(True)
                self.wait(lambda:len(win.prompts)==2)
                self.assertIn(SECRET,win.listing.item(0,0).text())
                win.search.setText('updated chat')
                win.render()
                self.assertEqual(win.total.text(),'170')
                win.reveal.setChecked(False)
                self.assertNotIn(SECRET,win.listing.item(0,0).text())
                self.assertIn('Updated chat',win.listing.item(0,0).text())
                self.assertEqual(win.listing.item(0,1).text(),'Custom project')
                win.model.setCurrentIndex(win.model.findData('second'))
                win.render()
                self.assertEqual(win.total.text(),'50')
                win.model.setCurrentIndex(0)
                win.render()
                for mode in ('Models','Statistics','Projects','Tasks'):
                    win.switch(mode)
                    self.assertTrue(win.listing.rowCount())
                win.toggle_theme()
                win.change_range(3)
                win.select_bin(0)
                win.reset_scope()
                dlg = Task(win,key('a'),[r for r in win.rows if r['root']==key('a')],'Example')
                dlg.show_calls()
                self.assertEqual(dlg.table.rowCount(),1)
                dlg.close()
                Coverage(win).close()
                with path.open('ab') as f:
                    f.write(response('3',60,'b'))
                win.refresh()
                self.wait(lambda:win.total.text()=='230')
                self.assertEqual(win.listing.rowCount(),2)
            finally:
                win.shutdown()
                win.close()

    def test_account_filter_alias_and_correction(self):
        with TemporaryDirectory() as name:
            folder=Path(name)
            source=folder/'sessions'
            source.mkdir()
            reset=int(NOW.timestamp())+3600
            for tid,owner,aid,n,pct in [('a','first','one',100,12),('b','second','two',80,47),('c','legacy',None,40,90)]:
                data=meta(owner,creator_account_id=aid)+task(tid)+response(tid,n,tid,owner)
                data+=row('event_msg',type='token_count',rate_limits={'primary':dict(
                    window_minutes=300,used_percent=pct,resets_at=reset)})
                (source/f'rollout-{tid}.jsonl').write_bytes(data)
            win=Dashboard(folder/'test.db',source,False)
            try:
                win.show()
                win.worker.start()
                self.wait(lambda:win.total.text()=='220' and 'Checked' in win.health.text())
                first,second = key('account:one'),key('account:two')
                dlg=AccountNames(win)
                dlg.fields[first].setText('Primary')
                dlg.fields[second].setText('Other')
                dlg.save()
                win.switch('Accounts')
                self.assertEqual(win.listing.rowCount(),3)
                self.assertEqual(win.listing.item(win.keys.index(first),5).text(),'100')
                self.assertEqual(win.listing.item(win.keys.index(second),5).text(),'80')
                self.assertEqual(win.listing.item(win.keys.index(''),5).text(),'—')
                win.inspect(win.keys.index(first),0)
                self.assertEqual(win.total.text(),'100')
                self.assertEqual(win.allowances['5h'][0].text(),'5h used  12%')
                self.assertIn('Primary',win.listing.item(0,0).text())
                task_dialog=Task(win,key('a'),win.visible,'A')
                task_dialog.assignment.setCurrentIndex(task_dialog.assignment.findData(second))
                task_dialog.change_account()
                self.assertEqual(win.total.text(),'0')
                win.account.setCurrentIndex(win.account.findData(second))
                win.render()
                self.assertEqual(win.total.text(),'180')
                assign_task(win.db,key('a'),None)
                win.load()
                self.assertEqual(win.total.text(),'80')
                self.assertEqual(win.allowances['5h'][0].text(),'5h used  47%')
                win.account.setCurrentIndex(win.account.findData(''))
                win.render()
                self.assertEqual(win.total.text(),'40')
                self.assertEqual(win.allowances['5h'][0].text(),'5h used  —')
            finally:
                win.shutdown()
                win.close()

    def wait(self,condition):
        for _ in range(250):
            self.app.processEvents()
            if condition():
                return
            QTest.qWait(20)
        self.fail('Background operation timed out')
