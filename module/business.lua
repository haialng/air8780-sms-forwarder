-- Only uart.VUART_0 carries this protocol; log.* stays on the SOC log interface.
local M = {ready = false, handler = nil}
local device = require("device")
local id = uart.VUART_0
local buffer, dropping, tx = "", false, {}
local MAX = 32768

function M.send(obj)
    obj.v = 1
    obj.device_id = device.id
    local raw = json.encode(obj)
    if type(raw) ~= "string" or #raw > MAX or #tx >= 16 then
        log.warn("protocol", "tx_capacity")
        return false
    end
    tx[#tx+1] = raw .. "\n"
    return true
end

local function frame(raw)
    local obj = json.decode(raw)
    if type(obj) ~= "table" or obj.v ~= 1 then return end
    -- Identity discovery never enables SMS transmission or acknowledges stored data.
    if obj.type == "discover" and type(obj.nonce) == "string" and #obj.nonce == 32 then
        M.send({type="device_info", nonce=obj.nonce, project_version=VERSION, mode=M.mode})
        return
    end
    if obj.device_id ~= device.id then return end
    if obj.type == "hello" and type(obj.nonce) == "string" and #obj.nonce == 32 then
        M.ready = true
        M.send({type="hello_ack", nonce=obj.nonce, boot_count=M.boot_count,
                mode=M.mode, project_version=VERSION, echo="中文 USB 握手\n第二行"})
    elseif M.ready and M.handler then
        M.handler(obj)
    end
end

function M.init(boot_count, mode)
    M.boot_count, M.mode = boot_count, mode
    assert(uart.setup(id, 115200, 8, 1) == 0, "VUART setup failed")
    uart.on(id, "receive", function()
        while true do
            local data = uart.read(id, 1024)
            if not data or #data == 0 then break end
            for i=1,#data do
                local b = data:sub(i,i)
                if b == "\n" then
                    if not dropping and #buffer > 0 then
                        local ok = pcall(frame, buffer)
                        if not ok then log.warn("protocol", "invalid_frame") end
                    end
                    buffer, dropping = "", false
                elseif not dropping then
                    buffer = buffer .. b
                    if #buffer > MAX then buffer, dropping = "", true end
                end
            end
        end
    end)
    sys.subscribe("VUART_STATE", function(vuart, state)
        if vuart == id and state == false then M.ready = false; tx = {}; buffer = ""; dropping = false end
    end)
    sys.taskInit(function()
        while true do
            if #tx > 0 then
                local data = table.remove(tx, 1)
                for pos=1,#data,512 do
                    local piece = data:sub(pos,pos+511)
                    local count = uart.write(id, piece)
                    if count ~= #piece then
                        uart.write(id, "\n")
                        log.warn("protocol", "usb_short_write")
                        break
                    end
                    sys.wait(5)
                end
            else sys.wait(20) end
        end
    end)
    log.info("protocol", "VUART_0 initialized", id)
end

return M
