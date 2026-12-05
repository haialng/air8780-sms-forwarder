import json
import os
from pathlib import Path
import tempfile
import threading
import types
import unittest
from unittest.mock import patch

import forwarder
import system_probe
import unattended
import system_install
import notify


class UnattendedTests(unittest.TestCase):
    def test_system_job_is_nonroot_and_has_no_gui_imessage_or_proxy_requirement(self):
        daemon,agent=unattended.make_plists()
        self.assertNotEqual(daemon['UserName'],'root')
        self.assertEqual(daemon['UserName'],unattended.USER.pw_name)
        self.assertEqual(daemon['ProgramArguments'][:2],['/usr/bin/caffeinate','-i'])
        self.assertEqual(daemon['ProgramArguments'][-2:],['--role','receiver'])
        self.assertNotIn('LimitLoadToSessionType',daemon)
        self.assertEqual(agent['ProgramArguments'][-2:],['--role','imessage'])
        self.assertEqual(agent['LimitLoadToSessionType'],'Aqua')
        self.assertNotIn('/usr/bin/caffeinate',agent['ProgramArguments'])
        self.assertEqual(system_install.validate(__import__('plistlib').dumps(daemon))['Label'],unattended.RECEIVER)

    def test_privileged_helper_rejects_running_receiver_as_root_or_another_command(self):
        import plistlib
        d,_=unattended.make_plists();d['UserName']='root'
        with self.assertRaises(RuntimeError):system_install.validate(plistlib.dumps(d))
        d,_=unattended.make_plists();d['ProgramArguments']=['/bin/sh']
        with self.assertRaises(RuntimeError):system_install.validate(plistlib.dumps(d))

    def test_imessage_role_never_discovers_or_opens_usb(self):
        cfg={'imessage':{'enabled':True}}
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)
            with patch('forwarder.ROOT',root),patch('forwarder.load_config',return_value=cfg), \
                 patch('forwarder.imessage_worker') as worker,patch('forwarder.business_port') as discover, \
                 patch('forwarder.push_worker') as http,patch('forwarder.STOP',threading.Event()), \
                 patch('forwarder.logging.basicConfig'),patch('forwarder.signal.signal'):
                forwarder.main('imessage')
                worker.assert_called_once_with(cfg);discover.assert_not_called();http.assert_not_called()
            for h in forwarder.logging.getLogger().handlers[:]:
                if isinstance(h,forwarder.logging.handlers.RotatingFileHandler):h.close()

    def test_next_boot_probe_ignores_current_boot_then_runs_without_login(self):
        with tempfile.TemporaryDirectory() as folder:
            request=Path(folder)/'request.json';result=Path(folder)/'result.json'
            request.write_text(json.dumps({'nonce':'a'*32,'after_boot_id':'boot-one'}))
            with patch('system_probe.REQUEST',request),patch('system_probe.RESULT',result), \
                 patch('system_probe.boot_id',return_value='boot-one'),patch('system_probe.send') as send:
                self.assertFalse(system_probe.process_request({}));send.assert_not_called()
            with patch('system_probe.REQUEST',request),patch('system_probe.RESULT',result), \
                 patch('system_probe.boot_id',return_value='boot-two'),patch('system_probe.console_logged_in',return_value=False), \
                 patch('system_probe.send') as send:
                self.assertTrue(system_probe.process_request({}));send.assert_called_once()
            value=json.loads(result.read_text());self.assertTrue(value['success']);self.assertFalse(value['console_logged_in'])
            self.assertFalse(request.exists())

    def test_wecom_direct_mode_does_not_inherit_user_local_proxy(self):
        class Response:
            status=200
            def __enter__(self):return self
            def __exit__(self,*_):pass
            def read(self,*_):return b'{"errcode":0}'
        cfg={'provider':'wecom','push_enabled':True,'http_direct':True,
             'webhook':'https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key='+'a'*36}
        with patch('notify.urllib.request.build_opener') as build:
            build.return_value.open.return_value=Response();notify.send(cfg,'test')
            proxies=[x for x in build.call_args.args if isinstance(x,notify.urllib.request.ProxyHandler)]
            self.assertEqual(len(proxies),1);self.assertEqual(proxies[0].proxies,{})


if __name__=='__main__':unittest.main()
