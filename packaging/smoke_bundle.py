"""Exercise the frozen engine without installed Python or device/service mutations."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import sys

app=Path(sys.argv[1]).resolve()
engine=app/'Contents/Resources/engine/sms-engine'
with tempfile.TemporaryDirectory() as temp:
    env=dict(os.environ,PATH='/usr/bin:/bin',AIR8780_DATA_DIR=temp,PYTHONPATH='',PYTHONHOME='')
    for request in ({'action':'status'},{'action':'devices'},{'action':'test_http','webhook':''},{'action':'unknown'}):
        result=subprocess.run([str(engine)],input=json.dumps(request),text=True,capture_output=True,env=env,timeout=30)
        assert result.returncode==0,(request['action'],result.stderr)
        reply=json.loads(result.stdout)
        if request['action'] in ('status','devices'):assert reply['ok'] is True,reply
        else:assert reply['ok'] is False,reply
        if request['action']=='status':assert reply['result']['data_path']==temp
    assert not (Path(temp)/'config.local.json').exists()
    # Resource collection must contain all required offline runtime files, not development data.
    resources=app/'Contents/Resources/engine/_internal'
    for name in ('send_imessage.applescript','module/main.lua','tools/luatos-cli','tools/decode-message-body','docs/sources.json'):
        assert (resources/name).is_file(),name
    forbidden={'config.local.json','messages.sqlite3','.venv','records','logs','state'}
    assert not [p for p in app.rglob('*') if p.name in forbidden]
print(json.dumps({'frozen_rpc_cases':4,'external_python_required':False,'data_root_isolated':True,'resource_allowlist_ok':True}))
