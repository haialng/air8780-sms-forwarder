import copy
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from discovery import ports, business_port
from feishu import payload, segments, send, PushError
from forwarder import accept_sms
from protocol import Decoder, encode
from store import Store


def sms(mid='1', text='中文验证码（模拟）\n第二行🙂'):
    return dict(v=1,type='sms',device_id='test-device',device_name='测试设备',
                message_id=mid,sender='simulated',text=text,
                received_at={},time_confidence='unknown')


class ProtocolTests(unittest.TestCase):
    def test_every_byte_boundary_and_coalesced_frames(self):
        frame=sms(); raw=encode(frame)
        for i in range(len(raw)+1):
            d=Decoder();self.assertEqual(d.feed(raw[:i])+d.feed(raw[i:]),[frame])
        self.assertEqual(Decoder().feed(raw+raw),[frame,frame])

    def test_oversize_invalid_utf8_and_recovery(self):
        d=Decoder();self.assertEqual(d.feed(b'x'*40000),[])
        self.assertLessEqual(len(d.buffer),32768)
        self.assertEqual(d.feed(b'\n\xff\n'+encode(sms())),[sms()])
        self.assertEqual(d.errors,2)


class DurableTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.path=Path(self.temp.name)/'queue.sqlite3'
        self.store=Store(self.path)

    def tearDown(self):
        self.store.db.close();self.temp.cleanup()

    def test_commit_before_ack_dedup_restart_and_distinct_identical_sms(self):
        def write(_):
            reader=sqlite3.connect(self.path)
            self.assertEqual(reader.execute('select count(*) from messages').fetchone()[0],1)
            self.assertGreater(reader.execute('select count(*) from deliveries').fetchone()[0],0)
            reader.close()
        accept_sms(sms(),{'device_id':'test-device'},self.store,write)
        self.store.db.close();self.store=Store(self.path)
        accept_sms(sms(),{'device_id':'test-device'},self.store,write)
        self.assertTrue(self.store.ingest(sms('2')))
        self.assertEqual(self.store.status()['messages'],2)

    def test_db_failure_does_not_ack(self):
        self.store.db.execute('PRAGMA query_only=ON')
        output=[]
        with self.assertRaises(sqlite3.Error):
            accept_sms(sms(),{'device_id':'test-device'},self.store,output.append)
        self.assertEqual(output,[])

    def test_id_collision_no_ack(self):
        self.store.ingest(sms());output=[]
        with self.assertRaises(ValueError):
            accept_sms(sms(text='different'),{'device_id':'test-device'},self.store,output.append)
        self.assertEqual(output,[])

    def test_transaction_rollback_and_no_orphan_task(self):
        with patch('store.segments',side_effect=ValueError('synthetic crash')):
            with self.assertRaises(ValueError):self.store.ingest(sms())
        self.assertEqual(self.store.status(),{'messages':0,'parts':{}})

    def test_retry_recovers_without_resending_successful_part(self):
        self.store.ingest(sms(text='长短信🙂'*2000))
        row=self.store.next_delivery();self.store.finish(row)
        second=self.store.next_delivery();self.assertEqual(second[2],1)
        self.store.finish(second,PushError('network'))
        self.assertIsNone(self.store.next_delivery())
        self.store.retry();row=self.store.next_delivery();self.assertEqual(row[2],1)
        self.store.finish(row,PushError('signature',permanent=True))
        self.assertIsNone(self.store.next_delivery())
        self.assertEqual(self.store.status()['parts']['sent'],1)

    def test_long_segments_preserve_body_and_bound_json(self):
        f=sms(text=('中文🙂\n\x01'*6000));parts=segments(f,'test')
        self.assertGreater(len(parts),1)
        recovered=''.join(p.split('Mac 入库时间：test\n',1)[1] for p in parts)
        self.assertEqual(recovered,f['text'])
        for p in parts:self.assertLess(len(json.dumps(payload(p,'secret'),ensure_ascii=False).encode()),18000)


class DiscoveryTests(unittest.TestCase):
    def test_real_ancestry_not_suffix(self):
        tree={'idVendor':0x19D1,'idProduct':1,'USB Serial Number':'serial','locationID':123,
              'IORegistryEntryChildren':[
                  {'bInterfaceNumber':3,'IORegistryEntryChildren':[{'IOCalloutDevice':'/dev/cu.ends7'}]},
                  {'bInterfaceNumber':7,'IORegistryEntryChildren':[{'IOCalloutDevice':'/dev/cu.ends3'}]}]}
        with patch('discovery.ports',return_value=ports(tree)):
            self.assertEqual(business_port({'usb_serial':'serial','usb_location':123}),'/dev/cu.ends3')
        with patch('discovery.ports',return_value=ports(tree)*2):
            with self.assertRaises(RuntimeError):business_port({'usb_serial':'serial'})


class PushTests(unittest.TestCase):
    def test_disabled_never_opens_network(self):
        with patch('urllib.request.build_opener') as network:
            with self.assertRaises(PushError):send({'push_enabled':False},'test')
            network.assert_not_called()

    def test_signature_known_vector(self):
        import base64,hashlib,hmac
        expected=base64.b64encode(hmac.new(b'123\nabc',b'',hashlib.sha256).digest()).decode()
        self.assertEqual(payload('test','abc',123)['sign'],expected)

    def test_http_and_business_success_both_required(self):
        class Response:
            status=200
            result={'code':0}
            def __enter__(self):return self
            def __exit__(self,*_):pass
            def read(self,*_):return json.dumps(self.result).encode()
        r=Response()
        config={'push_enabled':True,'webhook':'https://open.feishu.cn/open-apis/bot/v2/hook/'+'a'*32}
        with patch('urllib.request.build_opener') as network:
            network.return_value.open.return_value=r
            send(config,'local mocked notification')
            r.result={'code':19021}
            with self.assertRaises(PushError) as e:send(config,'test')
            self.assertTrue(e.exception.permanent)
            r.result={'code':9499}
            with self.assertRaises(PushError) as e:send(config,'test')
            self.assertTrue(e.exception.permanent)
            r.result={'code':11232}
            with self.assertRaises(PushError) as e:send(config,'test')
            self.assertFalse(e.exception.permanent)


if __name__=='__main__':unittest.main()
