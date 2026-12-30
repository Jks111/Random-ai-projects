import csv
import json
import sqlite3
import tempfile
import unittest
from compression import zstd
from datetime import datetime, timedelta, timezone
from pathlib import Path
from ledger import connect, ingest, discover, key, coverage, usage, preview
from reports import Meter, window_tokens
from reports import breakdown, rows_for, interval, amount, groups, model_name, export, meters, account_meters, account_labels, assign_task


NOW = datetime.now(timezone.utc)
SECRET = "prompt-secret-1234"


def row(kind, stamp=NOW, **payload):
    return (json.dumps(dict(timestamp=stamp.isoformat(), type=kind, payload=payload),
                       separators=(',',':'))+'\n').encode()


def meta(owner='host', **kwargs):
    return row('session_meta',id=owner,cwd='C:/private-secret/plan',**kwargs)


def task(tid='a', root=None, model='demo', trigger='composer'):
    return (row('event_msg',type='task_started',turn_id=tid,root_turn_id=root or tid,
                turn_attribution={'turn_trigger':trigger})+
            row('turn_context',turn_id=tid,model=model,effort='high')+
            row('event_msg',type='item_completed',turn_id=tid,
                item=dict(type='UserMessage',content=[dict(text=SECRET)])))


def response(rid,n,tid='a',owner='host',root=None,model='demo',stamp=NOW):
    return row('token_usage_record',stamp,response_id=rid,thread_id=owner,turn_id=tid,
               root_turn_id=root or tid,model=model,
               usage=dict(total_tokens=n,input_tokens=n-10,output_tokens=10,
                          cached_input_tokens=n//2,reasoning_output_tokens=3))


def snap(total):
    return row('event_msg',type='token_count',info={'total_token_usage':{'total_tokens':total}})


class LedgerTests(unittest.TestCase):
    def test_change_labels_and_active_window(self):
        reset=int(NOW.timestamp())+3600
        account=key('account:mine')
        now=NOW.timestamp()
        meter=Meter(39,now,reset,26,300,account)
        self.assertEqual(meter.cell(),'+13%\n26% → 39%')
        self.assertIn('+13%',meter.detail())
        self.assertEqual(Meter(2,now,reset,2).change(),'0%')
        self.assertEqual(Meter(2.5,now,reset,2).change(),'+0.5%')
        self.assertEqual(Meter(2,now,reset).change(),'—')
        start=datetime.fromtimestamp(reset-18000,timezone.utc)
        self.path.write_bytes(meta(creator_account_id='mine')+task()+
            response('before',100,stamp=start-timedelta(seconds=1))+
            response('first',150,stamp=start)+response('current',90,stamp=NOW)+
            response('future',60,stamp=NOW+timedelta(seconds=5)))
        self.scan()
        self.assertEqual(window_tokens(self.db,meter,now),240)
        self.assertIsNone(window_tokens(self.db,meter,reset))
        self.assertIsNone(window_tokens(self.db,None,now))
        self.assertIsNone(window_tokens(self.db,Meter(39,now,reset,26,10080,account),now))

    def test_account_backfill_mixed_tasks_and_private_export(self):
        self.path.write_bytes(meta(creator_account_id='private-id-A')+task()+response('1',120))
        child = self.folder/'rollout-child.jsonl.zst'
        child.write_bytes(zstd.compress(meta('child',creator_account_id='private-id-B',parent_thread_id='host')+
            task('c','a','review','guardian_review')+response('2',40,'c','child','a','review')))
        rows = self.scan()
        self.assertEqual(len(account_labels(self.db)),2)
        with self.db:
            self.db.execute('DELETE FROM thread_accounts')
        rows = self.scan()
        self.assertEqual(sorted(amount(rs) for rs in groups(rows,'account').values()),[40,120])
        a = key('account:private-id-A')
        with self.db:
            self.db.execute("UPDATE accounts SET nickname='Secret alias' WHERE id=?",(a,))
        assign_task(self.db,key('a'),a)
        rows = self.scan(force=True)
        self.assertEqual({r['account'] for r in rows},{a})
        self.assertEqual(amount(rows),160)
        self.assertEqual(account_labels(self.db)[a],'Secret alias')
        self.assertEqual({r['account_source'] for r in rows},{'Manual'})
        assign_task(self.db,key('a'),None)
        rows = self.scan()
        self.assertEqual(len(groups(rows,'account')),2)
        report=self.folder/'export.json'
        export(report,rows)
        self.assertNotIn('private-id-',report.read_text())
        self.assertNotIn('Secret alias',report.read_text())
        self.assertNotIn('private-id-',str(list(self.db.iterdump())))

    def test_switched_chat_never_compares_different_accounts(self):
        reset=int(NOW.timestamp())+1000
        def sample(n):
            return row('event_msg',type='token_count',rate_limits={
                'primary':dict(window_minutes=300,used_percent=n,resets_at=reset),
                'secondary':dict(window_minutes=10080,used_percent=n,resets_at=reset+90000)})
        self.path.write_bytes(meta(creator_account_id='a')+task()+sample(5)+sample(8)+
            task('b')+sample(60)+sample(65))
        (self.folder/'rollout-b.jsonl').write_bytes(meta('other',creator_account_id='b'))
        self.scan()
        assign_task(self.db,key('b'),key('account:b'))
        for minutes in (300,10080):
            latest,history=account_meters(self.db,minutes)
            self.assertEqual(latest[key('account:a')].used,8)
            self.assertEqual(latest[key('account:b')].used,65)
            self.assertEqual(history[key('b')].change(),'+5%')
            self.assertEqual(history[key('b')].account,key('account:b'))

    def test_weekly_and_five_hour_independent(self):
        reset = int(NOW.timestamp())+1000
        def rate(short,week,short_reset=reset,week_reset=reset+60000):
            return row('event_msg',type='token_count',rate_limits={'limit_id':'codex',
                'secondary':dict(window_minutes=300,used_percent=short,resets_at=short_reset),
                'primary':dict(window_minutes=10080,used_percent=week,resets_at=week_reset)})
        self.path.write_bytes(meta()+task()+response('1',120)+rate(8,1)+rate(26,4)+
            task('b')+rate(30,4)+rate(1,5,reset+18000)+task('c')+
            rate(2,5,reset+18000)+rate(3,0,reset+18000,reset+604800))
        for force in [False,False,True]:
            self.assertEqual(amount(self.scan(force)),120)
            short,weekly = meters(self.db)[1],meters(self.db,10080)[1]
            self.assertEqual(short[key('a')].change(),'+18%')
            self.assertEqual(weekly[key('a')].change(),'+3%')
            self.assertEqual(short[key('b')].change(),'—')
            self.assertEqual(weekly[key('b')].change(),'+1%')
            self.assertEqual(short[key('c')].change(),'+2%')
            self.assertEqual(weekly[key('c')].change(),'—')
            self.assertEqual(self.db.execute('SELECT count(*) FROM quota').fetchone()[0],12)

    def test_prior_version_quota_migration(self):
        self.db.close()
        with sqlite3.connect(self.folder/'index.sqlite') as old:
            old.execute('DROP TABLE quota')
            old.execute('CREATE TABLE quota(file,pos,turn,stamp,used,reset,PRIMARY KEY(file,pos))')
            old.execute("INSERT INTO quota VALUES('absent',1,'task',100,20,500)")
            old.execute("INSERT INTO quota_scanned VALUES('absent')")
        old.close()
        self.db=connect(self.folder/'index.sqlite')
        self.assertEqual(meters(self.db)[0].used,20)
        self.assertIsNone(meters(self.db,10080)[0])
        self.assertFalse(self.db.execute('SELECT * FROM quota_scanned').fetchall())

    def test_quota_history_and_resets(self):
        reset = int(NOW.timestamp())+1000
        def rate(pct,end=reset,window=300):
            return row('event_msg',type='token_count',rate_limits={'limit_id':'codex',
                'primary':dict(used_percent=pct,window_minutes=window,resets_at=end)})
        data = (meta()+task()+response('1',120)+rate(0)+rate(8)+task('b')+rate(9)+rate(26)+
                task('c')+rate(35)+rate(2,reset+18000)+rate(4,reset+18000)+rate(80,window=10080))
        self.path.write_bytes(data)
        self.scan()
        latest,history=meters(self.db)
        self.assertEqual(latest.used,4)
        self.assertEqual(history[key('a')].span(),'0% → 8%')
        self.assertEqual(history[key('b')].span(),'8% → 26%')
        self.assertEqual(history[key('c')].span(),'4%')
        with self.db:
            self.db.execute('DELETE FROM quota_scanned')
            self.db.execute('DELETE FROM quota')
        self.assertEqual(amount(self.scan()),120)
        self.assertEqual(meters(self.db),(latest,history))

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.path = self.folder/'rollout-test.jsonl'
        self.db = connect(self.folder/'index.sqlite')
        self.addCleanup(lambda:self.db.close())

    def scan(self,force=False):
        for fid,path in discover(self.folder).items():
            ingest(self.db,fid,path,force=force)
        return rows_for(self.db,0,NOW.timestamp()+3600)

    def test_identical_requests_distinct_and_nested_counts(self):
        self.path.write_bytes(meta()+task()+response('1',100)+task('b')+response('2',100,'b'))
        rows = self.scan()
        self.assertEqual(len(groups(rows,'root')),2)
        self.assertEqual(amount(rows),200)
        fields = dict(breakdown(rows))
        self.assertEqual(fields['Cached input'],'100')
        self.assertEqual(fields['Reasoning'],'6')
        self.assertEqual(fields['Other output'],'14')
        self.assertEqual(fields['Uncached input'],'80')
        self.assertEqual(fields['Cache writes'],'—')

    def test_replay_conflict_snapshots_restart_and_partial_tail(self):
        data = meta()+task()+response('1',100)+snap(100)+response('2',50)+snap(150)*2
        tail = response('3',80)
        self.path.write_bytes(data+tail[:50])
        self.assertEqual(amount(self.scan()),150)
        self.assertEqual(amount(self.scan(force=True)),150)
        self.db.close()
        self.db = connect(self.folder/'index.sqlite')
        with self.path.open('ab') as out:
            out.write(tail[50:]+response('1',100)+response('1',123)+snap(270))
        self.assertEqual(amount(self.scan()),230)
        r = coverage(self.db)[0]
        self.assertEqual((r['recorded'],r['snapshot'],r['conflicts'],r['repeats']),(230,270,1,1))
        self.assertEqual(amount(self.scan()),230)

    def test_fork_and_auto_review(self):
        self.path.write_bytes(meta()+task()+response('parent',100))
        (self.folder/'rollout-review.jsonl').write_bytes(meta('child',parent_thread_id='host')+
            task('c','a','review','guardian_review')+response('review-id',40,'c','child','a','review'))
        (self.folder/'rollout-fork.jsonl').write_bytes(meta('fork',forked_from_id='host')+
            meta()+response('parent',100)+task('f')+response('fork-id',20,'f','fork'))
        rows = self.scan()
        self.assertEqual(amount(rows),160)
        main = groups(rows,'root')[key('a')]
        self.assertEqual(amount(main),140)
        self.assertEqual(model_name(main),'demo')
        self.assertEqual(set(groups(main,'role')),{'Main','Auto review'})
        self.assertEqual(sum(r['skips'] for r in coverage(self.db)),1)

    def test_compression_rotation_and_deletion(self):
        data = meta()+task()+response('first',100)
        self.path.write_bytes(data)
        self.assertEqual(amount(self.scan()),100)
        compressed = self.folder/'rollout-test.jsonl.zst'
        compressed.write_bytes(zstd.compress(data))
        self.assertEqual(len(discover(self.folder)),1)
        self.path.unlink()
        self.assertEqual(amount(self.scan()),100)
        self.assertEqual(coverage(self.db)[0]['zipped'],1)
        compressed.unlink()
        self.assertEqual(amount(self.scan()),100)

    def test_incomplete_invalid_snapshot_only_and_unsupported(self):
        self.path.write_bytes(meta()+task()+snap(400)+b'{corrupt}\n'+response('',100)+
            row('token_usage_record',turn_id='a',thread_id='host',response_id='oops',
                usage=dict(total_tokens=5,input_tokens=6,output_tokens=0)))
        self.assertFalse(self.scan())
        check=coverage(self.db)[0]
        self.assertEqual((check['snapshot'],check['errors'],check['skips']),(400,2,1))
        for bad in (True,-1,2**64,'100'):
            with self.assertRaises(ValueError):
                usage({'total_tokens':bad})
        with self.assertRaises(ValueError):
            usage(dict(input_tokens=2,cached_input_tokens=3,total_tokens=10))
        self.assertEqual(usage(dict(total_tokens=25)),(25,None,None,None,None,None))

    def test_model_provenance_preview_privacy_and_export(self):
        self.path.write_bytes(meta()+task(model='selected')+response('secret-response',120,model=None)+
                              response('actual',50,model='other')+task('u',model=None)+
                              response('unknown',50,'u',model=None))
        rows = self.scan()
        self.assertEqual(set(groups(rows,'provenance')),{'Reported','Turn settings','Unknown'})
        self.assertEqual(set(groups(rows,'actual')),{'selected','other','Unknown'})
        pos = self.db.execute('SELECT prompt_pos FROM turns WHERE id=?',(key('a'),)).fetchone()[0]
        with self.path.open('rb') as f:
            self.assertEqual(preview(f,pos),SECRET)
        export(self.folder/'report.csv',rows)
        export(self.folder/'report.json',rows)
        with (self.folder/'report.csv').open(encoding='utf-8-sig') as file:
            self.assertEqual(sum(int(r['total']) for r in csv.DictReader(file)),220)
        self.assertEqual(sum(r['total'] for r in json.loads((self.folder/'report.json').read_text())),220)
        self.db.execute('PRAGMA wal_checkpoint(TRUNCATE)')
        for p in self.folder.iterdir():
            if p==self.path:
                continue
            for secret in [SECRET,b'private-secret'.decode(),'secret-response']:
                self.assertNotIn(secret.encode(),p.read_bytes())

    def test_rollback_and_replaced_file(self):
        self.path.write_bytes(meta()+task()+response('1',80))
        fid = next(iter(discover(self.folder)))
        with self.assertRaises(InterruptedError):
            ingest(self.db,fid,self.path,lambda:True)
        self.assertFalse(coverage(self.db))
        self.assertEqual(amount(self.scan()),80)
        self.path.write_bytes(meta()+task('b')+response('2',150,'b')+snap(150))
        self.assertEqual(amount(self.scan()),230)

    def test_local_midnight(self):
        start,end = interval(1)
        boundary = datetime.fromtimestamp(start,timezone.utc)
        self.path.write_bytes(meta()+task()+response('1',30,stamp=boundary-timedelta(seconds=1))+
                              response('2',70,stamp=boundary))
        self.scan()
        self.assertEqual(amount(rows_for(self.db,start,end)),70)
        self.assertEqual(amount(rows_for(self.db,0,start)),30)
