"""Show the persisted module SMS-callback time; label legacy Mac time separately."""
import datetime
from zoneinfo import ZoneInfo

BEIJING=ZoneInfo('Asia/Shanghai')


def mac_receipt_label(stored):
    if not isinstance(stored,str):return '接收时间未记录'
    try:
        value=datetime.datetime.fromisoformat(stored.replace('Z','+00:00'))
        if value.tzinfo is None or value.utcoffset() is None:return '接收时间未记录'
        return 'Mac入库：'+value.astimezone(BEIJING).strftime('%Y-%m-%d %H:%M:%S')+'（北京时间）'
    except (ValueError,OverflowError):return '接收时间未记录'


def receipt_label(stored,frame=None):
    stamp=frame.get('module_received_at') if isinstance(frame,dict) else None
    if (isinstance(stamp,dict) and stamp.get('clock_synced') is True
            and stamp.get('clock_source')=='cellular_network'
            and type(stamp.get('unix_s')) is int and 1704067200<=stamp['unix_s']<4102444800):
        value=datetime.datetime.fromtimestamp(stamp['unix_s'],datetime.timezone.utc)
        return '接收：'+value.astimezone(BEIJING).strftime('%Y-%m-%d %H:%M:%S')+'（北京时间）'
    label='模块接收时间未校准' if isinstance(stamp,dict) else '模块接收时间未记录'
    mac=mac_receipt_label(stored)
    return label+('\n'+mac if mac!='接收时间未记录' else '')
