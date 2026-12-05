"""One JSON request over stdin; no credentials in argv or diagnostic output."""
import argparse
import datetime
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import sys
import time
import urllib.request
import uuid

os.environ['AIR8780_DESKTOP'] = '1'
from app_paths import DATA_ROOT, RESOURCE_ROOT
import desktop_services as services
import discovery
import imessage
from notify import webhook_provider, send, PushError
from protocol import Decoder, encode, ID
from store import Store

VERSION = '0.2.0-beta.1'
CONFIG = DATA_ROOT/'config.local.json'
ERRORS = {
 'imessage_probe_failed':'后台账号测试未完成。请检查 Mac 信息登录状态及自动化授权，再重新测试。',
 'imessage_probe_unconfirmed':'后台测试未得到确认，可能正在等待系统授权。不要反复点击发送；先检查手机及系统弹窗。',
 'install_app_first':'请先点击“安装到应用程序”，再启动后台转发。',
 'device_busy':'设备正被其他程序占用。请先暂停旧接收程序；本应用不会自动停止它。',
 'device_not_ready':'没有收到模块身份。请检查硬件准备状态；旧版程序需升级后配对。',
 'no_device':'没有找到对应接口。请检查数据线；首次刷写需按住 USB-BOOT 再插线。',
 'wrong_device':'所选接口不是本应用识别的设备，已停止操作。',
 'multiple_devices':'找到多个接口，请在列表中明确选择。',
 'not_paired':'请先完成硬件准备和设备配对。',
 'not_tested':'请先测试并确认群里收到配置测试，再启用转发。',
 'existing_identity':'不能将现有队列改绑到另一设备。请先处理原设备队列。',
 'flash_confirmation':'请先确认实物为 Air8780H1 / Air780EHM，并同意替换模块程序。',
 'download_checksum':'官方下载文件校验失败，已停止刷写。',
 'flash_failed':'刷写未完成。保持供电，按 USB-BOOT 重新进入下载模式后重试。不要把失败状态当作已准备。',
 'invalid_webhook':'请输入完整的飞书或企业微信机器人 HTTPS 地址。',
 'pending_route':'还有未完成的短信，暂不能更换接收群。请先处理待发队列。',
 'independent_account':'请先确认 Mac 已登录独立发送 Apple 账号，手机保留原账号。',
 'busy':'另一个配置或刷写操作正在进行，请稍后再试。',
 'same_account':'发送和接收应使用两个独立 Apple 账号；请在“信息”中检查发送账号。',
}


def setup_data():
    DATA_ROOT.mkdir(mode=0o700,parents=True,exist_ok=True)
    for name in ('state','logs','cache'):(DATA_ROOT/name).mkdir(mode=0o700,exist_ok=True)


def read_config():
    if not CONFIG.exists():return {'provider':'wecom','push_enabled':False,'imessage':{'enabled':False}}
    if CONFIG.stat().st_mode & 0o077:raise RuntimeError('config_permissions')
    return json.loads(CONFIG.read_text())


def save_config(cfg):
    from system_probe import atomic_json
    atomic_json(CONFIG,cfg)


def legacy_busy():
    for target in ('system/cn.hailang.telecom-sms-forwarder.receiver',
                   'gui/'+str(os.getuid())+'/cn.hailang.telecom-sms-forwarder'):
        if services.run('print',target).returncode==0:return True
    return False


def candidates(download=False):
    # USB IDs cannot identify every board revision: physical confirmation is still required for flash.
    return [p for p in discovery.ports() if
            (p.get('idVendor')==0x19D1 and p.get('idProduct')==1 and p.get('bInterfaceNumber')==7)
            or (download and p.get('idVendor')==0x17D1 and p.get('idProduct')==1)]


def select_port(value, download=False):
    matches=[p for p in candidates(download) if p['port']==value]
    if not matches:raise RuntimeError('wrong_device')
    if len(matches)!=1:raise RuntimeError('multiple_devices')
    return matches[0]


