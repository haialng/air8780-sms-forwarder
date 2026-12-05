"""Installer safety boundaries without touching real launchd, USB, or webhooks."""
import json
from pathlib import Path
import tempfile
import types
import unittest
from unittest.mock import patch

import desktop_backend as app
import desktop_services as services
from test_forwarder import sms
from store import Store


class DesktopTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name)
        self.patches=[patch('desktop_backend.DATA_ROOT',self.root),patch('desktop_backend.CONFIG',self.root/'config.local.json'),
                      patch('desktop_services.DATA_ROOT',self.root),patch('desktop_backend.legacy_busy',return_value=False)]
        for p in self.patches:p.start()
        app.setup_data()

    def tearDown(self):
        for p in reversed(self.patches):p.stop()
        self.temp.cleanup()

    def config(self,**extra):
        cfg={'device_id':'test-device','provider':'wecom','push_enabled':True,
             'webhook':'https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key='+'a'*36,
             'signing_secret':'','imessage':{'enabled':False}}
        cfg.update(extra);app.save_config(cfg);return cfg

    def test_config_is_private_and_status_does_not_return_credentials_or_messages(self):
        self.config(signing_secret='private-secret')
        with patch('desktop_services.loaded',return_value=False):data=app.status()
        serialized=json.dumps(data)
        self.assertNotIn('private-secret',serialized);self.assertNotIn('a'*36,serialized)
        self.assertEqual((app.CONFIG.stat().st_mode & 0o777),0o600)
        self.assertEqual(data['startup'],'after_login')

    def test_group_test_uses_private_input_and_requires_separate_confirmation(self):
        self.config()
        with patch('desktop_backend.send') as send:
            result=app.test_http({'webhook':''})
        self.assertTrue(result['api_accepted']);send.assert_called_once()
        self.assertFalse(app.read_config()['http_test_confirmed'])
        with patch('desktop_services.start') as start:
            with self.assertRaisesRegex(RuntimeError,'not_tested'):app.start({'confirmed':False})
        start.assert_not_called()

    def test_route_change_with_pending_messages_does_not_send_or_modify_saved_route(self):
        cfg=self.config();store=Store(self.root/'state/messages.sqlite3','wecom');store.ingest(sms());store.db.close()
        with patch('desktop_backend.send') as send:
            with self.assertRaisesRegex(RuntimeError,'pending_route'):
                app.test_http({'webhook':cfg['webhook'][:-1]+'b'})
        send.assert_not_called();self.assertEqual(app.read_config()['webhook'],cfg['webhook'])

    def test_start_requires_pair_and_explicit_group_confirmation_and_initializes_database(self):
        self.config(http_test_accepted=True)
        with patch('desktop_services.stop'),patch('desktop_services.start') as start:
            self.assertTrue(app.start({'confirmed':True})['started']);start.assert_called_once_with(False)
        self.assertTrue((self.root/'state/messages.sqlite3').exists())
        self.assertTrue(app.read_config()['http_test_confirmed'])

    def test_legacy_receiver_blocks_serial_access_and_flash(self):
        with patch('desktop_backend.legacy_busy',return_value=True),patch('desktop_backend.select_port') as port:
            with self.assertRaisesRegex(RuntimeError,'device_busy'):app.pair('/dev/cu.fake')
            with self.assertRaisesRegex(RuntimeError,'device_busy'):app.flash({'confirmed_h1_ehm':True})
        port.assert_not_called()

    def test_flash_never_downloads_on_wrong_usb_mode_or_without_hardware_confirmation(self):
        with patch('desktop_backend.checked_download') as download:
            with self.assertRaisesRegex(RuntimeError,'flash_confirmation'):app.flash({})
            with patch('desktop_backend.select_port',return_value={'idVendor':0x19D1}):
                with self.assertRaisesRegex(RuntimeError,'no_device'):app.flash({'confirmed_h1_ehm':True,'port':'/dev/cu.fake'})
        download.assert_not_called()

    def test_staging_contains_only_lua_allowlist_and_no_personal_data(self):
        dest=self.root/'scripts';app.prepare_scripts(dest,'unique-device')
        self.assertEqual({p.name for p in dest.iterdir()},
            {'main.lua','business.lua','queue.lua','receipt_clock.lua','device.lua','exair153x_wdt.lua'})
        self.assertIn('unique-device',(dest/'device.lua').read_text())
        self.assertFalse((dest/'config.local.json').exists())

    def test_imessage_requires_independent_account_and_phone_confirmation(self):
        self.config()
        with patch('desktop_backend.imessage.configure') as configure:
            with self.assertRaisesRegex(RuntimeError,'independent_account'):app.account_test({'recipient':'user@example.com'})
        configure.assert_not_called()
        with patch('desktop_backend.execute_imessage_probe',return_value={'enabled':True,'recipient':'user@example.com','account_id':'new','verify_receipts':False}):
            app.account_test({'recipient':'user@example.com','independent_account':True})
        self.assertFalse(app.read_config()['imessage']['enabled'])
        with self.assertRaisesRegex(RuntimeError,'not_tested'):app.confirm_account({'confirmed':False})
        with patch('desktop_services.loaded',return_value=False),patch('desktop_backend.imessage.connected_account_id',return_value='new'):
            app.confirm_account({'confirmed':True,'recipient':'user@example.com'})
        self.assertTrue(app.read_config()['imessage']['enabled'])
        self.assertFalse(app.read_config()['imessage']['verify_receipts'])

    def test_agents_are_isolated_nonroot_and_login_only_and_preserve_data_on_uninstall(self):
        for role in ('receiver','imessage'):
            data=services.definition(role)
            self.assertNotIn('UserName',data);self.assertEqual(data['LimitLoadToSessionType'],'Aqua')
            self.assertTrue(data['Label'].startswith('io.github.haialng.air8780.'))
            self.assertNotIn('cn.hailang',data['Label'])
            self.assertNotIn('webhook',str(data));self.assertNotIn('config.local',str(data['ProgramArguments']))
        with patch('desktop_services.AGENTS',self.root/'agents'),patch('desktop_services.stop'):
            services.uninstall()
        self.assertTrue((self.root/'state').exists())

    def test_pair_only_discovers_identity_and_never_acknowledges_sms(self):
        writes=[]
        class FakeSerial:
            def __enter__(self):return self
            def __exit__(self,*_):pass
            def write(self,raw):writes.append(json.loads(raw))
            def read(self,_):
                return (json.dumps({'v':1,'type':'device_info','nonce':writes[0]['nonce'],
                    'device_id':'new-module','mode':'sms','project_version':'1.2.0'})+'\n').encode()
        with patch('desktop_backend.select_port',return_value={'USB Serial Number':'test','locationID':42}), \
             patch('desktop_services.loaded',return_value=False),patch('serial.Serial',return_value=FakeSerial()):
            self.assertTrue(app.pair('/dev/cu.fake')['paired'])
        self.assertEqual([r['type'] for r in writes],['discover'])
        self.assertEqual(app.read_config()['device_id'],'new-module')
        self.assertEqual(app.read_config()['usb_location'],42)

    def test_background_probe_is_one_shot_and_never_contains_recipient_in_argv(self):
        token='a'*32
        job=services.probe_definition(token)
        self.assertFalse(job['KeepAlive']);self.assertTrue(job['RunAtLoad'])
        self.assertEqual(job['ProgramArguments'][-2:],['--probe',token])
        self.assertNotIn('@',str(job))
        with self.assertRaises(ValueError):services.probe_definition('../unsafe')

    def test_runtime_usb_filter_does_not_offer_log_or_unrelated_download_ports(self):
        ports=[{'idVendor':0x19D1,'idProduct':1,'bInterfaceNumber':7,'port':'business'},
               {'idVendor':0x19D1,'idProduct':1,'bInterfaceNumber':3,'port':'log'},
               {'idVendor':0x17D1,'idProduct':1,'port':'boot'},
               {'idVendor':0x17D1,'idProduct':99,'port':'wrong'}]
        with patch('desktop_backend.discovery.ports',return_value=ports):
            self.assertEqual([p['port'] for p in app.candidates()],['business'])
            self.assertEqual([p['port'] for p in app.candidates(True)],['business','boot'])
