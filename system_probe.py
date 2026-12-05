"""Explicit one-shot system-context verification; no message content or keys in logs."""
import datetime
import json
import os
from pathlib import Path
import re
import subprocess
import uuid

from notify import send,PushError

from app_paths import DATA_ROOT as ROOT, RESOURCE_ROOT
REQUEST=ROOT/'state/system-probe-request.json'
RESULT=ROOT/'state/system-probe-result.json'


def boot_id():
    return subprocess.check_output(['/usr/sbin/sysctl','-n','kern.bootsessionuuid'],timeout=5).decode().strip()


def console_logged_in():
    return os.stat('/dev/console').st_uid>=500


def atomic_json(path,data):
    temporary=path.with_suffix('.tmp')
    fd=os.open(temporary,os.O_WRONLY|os.O_CREAT|os.O_TRUNC,0o600)
    with os.fdopen(fd,'w') as out:
        json.dump(data,out,ensure_ascii=False,indent=2);out.flush();os.fsync(out.fileno())
    os.replace(temporary,path)


def request(next_boot=False):
    value={'nonce':uuid.uuid4().hex,'after_boot_id':boot_id() if next_boot else None}
    atomic_json(REQUEST,value)
    return value['nonce']


def process_request(config):
    if not REQUEST.exists():return False
    try:
        if REQUEST.stat().st_size>1024:return False
        data=json.loads(REQUEST.read_text())
        if not re.fullmatch('[a-f0-9]{32}',data.get('nonce','')):return False
        current=boot_id()
        if data.get('after_boot_id')==current:return False
        logged=console_logged_in()
        result={'nonce':data['nonce'],'boot_id':current,'uid':os.getuid(),'pid':os.getpid(),
                'console_logged_in':logged,'time':datetime.datetime.now().astimezone().isoformat()}
        try:
            send(config,'【短信转发开机服务测试】\n接收服务已在系统后台运行，企业微信通道正常。\n当前登录状态：'
                 +('已有用户登录。' if logged else '无人登录。')
                 +'\niMessage 会在用户登录后处理自己的待发队列。')
        except PushError as exc:result.update(success=False,error=str(exc))
        else:result['success']=True
        atomic_json(RESULT,result)
        REQUEST.unlink(missing_ok=True)
        return True
    except (OSError,ValueError,subprocess.SubprocessError):return False
