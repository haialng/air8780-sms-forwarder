import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from imessage_delivery import Monitor
from imessage_receipts import Reader,Receipt,ReceiptUnavailable,decode_bodies
from store import Store
from test_forwarder import sms

CFG={'enabled':True,'recipient':'+8613800000000','account_id':'fake'}


class NativeReceiptTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.path=Path(self.temp.name)/'native.db'
        self.db=sqlite3.connect(self.path)
        self.db.executescript('''
          CREATE TABLE handle (id TEXT);
          INSERT INTO handle VALUES('+8613800000000'),('+8613900000000');
          CREATE TABLE message (guid TEXT,is_from_me INT,service TEXT,handle_id INT,
            error INT,text TEXT,attributedBody BLOB,is_delivered INT,date_delivered INT,date_read INT);
        ''')

    def tearDown(self):self.db.close();self.temp.cleanup()

    def insert(self,guid='one',outgoing=1,service='iMessage',target=1,error=0,text='exact forwarded body',blob=None,delivered=0):
        self.db.execute('INSERT INTO message VALUES(?,?,?,?,?,?,?,?,?,?)',
            (guid,outgoing,service,target,error,text,blob,delivered,0,0));self.db.commit()

    def lookup(self):
        with Reader(self.path) as reader:return reader.lookup(CFG['recipient'],'exact forwarded body')

    def test_only_exact_outgoing_imessage_to_expected_handle_matches(self):
        self.insert(outgoing=0,delivered=1)
        self.insert(service='SMS',delivered=1)
        self.insert(target=2,delivered=1)
        self.insert(text='exact forwarded body extra',delivered=1)
        self.assertEqual(self.lookup().state,'not_found')
        self.insert(error=4)
        self.assertEqual(self.lookup(),Receipt('failed','one',1,4))
        self.insert(guid='actual',delivered=1)
        self.assertEqual(self.lookup(),Receipt('delivered','actual',2))

    def test_pending_is_not_a_delivery_receipt_and_new_retry_can_recover(self):
        self.insert(error=4)
        self.insert(guid='native-retry')
        self.assertEqual(self.lookup(),Receipt('pending','native-retry',2))

    def test_attributed_body_requires_decoded_exact_match_not_a_substring(self):
        self.insert(text=None,blob=b'archive exact forwarded body suffix',delivered=1)
        with patch('imessage_receipts.decode_bodies',return_value=['quote: exact forwarded body']):
            self.assertEqual(self.lookup().state,'not_found')
        with patch('imessage_receipts.decode_bodies',return_value=['exact forwarded body']):
            self.assertEqual(self.lookup().state,'delivered')
        with patch('imessage_receipts.decode_bodies',return_value=[None]):
            with self.assertRaises(ReceiptUnavailable):self.lookup()

    def test_reader_cannot_modify_native_database(self):
        with Reader(self.path) as reader:
            with self.assertRaises(sqlite3.OperationalError):reader.db.execute('delete from message')
        with self.assertRaises(ReceiptUnavailable):
            with Reader(self.path.with_name('missing.db')):pass
        self.assertFalse(self.path.with_name('missing.db').exists())

    @unittest.skipUnless(sys.platform=='darwin','Requires system Foundation')
    def test_system_decoder_roundtrips_real_foundation_archives(self):
        import base64
        fixture=json.loads((Path(__file__).parent/'fixtures/message-bodies.json').read_text())
        blobs=[base64.b64decode(value) for value in fixture]
        self.assertEqual(decode_bodies(blobs),['中文🙂\nreceipt','中文🙂\nreceipt'])


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.path=Path(self.temp.name)/'outbox.db'
        self.store=Store(self.path,'wecom',CFG);self.store.ingest(sms())

    def tearDown(self):self.store.db.close();self.temp.cleanup()

    def fake_reader(self,receipt=None,error=None):
        class Fake:
            def __enter__(self):
                if error:raise ReceiptUnavailable(error)
                return self
            def __exit__(self,*_):pass
            def lookup(self,*_):return receipt
        return Fake

    def test_crash_after_claim_never_blindly_replays_and_bulk_retry_does_not_reset_it(self):
        row=self.store.next_imessage_delivery()
        self.assertTrue(self.store.claim_imessage(row));self.assertFalse(self.store.claim_imessage(row))
        self.store.db.close();self.store=Store(self.path,'wecom',CFG)
        self.store.recover_imessage_submissions();self.store.retry_imessage()
        self.assertIsNone(self.store.next_imessage_delivery())
        monitor=Monitor(self.store,self.fake_reader(Receipt('delivered','native-guid',1)))
        self.assertTrue(monitor.audit())
        self.assertEqual(self.store.status()['imessage_parts'],{'delivered':1})
        self.store.retry_imessage();self.assertIsNone(self.store.next_imessage_delivery())

    def test_failed_native_send_alerts_once_and_later_native_delivery_recovers(self):
        row=self.store.next_imessage_delivery();self.store.claim_imessage(row);self.store.finish_imessage(row)
        monitor=Monitor(self.store,self.fake_reader(Receipt('failed','native-guid',1)))
        monitor.audit();monitor.audit()
        self.assertEqual(self.store.status()['imessage_parts'],{'needs_attention':1})
        self.assertEqual(self.store.db.execute('select count(*) from channel_alerts').fetchone()[0],1)
        self.store.retry_imessage();self.assertIsNone(self.store.next_imessage_delivery())
        monitor.reader_factory=self.fake_reader(Receipt('delivered','native-guid',1));monitor.audit()
        self.assertEqual(self.store.status()['imessage_parts'],{'delivered':1})

    def test_existing_native_record_skips_a_second_send_and_received_echo_does_not_count(self):
        row=self.store.next_imessage_delivery()
        monitor=Monitor(self.store,self.fake_reader(Receipt('pending','native-guid',1)))
        self.assertTrue(monitor.preflight(row));self.assertIsNone(self.store.next_imessage_delivery())
        self.assertEqual(self.store.db.execute('select attempts from imessage_deliveries').fetchone()[0],0)

    def test_unavailable_permission_is_reported_once_without_false_delivered_or_losing_wecom(self):
        row=self.store.next_imessage_delivery();self.store.finish_imessage(row)
        monitor=Monitor(self.store,self.fake_reader(error='permission_required'))
        self.assertFalse(monitor.audit());self.assertFalse(monitor.audit())
        self.assertEqual(self.store.status()['imessage_parts'],{'submitted':1})
        self.assertEqual(self.store.status()['imessage_receipt_check'],'permission_required')
        self.assertEqual(self.store.db.execute('select count(*) from channel_alerts').fetchone()[0],1)
        self.assertIsNotNone(self.store.next_delivery())

    def test_overdue_without_receipt_requires_attention_but_is_not_resent(self):
        row=self.store.next_imessage_delivery();self.store.finish_imessage(row)
        self.store.db.execute('update imessage_tracking set submitted=1');self.store.db.commit()
        monitor=Monitor(self.store,self.fake_reader(Receipt('not_found')))
        monitor.audit();self.assertEqual(self.store.status()['imessage_parts'],{'needs_attention':1})
        self.store.retry_imessage();self.assertIsNone(self.store.next_imessage_delivery())

    def test_deleted_legacy_history_does_not_trigger_a_batch_of_old_failure_alerts(self):
        self.store.db.execute("update imessage_deliveries set state='submitted'")
        self.store.db.execute("update messages set stored='2020-01-01T00:00:00+00:00'");self.store.db.commit()
        monitor=Monitor(self.store,self.fake_reader(Receipt('not_found')))
        monitor.audit()
        self.assertEqual(self.store.status()['imessage_parts'],{'submitted':1})
        self.assertIsNone(self.store.next_alert())

    def test_delivered_part_does_not_block_the_next_part(self):
        self.store.ingest(sms('long','中文'*5000))
        row=self.store.next_imessage_delivery();self.store.finish_imessage(row)
        row=self.store.next_imessage_delivery()
        self.store.reconcile_imessage(row,Receipt('delivered','guid',1))
        self.assertEqual(self.store.next_imessage_delivery()[2],1)