def pair(port):
    if legacy_busy() or services.loaded('receiver'):raise RuntimeError('device_busy')
    selected=select_port(port)
    import serial
    nonce=uuid.uuid4().hex;decoder=Decoder()
    try:
        with serial.Serial(port,115200,timeout=.2,write_timeout=2,exclusive=True) as link:
            link.write(encode({'v':1,'type':'discover','nonce':nonce}))
            deadline=time.monotonic()+6
            while time.monotonic()<deadline:
                for frame in decoder.feed(link.read(4096)):
                    if frame.get('type')=='device_info' and frame.get('nonce')==nonce:
                        identity=frame.get('device_id','')
                        if not isinstance(identity,str) or not ID.fullmatch(identity):continue
                        if frame.get('mode')!='sms':raise RuntimeError('device_not_ready')
                        cfg=read_config()
                        if cfg.get('device_id') and cfg['device_id']!=identity:raise RuntimeError('existing_identity')
                        cfg.update(device_id=identity,device_name='短信转发器',usb_serial=selected.get('USB Serial Number',''),
                                   usb_location=selected.get('locationID'),module_version=str(frame.get('project_version','')))
                        cfg.pop('pending_flash_identity',None)
                        save_config(cfg)
                        return {'paired':True,'module_version':cfg['module_version']}
    except serial.SerialException:raise RuntimeError('device_busy') from None
    raise RuntimeError('device_not_ready')


def transport_config(request):
    cfg=read_config();url=request.get('webhook','').strip()
    if not url:url=cfg.get('webhook','')
    provider=webhook_provider(url)
    if not provider:raise RuntimeError('invalid_webhook')
    secret=request.get('secret','')
    if not secret and url==cfg.get('webhook'):secret=cfg.get('signing_secret','')
    cfg.update(webhook=url,provider=provider,signing_secret=secret if provider=='feishu' else '',push_enabled=True,http_direct=True)
    return cfg


def test_http(request):
    cfg=transport_config(request)
    old=read_config()
    if old.get('webhook') and (old.get('webhook')!=cfg['webhook'] or old.get('provider')!=cfg['provider']):
        db_path=DATA_ROOT/'state/messages.sqlite3'
        if db_path.exists():
            with sqlite3.connect(db_path.as_uri()+'?mode=ro',uri=True) as db:
                if db.execute("select count(*) from deliveries where state!='sent'").fetchone()[0]:raise RuntimeError('pending_route')
    text='【Air8780 配置测试】这是一条安装向导测试，不是真实短信。'+datetime.datetime.now().strftime(' %H:%M:%S')
    send(cfg,text)
    # API acceptance is only a prerequisite; the user separately confirms the target group.
    save_config(cfg | {'http_test_accepted':True,'http_test_confirmed':False})
    return {'api_accepted':True,'message':'平台 API 已接受测试。请检查目标群，收到后勾选确认。'}


def start(request):
    if legacy_busy():raise RuntimeError('device_busy')
    cfg=read_config()
    if not cfg.get('device_id'):raise RuntimeError('not_paired')
    if not (cfg.get('http_test_accepted') and request.get('confirmed')):raise RuntimeError('not_tested')
    services.stop()
    store=Store(DATA_ROOT/'state/messages.sqlite3',cfg['provider'],cfg.get('imessage'));store.db.close()
    cfg['http_test_confirmed']=True;save_config(cfg)
    services.start(cfg.get('imessage',{}).get('enabled',False))
    return {'started':True,'message':'已启动。登录此 Mac 后会自动运行；可以关闭向导或锁屏。请发送真实短信验收。'}


def probe_paths(token):
    if not re.fullmatch('[a-f0-9]{32}',token):raise RuntimeError('invalid_probe')
    return (DATA_ROOT/'state'/(token+'.request.json'),DATA_ROOT/'state'/(token+'.result.json'))


def probe_worker(token):
    from system_probe import atomic_json
    request_path,result_path=probe_paths(token)
    try:
        request=json.loads(request_path.read_text())
        cfg=imessage.configure(request['recipient'])
        cfg['verify_receipts']=bool(request.get('verify_receipts'))
        body='【Air8780 iMessage 配置测试】请确认手机锁屏通知、声音及打开前未读。'+token[:6]
        # One-shot launchd context matches the later background sender's TCC identity.
        imessage.send(cfg['recipient'],cfg['account_id'],body)
        atomic_json(result_path,{'ok':True,'config':cfg})
    except Exception:
        atomic_json(result_path,{'ok':False})


