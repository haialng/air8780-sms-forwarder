import datetime
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

import imessage
from notify import segments
from receipt_time import receipt_label,mac_receipt_label
from store import Store
from test_forwarder import sms


class ReceiptTimeTests(unittest.TestCase):
    def test_utc_to_beijing_with_date_rollover(self):
        self.assertEqual(mac_receipt_label('2026-11-25T19:33:51.809322+00:00'),
                         'Mac入库：2026-11-26 03:33:51（北京时间）')
        self.assertEqual(mac_receipt_label('2026-11-26T00:22:07.919895Z'),
                         'Mac入库：2026-11-26 08:22:07（北京时间）')

    def test_offset_does_not_depend_on_current_machine_timezone(self):
        self.assertEqual(mac_receipt_label('2026-11-25T19:22:07-05:00'),
                         'Mac入库：2026-11-26 08:22:07（北京时间）')

    def test_invalid_or_naive_time_is_not_replaced_with_forwarding_time(self):
        for value in (None,'bad','2026-11-26T08:22:07','2026-02-30T00:00:00Z'):
            self.assertEqual(mac_receipt_label(value),'接收时间未记录')

    def test_both_channels_body_first_and_same_receipt_time(self):
        frame=sms();stored='2026-11-26T00:22:07+00:00'
        frame['module_received_at']={'unix_s':int(datetime.datetime(2026,11,26,0,22,5,tzinfo=datetime.timezone.utc).timestamp()),
                                    'clock_synced':True,'clock_source':'cellular_network','boot_count':5}
        expected='接收：2026-11-26 08:22:05（北京时间）'
        for result in (segments(frame,stored,'wecom'),imessage.parts(frame,stored)):
            self.assertTrue(result[0].startswith(frame['text']))
            self.assertTrue(result[0].endswith(expected))

    def test_added_time_is_budgeted_in_every_utf8_part(self):
        frame=sms(text='中文🙂\n'*5000);stored='2026-11-26T00:22:07Z'
        expected=receipt_label(stored,frame)
        for result,limit in ((segments(frame,stored,'wecom'),2048),(imessage.parts(frame,stored),4096)):
            self.assertGreater(len(result),1)
            self.assertEqual(''.join(part.rsplit('\n\n— ',1)[0] for part in result),frame['text'])
            for part in result:
                self.assertLessEqual(len(part.encode()),limit)
                self.assertTrue(part.endswith(expected))

    def test_stored_bodies_keep_first_time_on_duplicate_and_delayed_restart(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'sms.sqlite3'
            cfg={'enabled':True,'recipient':'user@example.com','account_id':'fake'}
            frame=sms()
            frame['module_received_at']={'unix_s':1795652525,'clock_synced':True,
                                        'clock_source':'cellular_network','boot_count':5}
            store=Store(path,'wecom',cfg);store.ingest(frame)
            stored=store.db.execute('SELECT stored FROM messages').fetchone()[0]
            web=store.next_delivery()[3];apple=store.next_imessage_delivery()[3]
            self.assertTrue(web.endswith(receipt_label(stored,frame)))
            self.assertTrue(apple.endswith(receipt_label(stored,frame)))
            store.db.close()
            store=Store(path,'wecom',cfg);store.ingest(frame)
            self.assertEqual(store.next_delivery()[3],web)
            self.assertEqual(store.next_imessage_delivery()[3],apple)
            self.assertEqual(store.db.execute('SELECT stored FROM messages').fetchone()[0],stored)
            store.db.close()

    def test_unsynced_and_legacy_frames_do_not_claim_mac_time_is_module_time(self):
        frame=sms();stored='2026-11-26T00:22:07Z'
        self.assertEqual(receipt_label(stored,frame),
                         '模块接收时间未记录\nMac入库：2026-11-26 08:22:07（北京时间）')
        frame['module_received_at']={'unix_s':1795652525,'clock_synced':False,
                                    'clock_source':'unsynchronized','boot_count':5}
        self.assertEqual(receipt_label(stored,frame),
                         '模块接收时间未校准\nMac入库：2026-11-26 08:22:07（北京时间）')
