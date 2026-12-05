"""Native Messages iMessage-only adapter. Never select an SMS/RCS account."""
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile

from feishu import PushError
from notify import body_first_segments

from app_paths import DATA_ROOT as ROOT, RESOURCE_ROOT


def valid_recipient(value):
    if not isinstance(value,str) or len(value)>254:return False
    return bool(re.fullmatch(r'\+[1-9][0-9]{6,14}',value)
                or re.fullmatch(r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}",value))


def parts(frame,mac_received=None):
    # This is our conservative application frame size, not an Apple service limit.
    return body_first_segments(frame,4096,mac_received)


def connected_account_id():
    script='''tell application "Messages"
set candidates to {}
repeat with a in (accounts whose service type is iMessage)
if enabled of a and connection status of a is connected then set end of candidates to id of a
end repeat
if (count of candidates) is not 1 then error "one_connected_iMessage_account_required" number -90001
return item 1 of candidates
end tell'''
    try:
        p=subprocess.run(['/usr/bin/osascript','-e',script],capture_output=True,text=True,timeout=25)
    except subprocess.TimeoutExpired:
        raise PushError('imessage_account_probe_timeout') from None
    if p.returncode:
        raise PushError('imessage_automation_permission_required' if '-1743' in p.stderr
                        else 'imessage_account_not_connected_or_ambiguous',permanent=True)
    value=p.stdout.strip()
    if not value or len(value)>256:raise PushError('invalid_imessage_account',permanent=True)
    return value


def send(recipient,account_id,text):
    if not valid_recipient(recipient) or not isinstance(account_id,str) or not account_id:
        raise PushError('imessage_recipient_or_account_invalid',permanent=True)
    if not isinstance(text,str) or len(text.encode())>4096:
        raise PushError('imessage_payload_too_large',permanent=True)
    private=ROOT/'state'
    private.mkdir(mode=0o700,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='imessage-',dir=private) as folder:
        for name,value in (('recipient.txt',recipient),('account.txt',account_id),('body.txt',text)):
            path=Path(folder)/name
            fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
            with os.fdopen(fd,'w',encoding='utf-8') as out:out.write(value)
        try:
            result=subprocess.run(['/usr/bin/osascript',str(RESOURCE_ROOT/'send_imessage.applescript'),folder],
                                  capture_output=True,text=True,timeout=18)
        except subprocess.TimeoutExpired:
            # Apple may already have accepted the event. Avoid an automatic duplicate.
            raise PushError('imessage_submission_timeout_check_messages',permanent=True) from None
    if result.returncode:
        error=result.stderr
        if '-1743' in error:raise PushError('imessage_automation_permission_required',permanent=True)
        if '-90001' in error:raise PushError('imessage_account_missing_or_disabled',permanent=True)
        if '-90002' in error:raise PushError('imessage_account_disconnected')
        if '-1712' in error:raise PushError('imessage_submission_timeout_check_messages',permanent=True)
        if '-1728' in error:raise PushError('imessage_recipient_or_account_not_found',permanent=True)
        raise PushError('imessage_send_failed_check_messages',permanent=True)
    if result.stdout.strip()!='submitted':
        raise PushError('imessage_unexpected_submission_result',permanent=True)
    # This acknowledges the Messages command only, not an iPhone delivery receipt.


def configure(recipient):
    if not valid_recipient(recipient):raise PushError('invalid_imessage_recipient',permanent=True)
    return {'enabled':True,'recipient':recipient,'account_id':connected_account_id()}
