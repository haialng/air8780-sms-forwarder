import json
import unittest
from unittest.mock import patch
from notify import webhook_provider,segments,send,PushError
from test_forwarder import sms


class WecomTests(unittest.TestCase):
    def test_accept_only_exact_wecom_https_endpoint_and_key(self):
        url='https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key='+'a'*36
        self.assertEqual(webhook_provider(url),'wecom')
        for suffix in ('&extra=x','&key=second','#fragment'):
            self.assertIsNone(webhook_provider(url+suffix))
        self.assertIsNone(webhook_provider(url.replace('https:','http:')))

    def test_utf8_segments_bounded_and_preserve_entire_text(self):
        frame=sms(text='长短信🙂\n'*4000)
        parts=segments(frame,'test','wecom')
        self.assertGreater(len(parts),1)
        self.assertEqual(''.join(p.rsplit('\n\n— ',1)[0] for p in parts),frame['text'])
        for part in parts:self.assertLessEqual(len(part.encode()),2048)

    def test_body_is_first_and_only_a_short_footer_is_added(self):
        frame=sms(text='验证码（模拟）\n保留原始换行')
        parts=segments(frame,'test','wecom')
        self.assertEqual(parts,[frame['text']+'\n\n— simulated · #1\n模块接收时间未记录'])
        self.assertNotIn('Mac 入库',parts[0])

    def test_wecom_business_code_and_payload(self):
        class Response:
            status=200
            result={'errcode':0,'errmsg':'ok'}
            def __enter__(self):return self
            def __exit__(self,*_):pass
            def read(self,*_):return json.dumps(self.result).encode()
        config={'provider':'wecom','push_enabled':True,
                'webhook':'https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key='+'a'*36}
        response=Response()
        with patch('urllib.request.build_opener') as network:
            network.return_value.open.return_value=response
            send(config,'本地模拟')
            request=network.return_value.open.call_args.args[0]
            self.assertEqual(json.loads(request.data),{'msgtype':'text','text':{'content':'本地模拟'}})
            response.result={'errcode':45009}
            with self.assertRaises(PushError) as exc:send(config,'test')
            self.assertFalse(exc.exception.permanent)
            response.result={'errcode':40058}
            with self.assertRaises(PushError) as exc:send(config,'test')
            self.assertTrue(exc.exception.permanent)
            network.reset_mock()
            with self.assertRaises(PushError):send(config,'中'*1000)
            network.assert_not_called()
