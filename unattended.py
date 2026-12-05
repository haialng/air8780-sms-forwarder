#!/usr/bin/env python3
"""System receiver + per-login iMessage agent deployment and local maintenance."""
import argparse
import datetime
import fcntl
import grp
import json
import os
from pathlib import Path
import plistlib
import pwd
import re
import shlex
import shutil
import signal
import sqlite3
import subprocess
import time

ROOT=Path(__file__).resolve().parent
USER=pwd.getpwuid(ROOT.stat().st_uid)
RECEIVER='cn.hailang.telecom-sms-forwarder.receiver'
IMESSAGE='cn.hailang.telecom-sms-forwarder.imessage'
LEGACY='cn.hailang.telecom-sms-forwarder'
DAEMON=Path('/Library/LaunchDaemons')/(RECEIVER+'.plist')
AGENT=Path(USER.pw_dir)/'Library/LaunchAgents'/(IMESSAGE+'.plist')
OLD_AGENT=AGENT.with_name(LEGACY+'.plist')
DOMAIN='gui/'+str(USER.pw_uid)


def installed():return DAEMON.exists()


def job(target):
    return subprocess.run(['/bin/launchctl','print',target],capture_output=True,text=True)


def make_plists():
    common={'WorkingDirectory':str(ROOT),'RunAtLoad':True,'KeepAlive':True,
            'ThrottleInterval':10,'ProcessType':'Background','Umask':0o077,'ExitTimeOut':40}
    daemon=dict(common,Label=RECEIVER,UserName=USER.pw_name,GroupName=grp.getgrgid(USER.pw_gid).gr_name,
        ProgramArguments=['/usr/bin/caffeinate','-i',str(ROOT/'.venv/bin/python'),'-u',str(ROOT/'forwarder.py'),'--role','receiver'],
        StandardOutPath=str(ROOT/'logs/receiver.launchd.out.log'),StandardErrorPath=str(ROOT/'logs/receiver.launchd.err.log'),
        EnvironmentVariables={'PYTHONUNBUFFERED':'1','PYTHONDONTWRITEBYTECODE':'1','HOME':USER.pw_dir})
    agent=dict(common,Label=IMESSAGE,LimitLoadToSessionType='Aqua',
        ProgramArguments=[str(ROOT/'.venv/bin/python'),'-u',str(ROOT/'forwarder.py'),'--role','imessage'],
        StandardOutPath=str(ROOT/'logs/imessage.launchd.out.log'),StandardErrorPath=str(ROOT/'logs/imessage.launchd.err.log'))
    return daemon,agent


def prepare():
    (ROOT/'build').mkdir(exist_ok=True)
    for label,data in zip((RECEIVER,IMESSAGE),make_plists()):
        (ROOT/'build'/(label+'.plist')).write_bytes(plistlib.dumps(data))
    for name in ('receiver.launchd.out.log','receiver.launchd.err.log','imessage.launchd.out.log','imessage.launchd.err.log'):
        path=ROOT/'logs'/name;path.touch(exist_ok=True);path.chmod(0o600)
    return {'system_job':RECEIVER,'login_job':IMESSAGE,'run_as':USER.pw_name,'automatic_login':False}


def authorize(action):
    command=shlex.join(['/usr/bin/python3',str(ROOT/'system_install.py'),action])
    script='do shell script '+json.dumps(command)+' with administrator privileges'
    # The macOS dialog accepts the password locally; neither code nor chat sees it.
    result=subprocess.run(['/usr/bin/osascript','-e',script],capture_output=True,text=True)
    if result.returncode:
        if '-128' in result.stderr:raise RuntimeError('administrator_dialog_cancelled')
        raise RuntimeError('system_service_action_failed')
    return json.loads(result.stdout)


def agent_start():
    if job(DOMAIN+'/'+IMESSAGE).returncode==0:return
    for _ in range(20):
        result=subprocess.run(['/bin/launchctl','bootstrap',DOMAIN,str(AGENT)],capture_output=True)
        if result.returncode==0:return
        time.sleep(.5)
    raise RuntimeError('imessage_agent_bootstrap_failed')


