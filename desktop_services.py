"""Private per-user launch agents for the packaged app; no administrator needed."""
import os
import plistlib
import subprocess
import sys
import time
from pathlib import Path
from app_paths import DATA_ROOT

PREFIX = 'io.github.haialng.air8780.'
DOMAIN = 'gui/' + str(os.getuid())
AGENTS = Path.home() / 'Library/LaunchAgents'


def run(*args):
    return subprocess.run(['/bin/launchctl', *args], capture_output=True, text=True, timeout=15)


def loaded(role):
    return run('print', DOMAIN + '/' + PREFIX + role).returncode == 0


def engine_command(role):
    if getattr(sys, 'frozen', False):return [sys.executable, '--service', role]
    return [sys.executable, str(Path(__file__).with_name('desktop_backend.py')), '--service', role]


def definition(role):
    assert role in ('receiver', 'imessage')
    command = engine_command(role)
    if role == 'receiver':command = ['/usr/bin/caffeinate', '-i'] + command
    return {'Label': PREFIX + role, 'ProgramArguments': command,
            'WorkingDirectory': str(DATA_ROOT), 'RunAtLoad': True, 'KeepAlive': True,
            'LimitLoadToSessionType': 'Aqua', 'ThrottleInterval': 10, 'Umask': 0o077,
            'EnvironmentVariables': {'AIR8780_DESKTOP': '1', 'AIR8780_DATA_DIR': str(DATA_ROOT)},
            'StandardOutPath': str(DATA_ROOT/'logs'/f'{role}.out.log'),
            'StandardErrorPath': str(DATA_ROOT/'logs'/f'{role}.err.log')}


def stop():
    for role in ('receiver', 'imessage'):
        if loaded(role):
            result = run('bootout', DOMAIN + '/' + PREFIX + role)
            if result.returncode:raise RuntimeError('stop_failed')
    for _ in range(40):
        if not any(loaded(r) for r in ('receiver', 'imessage')):return
        time.sleep(.25)
    raise RuntimeError('stop_timeout')


def start(imessage_enabled=False):
    # DMG/translocated executables cannot back durable services.
    if getattr(sys, 'frozen', False):
        executable = Path(sys.executable).resolve()
        permitted = [Path('/Applications'), Path.home()/'Applications']
        if not any(executable.is_relative_to(p) for p in permitted):
            raise RuntimeError('install_app_first')
    AGENTS.mkdir(parents=True, exist_ok=True)
    (DATA_ROOT/'logs').mkdir(parents=True, exist_ok=True, mode=0o700)
    roles = ['receiver'] + (['imessage'] if imessage_enabled else [])
    started=[]
    try:
        for role in roles:
            path = AGENTS/(PREFIX+role+'.plist')
            path.write_bytes(plistlib.dumps(definition(role)));path.chmod(0o600)
            if not loaded(role):
                result = run('bootstrap', DOMAIN, str(path))
                if result.returncode:raise RuntimeError('launch_failed')
                started.append(role)
        time.sleep(.7)
        if not all(loaded(r) for r in roles):raise RuntimeError('launch_failed')
    except Exception:
        for role in started:run('bootout', DOMAIN+'/'+PREFIX+role)
        raise


def probe_definition(token):
    import re
    if not re.fullmatch('[a-f0-9]{32}',token):raise ValueError('invalid_probe')
    command=engine_command('imessage')
    command=command[:-2]+['--probe',token]
    return {'Label':PREFIX+'probe.'+token,'ProgramArguments':command,
            'WorkingDirectory':str(DATA_ROOT),'RunAtLoad':True,'KeepAlive':False,
            'Umask':0o077,'EnvironmentVariables':{'AIR8780_DESKTOP':'1','AIR8780_DATA_DIR':str(DATA_ROOT)},
            'StandardOutPath':'/dev/null','StandardErrorPath':'/dev/null'}


def uninstall():
    stop()
    for role in ('receiver','imessage'):(AGENTS/(PREFIX+role+'.plist')).unlink(missing_ok=True)
    # Intentionally retain settings and queued SMS; removing the app is separate.