def execute_imessage_probe(request):
    from system_probe import atomic_json
    token=uuid.uuid4().hex;request_path,result_path=probe_paths(token)
    atomic_json(request_path,{'recipient':request['recipient'],'verify_receipts':bool(request.get('verify_receipts'))})
    plist_path=DATA_ROOT/'state'/(token+'.plist')
    plist_path.write_bytes(__import__('plistlib').dumps(services.probe_definition(token)))
    plist_path.chmod(0o600)
    try:
        result=services.run('bootstrap',services.DOMAIN,str(plist_path))
        if result.returncode:raise RuntimeError('imessage_probe_failed')
        deadline=time.monotonic()+65
        while time.monotonic()<deadline:
            if result_path.exists():
                result=json.loads(result_path.read_text())
                if not result.get('ok'):raise RuntimeError('imessage_probe_failed')
                return result['config']
            time.sleep(.3)
        raise RuntimeError('imessage_probe_unconfirmed')
    finally:
        services.run('bootout',services.DOMAIN+'/'+services.PREFIX+'probe.'+token)
        for path in (request_path,result_path,plist_path):path.unlink(missing_ok=True)


def account_test(request):
    if request.get('independent_account') is not True:raise RuntimeError('independent_account')
    recipient=request.get('recipient','').strip()
    config=read_config();config.pop('imessage_pending',None);save_config(config)
    if not imessage.valid_recipient(recipient):raise RuntimeError('invalid_imessage_recipient')
    cfg=execute_imessage_probe(request | {'recipient':recipient})
    config=read_config();config['imessage_pending']=cfg;save_config(config)
    return {'submitted':True,'message':'已提交给“信息”，不代表手机已收到。手机确认提醒正常后再启用此通道。'}


def confirm_account(request):
    if request.get('confirmed') is not True:raise RuntimeError('not_tested')
    cfg=read_config();pending=cfg.pop('imessage_pending',None)
    if not pending or request.get('recipient','').strip()!=pending['recipient']:raise RuntimeError('not_tested')
    if imessage.connected_account_id()!=pending['account_id']:raise RuntimeError('not_tested')
    cfg['imessage']=pending;save_config(cfg)
    if services.loaded('receiver'):
        services.stop();services.start(True)
    return {'enabled':True}


def checked_download(url,path,expected):
    import ssl,certifi
    if path.exists() and hashlib.sha256(path.read_bytes()).hexdigest()==expected:return
    temporary=path.with_suffix('.download')
    request=urllib.request.Request(url)
    with urllib.request.urlopen(request,timeout=60,context=ssl.create_default_context(cafile=certifi.where())) as response:
        with temporary.open('wb') as out:
            total=0
            while chunk:=response.read(65536):
                total+=len(chunk)
                if total>40_000_000:raise RuntimeError('download_checksum')
                out.write(chunk)
    if hashlib.sha256(temporary.read_bytes()).hexdigest()!=expected:
        temporary.unlink(missing_ok=True);raise RuntimeError('download_checksum')
    os.replace(temporary,path)


def prepare_scripts(destination,identity):
    if destination.exists():shutil.rmtree(destination)
    destination.mkdir(mode=0o700,parents=True)
    for name in ('main.lua','business.lua','queue.lua','receipt_clock.lua'):
        shutil.copyfile(RESOURCE_ROOT/'module'/name,destination/name)
    shutil.copyfile(RESOURCE_ROOT/'vendor/exair153x_wdt.lua',destination/'exair153x_wdt.lua')
    if not ID.fullmatch(identity):raise RuntimeError('wrong_device')
    (destination/'device.lua').write_text('return {id='+json.dumps(identity)+',name="SMS forwarder"}\n')


