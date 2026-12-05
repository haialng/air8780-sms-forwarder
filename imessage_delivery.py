"""Reconcile native receipts; a submitted AppleEvent is never a delivery receipt."""
import time
import datetime

from imessage_receipts import Reader,ReceiptUnavailable


class Monitor:
    def __init__(self,store,reader_factory=Reader,timeout=600):
        self.store=store;self.reader_factory=reader_factory;self.timeout=timeout
        self.health=None

    def unavailable(self,error):
        code=str(error)
        with self.store.db:
            self.store.set_receipt_health(code)
            self.store.enqueue_alert('imessage-monitor:'+code,
                '【短信转发状态】iMessage 的实际投递核验当前不可用（'+code+'）。'
                '“已提交”不代表 iPhone 已收到；企业微信继续转发。请完成本机投递核验权限或检查服务。')
        self.health=code

    def preflight(self,row):
        try:
            with self.reader_factory() as reader:receipt=reader.lookup(row[5],row[3])
        except ReceiptUnavailable as error:
            self.unavailable(error)
            if str(error)=='body_decode_unavailable':
                # An existing candidate could not be identified safely: do not clone it.
                from imessage_receipts import Receipt
                self.store.reconcile_imessage(row,Receipt('not_found'),overdue=True)
                return True
            return False
        if receipt.state=='not_found':return False
        self.store.reconcile_imessage(row,receipt)
        return True

    def audit(self):
        try:
            with self.reader_factory() as reader:
                for row in self.store.receipt_candidates():
                    receipt=reader.lookup(row[5],row[3])
                    started=row[7]
                    # Old messages may have been deleted after delivery. Missing history
                    # is not proof of failure and must not produce a batch of old alerts.
                    if started is None and receipt.state=='pending':
                        try:started=datetime.datetime.fromisoformat(row[8]).timestamp()
                        except ValueError:pass
                    overdue=started is not None and time.time()-started>=self.timeout
                    self.store.reconcile_imessage(row,receipt,overdue=overdue)
        except ReceiptUnavailable as error:
            self.unavailable(error);return False
        self.store.set_receipt_health('available');self.health='available'
        return True


if __name__=='__main__':
    import argparse
    import fcntl
    import json
    from pathlib import Path
    from store import Store
    root=Path(__file__).resolve().parent
    parser=argparse.ArgumentParser();parser.add_argument('--audit',action='store_true');args=parser.parse_args()
    if args.audit:
        lock=(root/'state/imessage.lock').open('a')
        try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:raise SystemExit('Login agent is running; use its status instead of a second audit.')
    store=Store(root/'state/messages.sqlite3')
    ok=Monitor(store).audit() if args.audit else None
    print(json.dumps({'status':store.status()},ensure_ascii=False,indent=2))
    store.db.close()
    raise SystemExit(1 if ok is False else 0)
