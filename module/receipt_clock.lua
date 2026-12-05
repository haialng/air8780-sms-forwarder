-- Passive cellular time notifications only; no HTTP, SNTP or public data request.
local M={synced=false,boot_count=0}
local function plausible(value)
    return type(value)=="number" and value>=1704067200 and value<4102444800
end
sys.subscribe("NTP_UPDATE",function(source)
    if source~=1 then return end -- mobile core explicitly marks cellular updates with 1
    if plausible(os.time()) then
        M.synced=true
        log.info("receipt_clock","cellular time notification received")
    end
end)

function M.init(boot_count) M.boot_count=boot_count end

function M.capture()
    local now=os.time()
    if not plausible(now) then M.synced=false end
    local trusted=M.synced and plausible(now)
    return {unix_s=now,clock_synced=trusted,
        clock_source=trusted and "cellular_network" or "unsynchronized",boot_count=M.boot_count}
end

return M
