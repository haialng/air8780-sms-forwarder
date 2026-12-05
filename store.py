"""Commit SMS + delivery parts in one durable SQLite transaction before ACK."""
import datetime
import json
import os
import sqlite3
import time
from pathlib import Path

from notify import segments
from imessage import parts as imessage_parts


class Store:
    def __init__(self, path, provider='feishu', imessage_config=None):
        self.provider=provider
        self.imessage_config=imessage_config or {}
        path = Path(path)
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.db = sqlite3.connect(path, timeout=5)
        os.chmod(path, 0o600)
        self.db.execute('PRAGMA journal_mode=WAL')
        self.db.execute('PRAGMA synchronous=FULL')
        self.db.execute('PRAGMA fullfsync=ON')
        self.db.execute('PRAGMA checkpoint_fullfsync=ON')
        self.db.execute('PRAGMA foreign_keys=ON')
        self.db.executescript('''
        CREATE TABLE IF NOT EXISTS messages (
          device TEXT NOT NULL, mid TEXT NOT NULL, frame TEXT NOT NULL,
          stored TEXT NOT NULL, PRIMARY KEY(device, mid));
        CREATE TABLE IF NOT EXISTS deliveries (
          device TEXT NOT NULL, mid TEXT NOT NULL, part INTEGER NOT NULL,
          body TEXT NOT NULL, state TEXT NOT NULL DEFAULT 'pending',
          attempts INTEGER NOT NULL DEFAULT 0, due REAL NOT NULL DEFAULT 0,
          error TEXT, PRIMARY KEY(device, mid, part),
          FOREIGN KEY(device,mid) REFERENCES messages(device,mid));
        CREATE TABLE IF NOT EXISTS imessage_deliveries (
          device TEXT NOT NULL, mid TEXT NOT NULL, part INTEGER NOT NULL,
          recipient TEXT NOT NULL, account_id TEXT NOT NULL, body TEXT NOT NULL,
          state TEXT NOT NULL DEFAULT 'pending', attempts INTEGER NOT NULL DEFAULT 0,
          due REAL NOT NULL DEFAULT 0, error TEXT,
          PRIMARY KEY(device,mid,part),
          FOREIGN KEY(device,mid) REFERENCES messages(device,mid));
        CREATE TABLE IF NOT EXISTS imessage_tracking (
          device TEXT NOT NULL, mid TEXT NOT NULL, part INTEGER NOT NULL,
          started REAL, submitted REAL, checked REAL, native_guid TEXT, native_state TEXT,
          PRIMARY KEY(device,mid,part),
          FOREIGN KEY(device,mid,part) REFERENCES imessage_deliveries(device,mid,part));
        CREATE TABLE IF NOT EXISTS channel_alerts (
          key TEXT PRIMARY KEY, body TEXT NOT NULL, state TEXT NOT NULL DEFAULT 'pending',
          attempts INTEGER NOT NULL DEFAULT 0, due REAL NOT NULL DEFAULT 0, error TEXT);
        CREATE TABLE IF NOT EXISTS runtime_health (
          component TEXT PRIMARY KEY, status TEXT NOT NULL, checked REAL NOT NULL);
        CREATE TABLE IF NOT EXISTS imessage_native_observations (
          device TEXT NOT NULL, mid TEXT NOT NULL, part INTEGER NOT NULL,
          error INTEGER, matches INTEGER NOT NULL, checked REAL NOT NULL,
          PRIMARY KEY(device,mid,part));
        ''')

    def ingest(self, frame):
        raw = json.dumps(frame, ensure_ascii=False, sort_keys=True, separators=(',', ':'))
        device, mid = frame['device_id'], frame['message_id']
        stored = datetime.datetime.now(datetime.timezone.utc).isoformat()
        with self.db:
            old = self.db.execute('SELECT frame FROM messages WHERE device=? AND mid=?',
                                  (device, mid)).fetchone()
            if old:
                if old[0] != raw:
                    raise ValueError('message_id_collision')
            else:
                self.db.execute('INSERT INTO messages VALUES(?,?,?,?)', (device, mid, raw, stored))
                self.db.executemany('INSERT INTO deliveries(device,mid,part,body) VALUES(?,?,?,?)',
                                    [(device, mid, i, text) for i, text in
                                     enumerate(segments(frame, stored,self.provider))])
                cfg=self.imessage_config
                if cfg.get('enabled'):
                    self.db.executemany('''INSERT INTO imessage_deliveries
                        (device,mid,part,recipient,account_id,body) VALUES(?,?,?,?,?,?)''',
                        [(device,mid,i,cfg['recipient'],cfg['account_id'],body)
                         for i,body in enumerate(imessage_parts(frame,stored))])
        return not bool(old)

    def next_delivery(self):
        return self.db.execute('''SELECT device,mid,part,body,attempts FROM deliveries d
            WHERE state IN ('pending','retry') AND due<=?
            AND NOT EXISTS (SELECT 1 FROM deliveries p WHERE p.device=d.device
                AND p.mid=d.mid AND p.part<d.part AND p.state!='sent')
            ORDER BY due,rowid LIMIT 1''', (time.time(),)).fetchone()

    def finish(self, row, error=None):
        device, mid, part, _, attempts = row
        if error is None:
            state, due, code = 'sent', 0, None
        else:
            state = 'needs_attention' if error.permanent or attempts >= 19 else 'retry'
            due = time.time() + max(error.delay, min(3600, 5 * 2 ** min(attempts, 10)))
            code = str(error)
        with self.db:
            self.db.execute('''UPDATE deliveries SET state=?,due=?,error=?,attempts=attempts+1
                WHERE device=? AND mid=? AND part=?''', (state, due, code, device, mid, part))

    def status(self):
        result={'messages': self.db.execute('SELECT count(*) FROM messages').fetchone()[0],
                'parts': dict(self.db.execute('SELECT state,count(*) FROM deliveries GROUP BY state'))}
        counts=dict(self.db.execute('SELECT state,count(*) FROM imessage_deliveries GROUP BY state'))
        if counts or self.imessage_config.get('enabled'):result['imessage_parts']=counts
        health=self.db.execute("SELECT status FROM runtime_health WHERE component='imessage_receipts'").fetchone()
        if health:result['imessage_receipt_check']=health[0]
        return result

    def retry(self):
        with self.db:
            self.db.execute("UPDATE deliveries SET state='pending',attempts=0,due=0,error=NULL WHERE state!='sent'")
        self.retry_imessage()

    def retry_imessage(self):
        with self.db:
            # Ambiguous or native failures must be checked in Messages, never bulk replayed.
            self.db.execute("""UPDATE imessage_deliveries SET state='pending',attempts=0,due=0,error=NULL
                WHERE state='retry' OR (state='needs_attention' AND error IN
                ('imessage_account_disconnected','imessage_automation_permission_required',
                 'imessage_account_missing_or_disabled','imessage_recipient_or_account_invalid',
                 'imessage_payload_too_large','imessage_recipient_or_account_not_found'))""")

    def next_imessage_delivery(self):
        return self.db.execute('''SELECT device,mid,part,body,attempts,recipient,account_id
            FROM imessage_deliveries d WHERE state IN ('pending','retry') AND due<=?
            AND NOT EXISTS (SELECT 1 FROM imessage_deliveries p WHERE p.device=d.device
                AND p.mid=d.mid AND p.part<d.part AND p.state NOT IN ('submitted','delivered'))
            ORDER BY due,rowid LIMIT 1''',(time.time(),)).fetchone()

    def finish_imessage(self,row,error=None):
        device,mid,part,_,attempts,_,_=row
        if error is None:state,due,code='submitted',0,None
        else:
            state='needs_attention' if error.permanent or attempts>=19 else 'retry'
            due=time.time()+max(error.delay,min(3600,5*2**min(attempts,10)))
            code=str(error)
        with self.db:
            self.db.execute('''UPDATE imessage_deliveries SET state=?,due=?,error=?,attempts=attempts+1
                WHERE device=? AND mid=? AND part=?''',(state,due,code,device,mid,part))
            if error is None:
                self.db.execute('''INSERT INTO imessage_tracking(device,mid,part,submitted,native_state)
                    VALUES(?,?,?,?,'unverified') ON CONFLICT(device,mid,part)
                    DO UPDATE SET submitted=excluded.submitted,native_state='unverified' ''',
                    (device,mid,part,time.time()))

    def claim_imessage(self,row):
        with self.db:
            changed=self.db.execute("""UPDATE imessage_deliveries SET state='sending'
                WHERE device=? AND mid=? AND part=? AND state IN ('pending','retry')""",row[:3]).rowcount
            if changed:
                self.db.execute('''INSERT INTO imessage_tracking(device,mid,part,started,native_state)
                    VALUES(?,?,?,?,'submitting') ON CONFLICT(device,mid,part)
                    DO UPDATE SET started=excluded.started,native_state='submitting' ''',row[:3]+(time.time(),))
        return bool(changed)

    def recover_imessage_submissions(self):
        # Called only after taking the login agent's exclusive role lock.
        with self.db:
            self.db.execute("""UPDATE imessage_deliveries SET state='needs_attention',
                error='imessage_previous_submission_unconfirmed',attempts=attempts+1
                WHERE state='sending'""")

    def receipt_candidates(self):
        return self.db.execute('''SELECT d.device,d.mid,d.part,d.body,d.attempts,d.recipient,d.account_id,
            COALESCE(t.submitted,t.started),m.stored,d.state
            FROM imessage_deliveries d JOIN messages m ON m.device=d.device AND m.mid=d.mid
            LEFT JOIN imessage_tracking t ON t.device=d.device AND t.mid=d.mid AND t.part=d.part
            WHERE d.state IN ('submitted','needs_attention','sending')
            ORDER BY m.rowid DESC,d.part LIMIT 100''').fetchall()

    def reconcile_imessage(self,row,receipt,overdue=False):
        state={'delivered':'delivered','failed':'needs_attention','pending':'submitted'}.get(receipt.state)
        error='imessage_native_not_delivered' if receipt.state=='failed' else None
        if overdue and receipt.state in ('pending','not_found'):
            state='needs_attention';error='imessage_delivery_unconfirmed'
        with self.db:
            if state:
                self.db.execute('''UPDATE imessage_deliveries SET state=?,error=?,due=0
                    WHERE device=? AND mid=? AND part=?''',(state,error)+row[:3])
            self.db.execute('''INSERT INTO imessage_tracking(device,mid,part,checked,native_guid,native_state)
                VALUES(?,?,?,?,?,?) ON CONFLICT(device,mid,part) DO UPDATE SET checked=excluded.checked,
                native_guid=excluded.native_guid,native_state=excluded.native_state''',
                row[:3]+(time.time(),receipt.guid,receipt.state))
            self.db.execute('''INSERT INTO imessage_native_observations VALUES(?,?,?,?,?,?)
                ON CONFLICT(device,mid,part) DO UPDATE SET error=excluded.error,
                matches=excluded.matches,checked=excluded.checked''',
                row[:3]+(receipt.error,receipt.matches,time.time()))
            if error:
                self.enqueue_alert('imessage-failed:'+row[0]+':'+row[1],
                    '【短信转发状态】短信 #'+row[1]+' 的 iMessage '+
                    ('明确未送达。' if receipt.state=='failed' else '投递尚未得到确认。')+
                    '企业微信原通道继续工作；请检查“信息”中的发送状态。系统没有自动重复发送该短信。')
            if receipt.matches>1:
                self.enqueue_alert('imessage-duplicate:'+row[0]+':'+row[1],
                    '【短信转发状态】短信 #'+row[1]+' 在“信息”中存在多份相同发送记录，请检查同步或人工重试；系统已避免再次提交。')

    def set_receipt_health(self,status):
        with self.db:
            self.db.execute('''INSERT INTO runtime_health VALUES('imessage_receipts',?,?)
                ON CONFLICT(component) DO UPDATE SET status=excluded.status,checked=excluded.checked''',
                (status,time.time()))

    def enqueue_alert(self,key,body):
        self.db.execute('INSERT OR IGNORE INTO channel_alerts(key,body) VALUES(?,?)',(key,body))

    def next_alert(self):
        return self.db.execute("SELECT key,body,attempts FROM channel_alerts WHERE state IN ('pending','retry') AND due<=? ORDER BY rowid LIMIT 1",(time.time(),)).fetchone()

    def finish_alert(self,row,error=None):
        key,_,attempts=row
        state='sent' if error is None else ('needs_attention' if error.permanent or attempts>=19 else 'retry')
        with self.db:
            self.db.execute('UPDATE channel_alerts SET state=?,attempts=attempts+1,due=?,error=? WHERE key=?',
                (state,0 if error is None else time.time()+max(error.delay,min(3600,5*2**min(attempts,10))),
                 str(error) if error else None,key))

    def resegment_unsent(self,provider):
        """Used on an explicit provider change; never recreate a sent part."""
        self.provider=provider
        rows=self.db.execute('''SELECT device,mid,frame,stored FROM messages m
            WHERE NOT EXISTS (SELECT 1 FROM deliveries d WHERE d.device=m.device
              AND d.mid=m.mid AND d.state='sent')''').fetchall()
        with self.db:
            for device,mid,raw,stored in rows:
                parts=segments(json.loads(raw),stored,provider)
                self.db.execute('DELETE FROM deliveries WHERE device=? AND mid=?',(device,mid))
                self.db.executemany('INSERT INTO deliveries(device,mid,part,body) VALUES(?,?,?,?)',
                                    [(device,mid,i,text) for i,text in enumerate(parts)])
