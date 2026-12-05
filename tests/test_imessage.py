import json
from pathlib import Path
import sqlite3
import tempfile
import types
import unittest
from unittest.mock import patch

import imessage
from feishu import PushError
from store import Store
from test_forwarder import sms

CFG={'enabled':True,'recipient':'user@example.com','account_id':'fake-account'}


class DualDeliveryTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.path=Path(self.temp.name)/'messages.sqlite3'
        self.store=Store(self.path,'wecom',CFG)

    def tearDown(self):
        self.store.db.close();self.temp.cleanup()

    def test_atomic_two_outboxes_before_ack_and_dedup(self):
        self.store.ingest(sms())
        other=sqlite3.connect(self.path)
        self.assertEqual(other.execute('select count(*) from deliveries').fetchone()[0],1)
        self.assertEqual(other.execute('select count(*) from imessage_deliveries').fetchone()[0],1)
        other.close()
        self.store.ingest(sms())
        self.assertEqual(self.store.status()['imessage_parts'],{'pending':1})
        self.assertEqual(self.store.status()['parts'],{'pending':1})

    def test_failure_in_second_outbox_rolls_back_everything(self):
        with patch('store.imessage_parts',side_effect=ValueError('injected failure')):
            with self.assertRaises(ValueError):self.store.ingest(sms())
        self.assertEqual(self.store.status(),{'messages':0,'parts':{},'imessage_parts':{}})

    def test_wecom_failure_does_not_block_imessage_and_retries_are_separate(self):
        self.store.ingest(sms())
        web=self.store.next_delivery();apple=self.store.next_imessage_delivery()
        self.store.finish(web,PushError('network'))
        self.store.finish_imessage(apple)
        self.store.retry()
        self.assertIsNotNone(self.store.next_delivery())
        self.assertIsNone(self.store.next_imessage_delivery())
        self.assertEqual(self.store.status()['imessage_parts'],{'submitted':1})

    def test_imessage_permission_failure_does_not_block_wecom(self):
        self.store.ingest(sms())
        self.store.finish_imessage(self.store.next_imessage_delivery(),PushError('permission',permanent=True))
        web=self.store.next_delivery();self.assertIsNotNone(web);self.store.finish(web)
        self.assertEqual(self.store.status()['parts'],{'sent':1})
        self.assertEqual(self.store.status()['imessage_parts'],{'needs_attention':1})

    def test_existing_messages_not_backfilled_and_destination_snapshotted(self):
        self.store.db.close();old=Store(self.path,'wecom');old.ingest(sms());old.db.close()
        self.store=Store(self.path,'wecom',CFG);self.store.ingest(sms())
        self.assertIsNone(self.store.next_imessage_delivery())
        self.store.ingest(sms('2'))
        self.store.imessage_config=dict(CFG,recipient='other@example.com')
        self.assertEqual(self.store.next_imessage_delivery()[5],CFG['recipient'])

    def test_restart_preserves_imessage_and_no_resend_of_submitted_parts(self):
        self.store.ingest(sms(text='中文🙂'*3000))
        first=self.store.next_imessage_delivery();self.store.finish_imessage(first)
        self.store.db.close();self.store=Store(self.path,'wecom',CFG)
        second=self.store.next_imessage_delivery();self.assertEqual(second[2],1)
        self.store.finish_imessage(second,PushError('disconnected'))
        self.store.retry();self.assertEqual(self.store.next_imessage_delivery()[2],1)


class AppleAdapterTests(unittest.TestCase):
    def test_unicode_body_first_parts_preserve_content(self):
        frame=sms(text='中文🙂\n'*5000);parts=imessage.parts(frame)
        self.assertGreater(len(parts),1)
        self.assertEqual(''.join(x.rsplit('\n\n— ',1)[0] for x in parts),frame['text'])
        for part in parts:self.assertLessEqual(len(part.encode()),4096)

    def test_recipient_validation(self):
        self.assertTrue(imessage.valid_recipient('user@example.com'))
        self.assertTrue(imessage.valid_recipient('+8613800000000'))
        for bad in ('13800000000','x\ny@example.com','bad','" & do shell script "x'):
            self.assertFalse(imessage.valid_recipient(bad))

    def test_only_private_file_paths_appear_in_argv_and_payload_is_cleaned(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);(root/'state').mkdir()
            def run(argv,**kwargs):
                self.assertEqual(argv[:2],['/usr/bin/osascript',str(root/'send_imessage.applescript')])
                self.assertNotIn(CFG['recipient'],' '.join(argv))
                payload=Path(argv[2]);self.assertEqual((payload/'body.txt').read_text(),'中文\n🙂')
                for p in payload.iterdir():self.assertEqual(p.stat().st_mode&0o777,0o600)
                return types.SimpleNamespace(returncode=0,stdout='submitted\n',stderr='')
            with patch('imessage.ROOT',root),patch('imessage.RESOURCE_ROOT',root),patch('imessage.subprocess.run',side_effect=run):
                imessage.send(CFG['recipient'],CFG['account_id'],'中文\n🙂')
            self.assertEqual(list((root/'state').iterdir()),[])

    def test_permission_and_timeout_errors_do_not_leak_address_or_body(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);(root/'state').mkdir()
            with patch('imessage.ROOT',root),patch('imessage.RESOURCE_ROOT',root),patch('imessage.subprocess.run',return_value=
                  types.SimpleNamespace(returncode=1,stdout='',stderr='private data (-1743)')):
                with self.assertRaises(PushError) as err:imessage.send(CFG['recipient'],CFG['account_id'],'private')
                self.assertTrue(err.exception.permanent)
                self.assertNotIn('private',str(err.exception))

    def test_script_forces_imessage_account_without_sms_fallback(self):
        script=(Path(imessage.__file__).parent/'send_imessage.applescript').read_text()
        self.assertIn('service type is iMessage',script)
        self.assertNotIn('service type is SMS',script)