def flash(request):
    if request.get('confirmed_h1_ehm') is not True:raise RuntimeError('flash_confirmation')
    if legacy_busy() or services.loaded('receiver'):raise RuntimeError('device_busy')
    port=request.get('port','');select_port(port,True)
    # Download-mode USB ID must be present; never flash a runtime/business interface by guesswork.
    p=select_port(port,True)
    if p.get('idVendor')!=0x17D1:raise RuntimeError('no_device')
    source=json.loads((RESOURCE_ROOT/'docs/sources.json').read_text())['firmware/LuatOS-SoC_V2056_Air780EHM_102.soc']
    firmware=DATA_ROOT/'cache/air780ehm-v2056-102.soc'
    checked_download(source['url'],firmware,source['sha256'])
    cfg=read_config();identity=cfg.get('device_id') or cfg.get('pending_flash_identity') or 'air8780-'+uuid.uuid4().hex
    cfg['pending_flash_identity']=identity;save_config(cfg)
    stage=DATA_ROOT/'cache/module-scripts';prepare_scripts(stage,identity)
    result=subprocess.run([str(RESOURCE_ROOT/'tools/luatos-cli'),'flash','run','--soc',str(firmware),
                           '--port',port,'--script',str(stage),'--format','json'],
                          stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=300)
    if result.returncode:raise RuntimeError('flash_failed')
    # Pairing is mandatory after flash; do not claim SIM or service readiness here.
    return {'flashed':True,'message':'刷写工具报告完成。请拔线后正常接入，再点击“识别并配对”。'}


def status():
    cfg=read_config();queue={}
    path=DATA_ROOT/'state/messages.sqlite3'
    if path.exists():
        db=sqlite3.connect(path.as_uri()+'?mode=ro',uri=True)
        try:
            queue={state:count for state,count in db.execute('select state,count(*) from deliveries group by state')}
        finally:db.close()
    module_path=DATA_ROOT/'state/module-status.json'
    try:module=json.loads(module_path.read_text()) if module_path.exists() else {}
    except (ValueError,OSError):module={}
    return {'version':VERSION,'paired':bool(cfg.get('device_id')),'provider':cfg.get('provider'),
            'has_webhook':bool(cfg.get('webhook')),'http_test_confirmed':bool(cfg.get('http_test_confirmed')),
            'imessage_enabled':bool(cfg.get('imessage',{}).get('enabled')),'data_path':str(DATA_ROOT),
            'receiver':services.loaded('receiver'),'imessage_agent':services.loaded('imessage'),
            'legacy_busy':legacy_busy(),'queue':queue,'module':module,
            'startup':'after_login','imessage_receipts_enabled':bool(cfg.get('imessage',{}).get('verify_receipts'))}


def dispatch(request):
    action=request.get('action')
    if action=='status':return status()
    if action=='devices':return {'devices':candidates(True),'legacy_busy':legacy_busy()}
    if action=='pair':return pair(request.get('port',''))
    if action=='test_http':return test_http(request)
    if action=='start':return start(request)
    if action=='stop':services.stop();return {'stopped':True}
    if action=='uninstall':services.uninstall();return {'uninstalled':True,'data_retained':True}
    if action=='test_imessage':return account_test(request)
    if action=='confirm_imessage':return confirm_account(request)
    if action=='disable_imessage':
        cfg=read_config();cfg['imessage']={'enabled':False};save_config(cfg)
        if services.loaded('receiver'):services.stop();services.start(False)
        return {'enabled':False}
    if action=='flash':return flash(request)
    raise RuntimeError('unknown_action')


def main():
    os.umask(0o077);setup_data()
    if len(sys.argv)==3 and sys.argv[1]=='--probe':
        probe_worker(sys.argv[2]);return
    if len(sys.argv)==3 and sys.argv[1]=='--service':
        import forwarder
        forwarder.main(sys.argv[2]);return
    try:
        raw=sys.stdin.buffer.read(100_001)
        if len(raw)>100_000:raise ValueError('request_too_large')
        request=json.loads(raw)
        if not isinstance(request,dict):raise ValueError('invalid_request')
        action=request.get('action','')
        if action in ('status','devices'):value=dispatch(request)
        else:
            with (DATA_ROOT/'state/setup.lock').open('a') as lock:
                try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
                except BlockingIOError:raise RuntimeError('busy') from None
                value=dispatch(request)
        print(json.dumps({'ok':True,'result':value},ensure_ascii=False))
    except Exception as exc:
        # Never emit raw OS/network exceptions that can contain a webhook or SMS.
        code=str(exc) if isinstance(exc,(RuntimeError,PushError)) else type(exc).__name__
        code=code if re.fullmatch('[a-zA-Z0-9_]+',code) else type(exc).__name__
        print(json.dumps({'ok':False,'error':code,'message':ERRORS.get(code,'操作未完成（'+code+'）。请检查设备、账号或网络后重试。')},ensure_ascii=False))


if __name__=='__main__':main()
