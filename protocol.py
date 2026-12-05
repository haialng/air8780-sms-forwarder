"""Version 1: bounded UTF-8 NDJSON, decoded only after a complete line."""
import json
import re

MAX_FRAME = 32768
ID = re.compile(r'^[A-Za-z0-9_-]{1,80}$')


def encode(frame):
    data = json.dumps(frame, ensure_ascii=False, separators=(',', ':'),
                      allow_nan=False).encode('utf-8')
    if len(data) > MAX_FRAME:
        raise ValueError('frame_too_long')
    return data + b'\n'


class Decoder:
    def __init__(self):
        self.buffer = bytearray()
        self.discard = False
        self.errors = 0

    def feed(self, data):
        result = []
        # Byte iteration bounds memory even if the sender never supplies a newline.
        for byte in data:
            if byte == 10:
                if not self.discard and self.buffer:
                    try:
                        obj = json.loads(self.buffer.decode('utf-8'),
                                         parse_constant=lambda _: (_ for _ in ()).throw(ValueError()))
                        if not isinstance(obj, dict) or type(obj.get('v')) is not int or obj['v'] != 1:
                            raise ValueError()
                        result.append(obj)
                    except (ValueError, UnicodeError):
                        self.errors += 1
                self.buffer.clear()
                self.discard = False
            elif not self.discard:
                self.buffer.append(byte)
                if len(self.buffer) > MAX_FRAME:
                    self.errors += 1
                    self.buffer.clear()
                    self.discard = True
        return result


def validate_sms(frame, device):
    if frame.get('type') != 'sms' or frame.get('device_id') != device:
        raise ValueError('invalid_device_or_type')
    for key in ('device_id', 'message_id'):
        if not isinstance(frame.get(key), str) or not ID.fullmatch(frame[key]):
            raise ValueError('invalid_id')
    for key, limit in (('sender', 256), ('text', 20000), ('device_name', 256)):
        if not isinstance(frame.get(key), str) or len(frame[key].encode('utf-8')) > limit:
            raise ValueError('invalid_' + key)
    if not isinstance(frame.get('received_at'), dict):
        raise ValueError('invalid_received_at')
    if frame.get('time_confidence') not in ('sms_metadata_unverified', 'unknown'):
        raise ValueError('invalid_time_confidence')
    if 'module_received_at' in frame:
        stamp=frame['module_received_at']
        if (not isinstance(stamp,dict) or type(stamp.get('unix_s')) is not int
                or type(stamp.get('clock_synced')) is not bool
                or type(stamp.get('boot_count')) is not int or stamp['boot_count']<1
                or stamp.get('clock_source') not in ('cellular_network','unsynchronized')):
            raise ValueError('invalid_module_received_at')
        if stamp['clock_synced'] and (stamp['clock_source']!='cellular_network'
                                      or not 1704067200<=stamp['unix_s']<4102444800):
            raise ValueError('invalid_module_received_at')
    return frame
