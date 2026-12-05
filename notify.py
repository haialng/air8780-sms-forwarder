"""Selected HTTP adapter and shared formatting; iMessage has its own outbox."""
import json
import re
import ssl
import urllib.error
import urllib.parse
import urllib.request

import certifi
import feishu
from receipt_time import receipt_label

PushError=feishu.PushError


def webhook_provider(url):
    if feishu.valid_webhook(url):return 'feishu'
    try:
        u=urllib.parse.urlsplit(url)
        query=urllib.parse.parse_qs(u.query,keep_blank_values=True)
        if (u.scheme=='https' and u.hostname=='qyapi.weixin.qq.com'
                and u.port in (None,443) and not u.username and not u.password
                and u.path=='/cgi-bin/webhook/send' and not u.fragment
                and set(query)=={'key'} and len(query['key'])==1
                and re.fullmatch(r'[A-Za-z0-9_-]{20,128}',query['key'][0])):
            return 'wecom'
    except ValueError:pass
    return None


def send(config,text):
    provider=config.get('provider','feishu')
    if provider=='feishu':return feishu.send(config,text)
    if (provider!='wecom' or not config.get('push_enabled')
            or webhook_provider(config.get('webhook',''))!='wecom'):
        raise PushError('receiver_not_configured',permanent=True)
    if len(text.encode('utf-8'))>2048:
        raise PushError('wecom_text_too_large',permanent=True)
    data=json.dumps({'msgtype':'text','text':{'content':text}},ensure_ascii=False).encode()
    handlers=[feishu.NoRedirect(),urllib.request.HTTPSHandler(
        context=ssl.create_default_context(cafile=certifi.where()))]
    if config.get('http_direct'):handlers.insert(0,urllib.request.ProxyHandler({}))
    opener=urllib.request.build_opener(*handlers)
    request=urllib.request.Request(config['webhook'],data=data,
                                   headers={'Content-Type':'application/json; charset=utf-8'})
    try:
        with opener.open(request,timeout=15) as response:
            status=response.status;result=json.loads(response.read(65536))
    except urllib.error.HTTPError as exc:
        raise PushError('http_'+str(exc.code),
            permanent=300<=exc.code<500 and exc.code not in (408,429)) from None
    except (OSError,ValueError,urllib.error.URLError):
        raise PushError('network_or_invalid_response') from None
    if not 200<=status<300:raise PushError('http_'+str(status))
    if not isinstance(result,dict) or type(result.get('errcode')) is not int:
        raise PushError('invalid_business_code')
    code=result['errcode']
    if code:
        temporary=code in (-1,45009,45011)
        raise PushError('wecom_'+str(code),permanent=not temporary,delay=60 if temporary else 0)


def segments(frame,mac_received,provider='feishu'):
    if provider=='feishu':return feishu.segments(frame,mac_received)
    if provider!='wecom':raise ValueError('unsupported_provider')
    return body_first_segments(frame,2048,mac_received)


def body_first_segments(frame,limit,mac_received=None):
    received=receipt_label(mac_received,frame)
    def footer(i,total):
        part=f" ({i}/{total})" if total>1 else ''
        return f"\n\n— {frame['sender']} · #{frame['message_id']}{part}\n{received}"
    budget=limit-len(footer(99999,99999).encode())
    if budget<4:raise ValueError('message_header_exceeds_capacity')
    chunks=[];chars=[];size=0
    for char in frame['text']:
        n=len(char.encode())
        if size+n>budget:
            chunks.append(''.join(chars));chars=[];size=0
        chars.append(char);size+=n
    chunks.append(''.join(chars))
    return [part+footer(i+1,len(chunks)) for i,part in enumerate(chunks)]
