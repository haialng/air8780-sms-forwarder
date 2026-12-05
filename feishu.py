"""Feishu transport. No redirects, URL/body/secret never included in errors."""
import base64
import hashlib
import hmac
import json
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request

import certifi


class PushError(Exception):
    def __init__(self, code, permanent=False, delay=0):
        super().__init__(code)
        self.permanent = permanent
        self.delay = delay


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def payload(text, secret='', now=None):
    body = {'msg_type': 'text', 'content': {'text': text}}
    if secret:
        stamp = str(int(time.time() if now is None else now))
        sign = hmac.new((stamp + '\n' + secret).encode(), b'', hashlib.sha256).digest()
        body.update(timestamp=stamp, sign=base64.b64encode(sign).decode())
    return body


def valid_webhook(url):
    try:
        u = urllib.parse.urlsplit(url)
        return (u.scheme == 'https' and u.hostname == 'open.feishu.cn'
                and u.port in (None, 443) and not u.username and not u.password
                and not u.query and not u.fragment
                and u.path.startswith('/open-apis/bot/v2/hook/')
                and len(u.path.removeprefix('/open-apis/bot/v2/hook/')) >= 20)
    except ValueError:
        return False


def send(config, text):
    if not config.get('push_enabled') or not valid_webhook(config.get('webhook', '')):
        raise PushError('receiver_not_configured', permanent=True)
    raw = json.dumps(payload(text, config.get('signing_secret', '')),
                     ensure_ascii=False).encode()
    # Official request maximum is 20 KB; keep ample headroom, count encoded bytes.
    if len(raw) > 18000:
        raise PushError('payload_too_large', permanent=True)
    handlers=[NoRedirect(),urllib.request.HTTPSHandler(
            context=ssl.create_default_context(cafile=certifi.where()))]
    if config.get('http_direct'):handlers.insert(0,urllib.request.ProxyHandler({}))
    opener = urllib.request.build_opener(*handlers)
    request = urllib.request.Request(config['webhook'], data=raw,
                                    headers={'Content-Type': 'application/json; charset=utf-8'})
    try:
        with opener.open(request, timeout=15) as response:
            status = response.status
            result = json.loads(response.read(65536))
    except urllib.error.HTTPError as exc:
        raise PushError('http_' + str(exc.code),
                        permanent=300 <= exc.code < 500 and exc.code not in (408, 429)) from None
    except (OSError, ValueError, urllib.error.URLError):
        raise PushError('network_or_invalid_response') from None
    if not 200 <= status < 300:
        raise PushError('http_' + str(status))
    if not isinstance(result, dict):
        raise PushError('invalid_response')
    # Current API returns code; old success response uses StatusCode.
    code = result.get('code', result.get('StatusCode'))
    if type(code) is not int:
        raise PushError('invalid_business_code')
    if code != 0:
        # Official custom-bot guide: 9499 = malformed request, 11232 = rate limit.
        transient = code in (99991400, 99991401, 99991403, 11232)
        raise PushError('feishu_' + str(code)[:24], permanent=not transient,
                        delay=60 if transient else 0)


def segments(frame, mac_received):
    # Bound escaped JSON size, so control characters cannot defeat the byte limit.
    chunks, chunk = [], ''
    for char in frame['text']:
        if len(json.dumps(chunk + char, ensure_ascii=False).encode()) > 10000:
            chunks.append(chunk)
            chunk = ''
        chunk += char
    chunks.append(chunk)
    stamp = json.dumps(frame['received_at'], ensure_ascii=False, separators=(',', ':'))
    return [f"【电信短信】{frame['device_name']}\n"
            f"编号：{frame['device_id']}/{frame['message_id']} ({i+1}/{len(chunks)})\n"
            f"发送方：{frame['sender']}\n短信时间（未核验）：{stamp}\n"
            f"Mac 入库时间：{mac_received}\n{part}"
            for i, part in enumerate(chunks)]
