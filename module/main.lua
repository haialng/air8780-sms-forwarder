PROJECT = "telecom_sms_usb"
VERSION = "1.2.0"
sys = require("sys")
local watchdog = require("exair153x_wdt")
assert(watchdog.init({wdt_pin=24, auto_feed_period_s=150}), "watchdog init failed")
assert(fskv and sms and uart and json and mobile and cc, "required firmware API missing")
local receipt_clock=require("receipt_clock")
local queue = require("queue")
queue.init()
local boot=(fskv.get("ts_boot") or 0)+1
assert(fskv.set("ts_boot",boot), "boot persistence failed")
receipt_clock.init(boot)
local business=require("business")
local emergency={}
local sim_state="unknown"
local up,next_send,retry,last_mid=0,0,5,nil

-- Register without waiting for IP_READY, IMS, the Mac, or a public data connection.
sms.setNewSmsCb(function(sender,text,metas)
    local received=receipt_clock.capture()
    if type(sender)~="string" or type(text)~="string" then queue.alert("invalid_sms_callback"); return end
    local item,err=queue.new_message(sender,text,metas,received)
    if not item then queue.alert(err); return end
    if not queue.save(item) then
        queue.alert("persistent_capacity_or_write_failure")
        if #emergency<2 then emergency[#emergency+1]=item
        else queue.alert("volatile_overflow_message_not_saved") end
    end
    next_send=0
end)
sys.subscribe("SIM_IND",function(state) sim_state=tostring(state) end)
business.handler=function(obj)
    if obj.type=="durable_ack" and type(obj.message_id)=="string" then
        if queue.ack(obj.message_id) then next_send=0; retry=5 end
    elseif obj.type=="ping" and type(obj.text)=="string" and #obj.text<=4096 then
        business.send({type="pong",text=obj.text})
    elseif obj.type=="clock_probe" then
        business.send({type="clock_info",module_received_at=receipt_clock.capture(),
                       project_version=VERSION,queue_depth=#queue.items})
    end
end
business.init(boot,"sms")
sys.taskInit(function()
    while true do
        sys.wait(1000); up=up+1
        if #emergency>0 and up%60==0 then
            if queue.save(emergency[1]) then table.remove(emergency,1) end
        end
        if business.ready and up>=next_send and queue.items[1] then
            local item=queue.items[1]
            if item.mid~=last_mid then retry=5; last_mid=item.mid end
            business.send(json.decode(item.raw))
            next_send=up+retry; retry=math.min(60,retry*2)
        end
        if up%30==0 then
            log.info("health","boot",boot,"uptime",up,"queue",#queue.items,"alerts",queue.alert_count)
            if business.ready then
                business.send({type="status",boot_count=boot,uptime_s=up,queue_depth=#queue.items,
                  alert_count=queue.alert_count,volatile_depth=#emergency,
                  clock_synced=receipt_clock.capture().clock_synced,
                  network_status=mobile.status(),sim_state=sim_state})
            end
        end
    end
end)
log.info("startup",PROJECT,VERSION,"APIs/queue/watchdog initialized; no public-network application")
sys.run()
