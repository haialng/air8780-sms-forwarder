#!/usr/bin/python3
"""Narrow administrator helper: install/manage this one non-root system job only."""
import grp
import json
import os
from pathlib import Path
import plistlib
import pwd
import shutil
import subprocess
import sys
import tempfile
import time

ROOT=Path(__file__).resolve().parent
LABEL='cn.hailang.telecom-sms-forwarder.receiver'
DEST=Path('/Library/LaunchDaemons')/(LABEL+'.plist')
USER=pwd.getpwuid(ROOT.stat().st_uid)
LEGACY='cn.hailang.telecom-sms-forwarder'


def launch(*args,check=True):
    return subprocess.run(['/bin/launchctl',*args],capture_output=True,text=True,check=check)


def loaded():return launch('print','system/'+LABEL,check=False).returncode==0


def stop():
    if loaded():launch('bootout','system/'+LABEL)
    for _ in range(80):
        if not loaded():return
        time.sleep(.5)
    raise RuntimeError('receiver_job_still_removing')


def start():
    if loaded():return
    for _ in range(20):
        if launch('bootstrap','system',str(DEST),check=False).returncode==0:return
        time.sleep(.5)
    raise RuntimeError('receiver_bootstrap_failed')


def validate(raw):
    data=plistlib.loads(raw)
    expected=['/usr/bin/caffeinate','-i',str(ROOT/'.venv/bin/python'),'-u',str(ROOT/'forwarder.py'),'--role','receiver']
    if not (USER.pw_uid>0 and data.get('Label')==LABEL and data.get('UserName')==USER.pw_name
            and data.get('GroupName')==grp.getgrgid(USER.pw_gid).gr_name
            and data.get('ProgramArguments')==expected and data.get('WorkingDirectory')==str(ROOT)
            and data.get('RunAtLoad') is True and data.get('KeepAlive') is True
            and data.get('AbandonProcessGroup',False) is False):
        raise RuntimeError('unexpected_system_plist')
    return data


def install():
    raw=(ROOT/'build'/(LABEL+'.plist')).read_bytes();validate(raw)
    if 'Off' not in subprocess.check_output(['/usr/bin/fdesetup','status']).decode():
        raise RuntimeError('filevault_requires_separate_prelogin_storage_review')
    old=DEST.read_bytes() if DEST.exists() else None
    # All preflight checks finish before stopping the existing working receiver.
    legacy_target='gui/'+str(USER.pw_uid)+'/'+LEGACY
    if launch('print',legacy_target,check=False).returncode==0:launch('bootout',legacy_target)
    stop()
    fd,temp=tempfile.mkstemp(prefix='.'+LABEL,dir=DEST.parent)
    try:
        os.fchmod(fd,0o644);os.fchown(fd,0,0)
        with os.fdopen(fd,'wb') as out:out.write(raw);out.flush();os.fsync(out.fileno())
        os.replace(temp,DEST)
        start()
    except BaseException:
        if os.path.exists(temp):os.unlink(temp)
        if old is not None:DEST.write_bytes(old);os.chmod(DEST,0o644);os.chown(DEST,0,0)
        elif DEST.exists():DEST.unlink()
        if old is not None:start()
        else:
            legacy=Path(USER.pw_dir)/'Library/LaunchAgents'/(LEGACY+'.plist')
            if legacy.exists():launch('bootstrap','gui/'+str(USER.pw_uid),str(legacy),check=False)
        raise


def main():
    if os.geteuid()!=0:raise SystemExit('administrator_authorization_required')
    if len(sys.argv)!=2 or sys.argv[1] not in ('install','start','stop','restart','uninstall'):
        raise SystemExit('unsupported_action')
    action=sys.argv[1]
    if action=='install':install()
    elif action=='start':start()
    elif action=='stop':stop()
    elif action=='restart':stop();start()
    else:stop();DEST.unlink(missing_ok=True)
    print(json.dumps({'action':action,'label':LABEL,'run_as':USER.pw_name,'root_process':False,'success':True}))


if __name__=='__main__':main()
