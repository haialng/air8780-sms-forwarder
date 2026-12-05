"""Lua queue with simulated fskv and injected failures; NOT physical flash proof."""
import json
from pathlib import Path
import unittest
from lupa import LuaRuntime

ROOT=Path(__file__).resolve().parents[1]


class ModuleQueueTests(unittest.TestCase):
    def runtime(self):
        lua=LuaRuntime(encoding=None,unpack_returned_tuples=True)

        def to_python(v):
            if hasattr(v,'items'):
                return {k.decode() if isinstance(k,bytes) else k:to_python(val) for k,val in v.items()}
            return v.decode() if isinstance(v,bytes) else v

        def to_lua(v):
            if isinstance(v,dict):return lua.table_from({k.encode():to_lua(val) for k,val in v.items()})
            return v.encode() if isinstance(v,str) else v

        lua.globals().py_encode=lambda v:json.dumps(to_python(v),ensure_ascii=False,separators=(',',':')).encode()
        lua.globals().py_decode=lambda v:to_lua(json.loads(v))
        lua.execute(b'''
          package.path = "'''+str(ROOT/'module/?.lua').encode()+b''';"..package.path
          json={encode=py_encode,decode=py_decode}
          log={error=function() end}
          disk={};writes=0;fail_at=nil
          fskv={init=function() return true end,
             get=function(k) return disk[k] end,
             set=function(k,v)
               writes=writes+1
               if writes==fail_at then error('simulated_power_loss') end
               disk[k]=v;return true
             end,
             del=function(k) disk[k]=nil;return true end}
          function reboot()
            package.loaded.queue=nil
            local q=require('queue');q.init();return q
          end
        ''')
        return lua

    def test_stable_id_after_unacked_reboot_then_ack(self):
        l=self.runtime()
        l.execute(b'''
          q=reboot();item=q.new_message('test',string.rep('abc',3000),{});
          assert(q.save(item));saved_mid=item.mid;saved_raw=item.raw
          q=reboot();assert(#q.items==1 and q.items[1].mid==saved_mid and q.items[1].raw==saved_raw)
          assert(q.ack(saved_mid));q=reboot();assert(#q.items==0)
          next_item=q.new_message('test','abc',{});assert(next_item.mid~=saved_mid)
        ''')

    def test_failure_at_every_save_step_does_not_create_partial_committed_message(self):
        for n in range(1,7):
            l=self.runtime()
            l.globals().failure_step=n
            l.execute(b'''
              q=reboot();item=q.new_message('test',string.rep('abc',3000),{});oldmid=item.mid
              fail_at=writes+failure_step
              ok=pcall(q.save,item)
              fail_at=nil;q=reboot()
              if not ok then assert(#q.items==0) else assert(#q.items==1) end
              other=q.new_message('test','new',{});assert(other.mid~=oldmid)
            ''')

    def test_capacity_warns_without_overwriting_unacked_messages(self):
        l=self.runtime()
        l.execute(b'''
          q=reboot()
          for i=1,8 do assert(q.save(q.new_message('test','same text',{}))) end
          assert(not q.save(q.new_message('test','overflow',{})))
          q=reboot();assert(#q.items==8)
          for i=1,8 do assert(q.items[i].mid==tostring(i)) end
        ''')

    def test_usb_disconnect_boolean_clears_handshake(self):
        l=self.runtime()
        l.execute(b'''
          sys={taskInit=function() end, subscribe=function(topic,fn) usb_state=fn end}
          uart={VUART_0=32,setup=function() return 0 end,
                on=function(id,event,fn) rx=fn end,
                read=function() local r=incoming;incoming=nil;return r end}
          log.info=function() end
          b=require('business');b.init(1,'test')
          incoming=json.encode({v=1,type='hello',device_id=require('device').id,
                               nonce=string.rep('a',32)})..'\\n'
          rx();assert(b.ready)
          usb_state(32,false);assert(not b.ready)
        ''')

    def test_discovery_never_enters_ready_mode_or_releases_queued_sms(self):
        l=self.runtime()
        l.execute(b'''
          VERSION='1.2.0'
          sys={taskInit=function(fn) tx_task=fn end, subscribe=function() end,
               wait=function() coroutine.yield() end}
          uart={VUART_0=32,setup=function() return 0 end,
                on=function(id,event,fn) rx=fn end,
                read=function() local r=incoming;incoming=nil;return r end,
                write=function(id,data) sent=(sent or '')..data;return #data end}
          log.info=function() end
          b=require('business');b.init(1,'sms')
          incoming=json.encode({v=1,type='discover',nonce=string.rep('a',32)})..'\\n'
          rx();assert(not b.ready)
          assert(coroutine.resume(coroutine.create(tx_task)))
          local result=json.decode(sent)
          assert(result.type=='device_info' and result.nonce==string.rep('a',32))
          assert(result.device_id==require('device').id and result.project_version=='1.2.0')
          assert(not b.ready)
        ''')


if __name__=='__main__':unittest.main()
