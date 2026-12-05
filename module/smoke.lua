PROJECT = "telecom_sms_usb_smoke"
VERSION = "1.0.0"
sys = require("sys")
local watchdog = require("exair153x_wdt")
assert(watchdog.init({wdt_pin=24, auto_feed_period_s=150}), "watchdog init failed")
assert(fskv and sms and uart and json and mobile and cc, "required firmware API missing")
assert(fskv.init(), "fskv init failed")
local boot = (fskv.get("ts_boot") or 0) + 1
assert(fskv.set("ts_boot", boot), "boot persistence failed")
local business = require("business")
business.init(boot, "smoke")
business.handler = function(obj)
    if obj.type == "ping" and type(obj.text) == "string" and #obj.text <= 4096 then
        business.send({type="pong", text=obj.text})
    end
end
sys.taskInit(function()
    local up = 0
    while true do
        sys.wait(30000); up = up + 30
        if business.ready then business.send({type="status", uptime_s=up, boot_count=boot, queue_depth=0}) end
    end
end)
log.info("startup", PROJECT, VERSION, "all APIs and watchdog initialized")
sys.run()
