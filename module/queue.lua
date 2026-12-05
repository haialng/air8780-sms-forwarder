-- Chunked fskv records: message manifest is committed LAST and removed FIRST.
-- Reserve sequence before writing; power failure may skip numbers, never reuse them.
local M = {items={}, bytes=0, alert_count=0}
local device = require("device")
local SLOTS, CHUNK, MAX_FRAME, BUDGET = 8, 3000, 24000, 36000
local function manifest(slot) return "ts_m_"..slot end
local function chunkkey(slot, n) return "ts_c_"..slot.."_"..n end

function M.init()
    assert(fskv.init(), "queue fskv init failed")
    M.sequence = fskv.get("ts_sequence") or 0
    M.alert_count = fskv.get("ts_alerts") or 0
    for slot=1,SLOTS do
        local meta = fskv.get(manifest(slot))
        if meta then
            assert(type(meta)=="table" and type(meta.n)=="number" and meta.n<=8, "queue manifest corrupt")
            local chunks = {}
            for n=1,meta.n do chunks[n]=assert(fskv.get(chunkkey(slot,n)), "queue chunk missing") end
            local raw=table.concat(chunks)
            local obj=json.decode(raw)
            assert(#raw==meta.len and obj and obj.message_id==meta.mid, "queue record corrupt")
            M.items[#M.items+1]={slot=slot, raw=raw, mid=meta.mid, n=meta.n, sequence=meta.sequence}
            M.bytes=M.bytes+#raw
        end
    end
    table.sort(M.items, function(a,b) return a.sequence < b.sequence end)
end

function M.alert(code)
    M.alert_count=M.alert_count+1
    fskv.set("ts_alerts", M.alert_count)
    log.error("queue", code, "alerts", M.alert_count, "depth", #M.items)
end

function M.new_message(sender, text, metas, received)
    local seq=M.sequence+1
    assert(seq<9000000000000000, "sequence exhausted")
    if not fskv.set("ts_sequence", seq) then return nil,"sequence_write_failed" end
    M.sequence=seq
    local stamp={}
    if type(metas)=="table" then
        for _,k in ipairs({"year","mon","day","hour","min","sec","tz","refNum","seqNum","maxNum"}) do
            if type(metas[k])=="number" then stamp[k]=metas[k] end
        end
    end
    local obj={v=1, type="sms", device_id=device.id, device_name=device.name,
               message_id=string.format("%.0f",seq), sender=sender, text=text,
               received_at=stamp, time_confidence=stamp.year and "sms_metadata_unverified" or "unknown",
               module_received_at=received}
    local raw=json.encode(obj)
    if type(raw)~="string" or #raw>MAX_FRAME then return nil,"message_exceeds_capacity" end
    return {raw=raw, mid=obj.message_id, sequence=seq}
end

function M.save(item)
    if #M.items>=SLOTS or M.bytes+#item.raw>BUDGET then return false end
    local used={}
    for _,x in ipairs(M.items) do used[x.slot]=true end
    local slot
    for i=1,SLOTS do if not used[i] then slot=i; break end end
    local n=math.ceil(#item.raw/CHUNK)
    for i=1,n do
        if not fskv.set(chunkkey(slot,i), item.raw:sub((i-1)*CHUNK+1,i*CHUNK)) then return false end
    end
    if not fskv.set(manifest(slot), {mid=item.mid,n=n,len=#item.raw,sequence=item.sequence}) then return false end
    item.slot,item.n=slot,n
    M.items[#M.items+1]=item
    M.bytes=M.bytes+#item.raw
    return true
end

function M.ack(mid)
    for i,item in ipairs(M.items) do
        if item.mid==mid then
            if not fskv.del(manifest(item.slot)) then return false end
            table.remove(M.items,i)
            M.bytes=M.bytes-#item.raw
            for n=1,8 do fskv.del(chunkkey(item.slot,n)) end
            return true
        end
    end
    return false
end

return M