def agent_stop():
    target=DOMAIN+'/'+IMESSAGE
    if job(target).returncode==0:subprocess.run(['/bin/launchctl','bootout',target],check=True,capture_output=True)
    for _ in range(80):
        if job(target).returncode!=0:return
        time.sleep(.5)
    raise RuntimeError('imessage_agent_still_stopping')


def atomic_config(cfg):
    from system_probe import atomic_json
    atomic_json(ROOT/'config.local.json',cfg)


def install():
    prepare()
    backup=ROOT/'records/pre-unattended-install';backup.mkdir(mode=0o700,exist_ok=True)
    config=ROOT/'config.local.json'
    old=config.read_bytes();saved=backup/'config.local.json';saved.write_bytes(old);saved.chmod(0o600)
    if OLD_AGENT.exists():shutil.copy2(OLD_AGENT,backup/'legacy.plist')
    source=sqlite3.connect(ROOT/'state/messages.sqlite3');dest=sqlite3.connect(backup/'messages.sqlite3')
    source.backup(dest);dest.close();source.close();(backup/'messages.sqlite3').chmod(0o600)
    cfg=json.loads(old);cfg['http_direct']=True;cfg['deployment']='system_receiver';atomic_config(cfg)
    try:result=authorize('install')
    except BaseException:
        atomic_config(json.loads(old));raise
    AGENT.parent.mkdir(exist_ok=True,parents=True)
    AGENT.write_bytes((ROOT/'build'/(IMESSAGE+'.plist')).read_bytes());AGENT.chmod(0o600)
    OLD_AGENT.unlink(missing_ok=True)
    agent_start()
    return result


def stop():
    authorize('stop');agent_stop()


def start():
    if job('system/'+RECEIVER).returncode!=0:authorize('start')
    agent_start()


def restart():
    # Both jobs run as this user; terminate only their verified PIDs, then KeepAlive reloads them.
    old_pids={}
    for target,role in (('system/'+RECEIVER,'receiver'),(DOMAIN+'/'+IMESSAGE,'imessage')):
        state=job(target)
        if state.returncode:
            if role=='receiver':authorize('start')
            else:agent_start()
            continue
        match=re.search(r'^\s*pid = (\d+)',state.stdout,re.M)
        if not match:continue
        pid=int(match[1]);args=subprocess.check_output(['/bin/ps','-p',str(pid),'-o','command=']).decode()
        if str(ROOT/'forwarder.py') not in args or '--role '+role not in args:raise RuntimeError('unexpected_service_pid')
        old_pids[target]=pid;os.kill(pid,signal.SIGTERM)
    for _ in range(90):
        if all((m:=re.search(r'^\s*pid = (\d+)',job(target).stdout,re.M))
               and int(m[1])!=old for target,old in old_pids.items()):return
        time.sleep(.5)
    raise RuntimeError('services_did_not_restart_in_time')


def status():
    result={}
    for name,target in (('receiver','system/'+RECEIVER),('imessage',DOMAIN+'/'+IMESSAGE)):
        state=job(target);pid=re.search(r'^\s*pid = (\d+)',state.stdout,re.M)
        result[name]={'domain':target.split('/')[0],'loaded':state.returncode==0,
                      'pid':int(pid[1]) if pid else None}
    return result


def uninstall():
    authorize('uninstall');agent_stop();AGENT.unlink(missing_ok=True)


def main():
    os.umask(0o077)
    p=argparse.ArgumentParser();p.add_argument('action',choices=['prepare','install','start','stop','restart','status','uninstall','test','test-next-boot'])
    action=p.parse_args().action
    if action in ('test','test-next-boot'):
        from system_probe import request
        result={'requested':True,'next_boot':action=='test-next-boot','nonce':request(action=='test-next-boot')}
    else:
        value={'prepare':prepare,'install':install,'start':start,'stop':stop,'restart':restart,'status':status,'uninstall':uninstall}[action]()
        result=value if value is not None else {'action':action,'success':True}
    print(json.dumps(result,ensure_ascii=False,indent=2))


if __name__=='__main__':main()
