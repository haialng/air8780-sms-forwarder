#!/usr/bin/env python3
"""Manage this user's single launchd/caffeinate job. No global pmset writes."""
import argparse
import fcntl
import getpass
import json
import os
from pathlib import Path
import plistlib
import subprocess
import sys
import time

from forwarder import ROOT, CONFIG, load_config
from notify import webhook_provider, send
from store import Store
import imessage
import unattended

LABEL = 'cn.hailang.telecom-sms-forwarder'
PLIST = Path.home() / 'Library/LaunchAgents' / (LABEL + '.plist')
DOMAIN = 'gui/' + str(os.getuid())
TARGET = DOMAIN + '/' + LABEL


def generate():
    config = {
        'Label': LABEL,
        'ProgramArguments': ['/usr/bin/caffeinate', '-i', str(ROOT/'.venv/bin/python'),
                             '-u', str(ROOT/'forwarder.py')],
        'WorkingDirectory': str(ROOT), 'RunAtLoad': True, 'KeepAlive': True,
        'ThrottleInterval': 10, 'ProcessType': 'Background', 'Umask': 0o077,
        'StandardOutPath': str(ROOT/'logs/launchd.out.log'),
        'StandardErrorPath': str(ROOT/'logs/launchd.err.log'),
    }
    generated = ROOT/'build'/PLIST.name
    generated.parent.mkdir(exist_ok=True)
    generated.write_bytes(plistlib.dumps(config))
    return generated


def command(*args, check=True):
    return subprocess.run(['/bin/launchctl', *args], check=check)


def loaded():
    if unattended.installed():
        return unattended.job('system/'+unattended.RECEIVER).returncode==0
    return subprocess.run(['/bin/launchctl','print',TARGET],capture_output=True).returncode==0


def stop():
    if unattended.installed():return unattended.stop()
    if loaded():command('bootout',TARGET)
    # bootout can return before launchd finishes removing the job and utility.
    for _ in range(40):
        free=True
        with (ROOT/'state/receiver.lock').open('a') as lock:
            try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            except BlockingIOError:free=False
        if not loaded() and free:return
        time.sleep(.5)
    raise SystemExit('Service is still stopping; inspect launchd status before restarting.')


def start():
    if unattended.installed():return unattended.start()
    if loaded():
        print('Service already loaded.');return
    # launchd's removal completion can lag its print result very briefly.
    for _ in range(10):
        result=subprocess.run(['/bin/launchctl','bootstrap',DOMAIN,str(PLIST)],capture_output=True)
        if result.returncode==0:return
        time.sleep(.5)
    raise SystemExit('Could not bootstrap this user LaunchAgent; inspect service status and plist.')


def save_config(config):
    temporary=CONFIG.with_suffix('.tmp')
    fd=os.open(temporary,os.O_WRONLY|os.O_CREAT|os.O_TRUNC,0o600)
    with os.fdopen(fd,'w') as out:
        json.dump(config,out,ensure_ascii=False,indent=2);out.flush();os.fsync(out.fileno())
    os.replace(temporary,CONFIG)


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser()
    parser.add_argument('action', choices=['generate','install','start','stop','restart',
                                          'uninstall','status','queue','retry','configure','test-notification',
                                          'configure-imessage','test-imessage','disable-imessage','retry-imessage'])
    action=parser.parse_args().action
    if action=='install' and not unattended.installed() and load_config().get('deployment')=='system_receiver':
        print(json.dumps(unattended.install(),ensure_ascii=False));return
    if unattended.installed() and action in ('generate','install','start','stop','restart','uninstall','status'):
        if action=='generate':print(json.dumps(unattended.prepare(),ensure_ascii=False))
        elif action=='status':print(json.dumps(unattended.status(),ensure_ascii=False,indent=2))
        elif action=='install':unattended.start()
        else:getattr(unattended,action)()
        return
    if action=='generate': print(generate())
    elif action=='install':
        data=generate().read_bytes()
        PLIST.parent.mkdir(exist_ok=True,parents=True)
        if PLIST.exists() and PLIST.read_bytes()!=data:
            raise SystemExit('Existing plist differs; inspect before replacing: '+str(PLIST))
        PLIST.write_bytes(data);PLIST.chmod(0o600)
        start()
    elif action=='start': start()
    elif action=='stop': stop()
    elif action=='restart':
        stop()
        start()
    elif action=='uninstall':
        stop()
        if PLIST.exists():PLIST.unlink()
        print('LaunchAgent removed; local config, messages and logs retained.')
    elif action=='status': command('print',TARGET,check=False)
    elif action in ('queue','retry','retry-imessage'):
        config=load_config()
        store=Store(ROOT/'state/messages.sqlite3',config.get('provider','feishu'),config.get('imessage'))
        if action=='retry':store.retry()
        if action=='retry-imessage':store.retry_imessage()
        print(json.dumps(store.status(),ensure_ascii=False));store.db.close()
    elif action=='configure':
        config=load_config()
        url=getpass.getpass('自己的企业微信或飞书 Webhook（输入隐藏）：').strip()
        provider=webhook_provider(url)
        if not provider:raise SystemExit('Unsupported or invalid HTTPS webhook')
        secret=getpass.getpass('飞书签名密钥（输入隐藏；未开启可留空）：').strip() if provider=='feishu' else ''
        if loaded():stop()
        if config.get('provider','feishu')!=provider:
            store=Store(ROOT/'state/messages.sqlite3');store.resegment_unsent(provider);store.db.close()
        config.update(webhook=url,provider=provider,signing_secret=secret,push_enabled=True)
        save_config(config)
        print('已保存到本机 600 权限配置。先执行 test-notification，再重启服务。')
    elif action=='test-notification':
        send(load_config(),'【电信短信 · 配置测试】这是 Mac 发出的测试通知，不是真实短信。')
        print('Receiver API accepted the configuration test; confirm it in your chosen group.')
    elif action=='configure-imessage':
        recipient=getpass.getpass('iPhone 已启用的 iMessage 手机号（+国家区号）或邮箱：').strip()
        cfg=imessage.configure(recipient)
        imessage.send(cfg['recipient'],cfg['account_id'],'【短信转发 iMessage 配置测试】这是本机配置测试，不是真实短信。')
        if loaded():stop()
        config=load_config();config['imessage']=cfg;save_config(config)
        print('iMessage 配置已保存；测试已交给信息 App。确认 iPhone 收到后启动服务。')
    elif action=='test-imessage':
        cfg=load_config().get('imessage',{})
        imessage.send(cfg.get('recipient'),cfg.get('account_id'),'【短信转发 iMessage 配置测试】这是本机配置测试，不是真实短信。')
        print('测试已交给信息 App；请在 iPhone 确认接收。')
    elif action=='disable-imessage':
        if loaded():stop()
        config=load_config();config.setdefault('imessage',{})['enabled']=False;save_config(config)
        start()
        print('已停用 iMessage 并恢复接收服务；企业微信继续发送，已有 iMessage 队列保留。')


if __name__=='__main__':main()
