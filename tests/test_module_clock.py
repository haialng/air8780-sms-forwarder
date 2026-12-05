import datetime
import unittest
import test_module_queue
from protocol import validate_sms
from test_forwarder import sms


class ModuleClockTests(unittest.TestCase):
    def runtime(self):
        lua=test_module_queue.ModuleQueueTests().runtime()
        lua.execute(b'''
          now=1795652525
          os.time=function() return now end
          events={}
          sys={subscribe=function(name,fn) events[name]=fn end}
          log.info=function() end
          clock=require('receipt_clock');clock.init(5)
        ''')
        return lua

    def test_plausible_rtc_is_not_trusted_until_this_boot_receives_network_time(self):
        lua=self.runtime()
        lua.execute(b'''
          assert(not clock.capture().clock_synced)
          events.NTP_UPDATE();assert(not clock.capture().clock_synced)
          events.NTP_UPDATE(1)
          r=clock.capture();assert(r.clock_synced and r.clock_source=='cellular_network' and r.boot_count==5)
          package.loaded.receipt_clock=nil
          clock=require('receipt_clock');clock.init(6)
          assert(not clock.capture().clock_synced)
        ''')

    def test_invalid_clock_is_never_marked_synchronized(self):
        lua=self.runtime()
        lua.execute(b'''
          now=0;events.NTP_UPDATE(1);assert(not clock.capture().clock_synced)
          now=1795652525;events.NTP_UPDATE(1);assert(clock.capture().clock_synced)
          now=0;assert(not clock.capture().clock_synced)
          now=1795652530;assert(not clock.capture().clock_synced)
        ''')

    def test_receipt_captured_before_flash_writes_survives_queue_reboot(self):
        lua=self.runtime()
        lua.execute(b'''
          events.NTP_UPDATE(1);q=reboot();received=clock.capture()
          before=received.unix_s
          original_set=fskv.set
          fskv.set=function(k,v) now=now+100;return original_set(k,v) end
          item=q.new_message('test','module receipt test',{},received)
          assert(q.save(item))
          frame=json.decode(item.raw)
          assert(frame.module_received_at.unix_s==before)
          now=now+86400;q=reboot()
          restored=json.decode(q.items[1].raw)
          assert(restored.module_received_at.unix_s==before and restored.module_received_at.clock_synced)
        ''')

    def test_protocol_rejects_malformed_module_receipt_but_accepts_legacy(self):
        f=sms();self.assertIs(validate_sms(f,'test-device'),f)
        f['module_received_at']={'unix_s':1795652525,'clock_synced':True,
                                 'clock_source':'cellular_network','boot_count':5}
        self.assertIs(validate_sms(f,'test-device'),f)
        for key,value in [('unix_s',True),('unix_s',0),('clock_synced','yes'),('boot_count',0),('clock_source','mac')]:
            bad=dict(f);bad['module_received_at']=dict(f['module_received_at'],**{key:value})
            with self.assertRaises(ValueError):validate_sms(bad,'test-device')
