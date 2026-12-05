#!/usr/bin/env python3
"""Foreground receiver; HTTPS worker cannot stall durable serial acknowledgements."""
import fcntl
import argparse
import json
import logging
import logging.handlers
import os
from pathlib import Path
import signal
import sqlite3
import subprocess
import threading
import time
import uuid

import serial

from discovery import business_port
from notify import PushError, send
from protocol import Decoder, encode, validate_sms
from store import Store
import imessage
import imessage_delivery
import system_probe

from app_paths import DATA_ROOT as ROOT, RESOURCE_ROOT
CONFIG = ROOT / 'config.local.json'
STOP = threading.Event()
LOG = logging.getLogger('sms')


def load_config():
    if CONFIG.stat().st_mode & 0o077:
        raise RuntimeError('config_permissions_must_be_600')
    return json.loads(CONFIG.read_text())


def accept_sms(frame, config, store, write):
    validate_sms(frame, config['device_id'])
    new = store.ingest(frame)  # COMMIT completes before write; exceptions mean no ACK.
    write(encode({'v': 1, 'type': 'durable_ack', 'device_id': frame['device_id'],
                  'message_id': frame['message_id']}))
    LOG.info('durable_ack message_id=%s new=%s', frame['message_id'], new)


def push_worker(config):
    store = Store(ROOT / 'state/messages.sqlite3',config.get('provider','feishu'))
    try:
        if not config.get('push_enabled'):
            LOG.info('push_disabled receiver_not_configured')
            return
        while not STOP.is_set():
            try:
                row = store.next_delivery()
                if system_probe.process_request(config):
                    STOP.wait(3.2)
                    continue
                alert=store.next_alert() if not row else None
                if alert:
                    try:send(config,alert[1])
                    except PushError as exc:store.finish_alert(alert,exc)
                    else:store.finish_alert(alert);LOG.info('channel_status_alert_sent')
                    STOP.wait(3.2);continue
                if row:
                    try:
                        send(config, row[3])
                    except PushError as exc:
                        store.finish(row, exc)
                        LOG.warning('push_failure message_id=%s part=%s reason=%s', row[1], row[2], exc)
                    else:
                        store.finish(row)
                        LOG.info('push_sent message_id=%s part=%s console_logged_in=%s',
                                 row[1], row[2],system_probe.console_logged_in())
                STOP.wait(3.2 if config.get('provider')=='wecom' else 1)
            except sqlite3.Error:
                LOG.error('push_database_failure')
                STOP.wait(15)
    finally:
        store.db.close()


def imessage_worker(config):
    store=Store(ROOT/'state/messages.sqlite3')
    store.recover_imessage_submissions()
    monitor=imessage_delivery.Monitor(store)
    check_receipts=config.get('imessage',{}).get('verify_receipts',True)
    next_audit=0
    try:
        while not STOP.is_set():
            try:
                if time.monotonic()>=next_audit:
                    (monitor.audit() if check_receipts else None);next_audit=time.monotonic()+15
                row=store.next_imessage_delivery()
                if row:
                    if check_receipts and monitor.preflight(row):continue
                    if not store.claim_imessage(row):continue
                    try:imessage.send(row[5],row[6],row[3])
                    except PushError as exc:
                        store.finish_imessage(row,exc)
                        LOG.warning('imessage_failure message_id=%s part=%s reason=%s',row[1],row[2],exc)
                    else:
                        store.finish_imessage(row)
                        LOG.info('imessage_submitted message_id=%s part=%s',row[1],row[2])
                STOP.wait(1)
            except sqlite3.Error:
                LOG.error('imessage_database_failure');STOP.wait(15)
    finally:store.db.close()


def main(role='combined'):
    if role not in ('combined','receiver','imessage'):raise ValueError('invalid_role')
    os.umask(0o077)
    (ROOT / 'state').mkdir(mode=0o700, exist_ok=True)
    (ROOT / 'logs').mkdir(mode=0o700, exist_ok=True)
    locks=[]
    try:
        names=['receiver.lock','imessage.lock'] if role=='combined' else [role+'.lock']
        for name in names:
            lock=(ROOT/'state'/name).open('a');locks.append(lock)
            fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
    except BlockingIOError:
        raise SystemExit('role_already_running')
    logfile='imessage-agent.log' if role=='imessage' else 'service.log'
    handler = logging.handlers.RotatingFileHandler(ROOT / 'logs'/logfile,
                                                  maxBytes=1024*1024, backupCount=3)
    logging.basicConfig(level=logging.INFO, handlers=[handler],
                        format='%(asctime)s %(levelname)s %(message)s')
    config = load_config()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: STOP.set())
    if role=='imessage':
        LOG.info('imessage_agent_start pid=%s',os.getpid())
        if config.get('imessage',{}).get('enabled'):
            imessage_worker(config)
        else:STOP.wait()
        LOG.info('imessage_agent_stop')
        return
    store = Store(ROOT / 'state/messages.sqlite3',config.get('provider','feishu'),config.get('imessage'))
    worker = threading.Thread(target=push_worker, args=(config,), daemon=True)
    worker.start()
    imessage_thread=None
    if role=='combined' and config.get('imessage',{}).get('enabled'):
        imessage_thread=threading.Thread(target=imessage_worker,args=(config,),daemon=True)
        imessage_thread.start()
    LOG.info('receiver_start pid=%s role=%s uid=%s push_enabled=%s console_logged_in=%s',
             os.getpid(),role,os.getuid(),config['push_enabled'],system_probe.console_logged_in())
    last_reason = None
    while not STOP.is_set():
        try:
            port = business_port(config)
            with serial.Serial(port, 115200, timeout=1, write_timeout=3, exclusive=True) as link:
                decoder = Decoder()
                nonce = uuid.uuid4().hex
                ready = False
                next_hello = 0
                last_rx = time.monotonic()
                LOG.info('business_port_open interface=7')
                while not STOP.is_set():
                    now = time.monotonic()
                    if now >= next_hello:
                        link.write(encode({'v': 1, 'type': 'hello', 'device_id': config['device_id'],
                                           'nonce': nonce}))
                        next_hello = now + 20
                    for frame in decoder.feed(link.read(4096)):
                        if frame.get('device_id') != config['device_id']:
                            raise ValueError('unexpected_device_identity')
                        if frame.get('type') == 'hello_ack':
                            if frame.get('nonce') != nonce:
                                continue
                            if not ready:
                                LOG.info('handshake_ok boot_count=%s mode=%s',
                                         frame.get('boot_count'), frame.get('mode'))
                            ready = True
                            last_rx = time.monotonic()
                        elif ready:
                            last_rx = time.monotonic()
                            if frame.get('type') == 'sms':
                                try:
                                    accept_sms(frame, config, store, link.write)
                                except (sqlite3.Error, ValueError, OSError) as exc:
                                    LOG.error('no_ack reason=%s', type(exc).__name__)
                            elif frame.get('type') in ('status', 'alert'):
                                # Never interpolate an arbitrary device frame into a log.
                                if frame.get('type') == 'status':
                                    system_probe.atomic_json(ROOT/'state/module-status.json', {k:frame.get(k) for k in ('queue_depth','boot_count','uptime_s','network_status','sim_state','alert_count','clock_synced')} | {'seen_at':time.time()})
                                LOG.info('module_status queue=%s boot=%s uptime_s=%s network=%s sim=%s alerts=%s',
                                         frame.get('queue_depth'), frame.get('boot_count'),
                                         frame.get('uptime_s'), frame.get('network_status'),
                                         frame.get('sim_state'), frame.get('alert_count'))
                    if decoder.errors:
                        LOG.warning('protocol_frame_rejected count=%s', decoder.errors)
                        decoder.errors = 0
                    if time.monotonic() - last_rx > 65:
                        raise RuntimeError('handshake_or_heartbeat_timeout')
            last_reason = None
        except (serial.SerialException, OSError, ValueError, RuntimeError,
                subprocess.TimeoutExpired) as exc:
            reason = type(exc).__name__
            if reason != last_reason:
                LOG.warning('serial_wait reason=%s', reason)
                last_reason = reason
            STOP.wait(5)
    worker.join(timeout=20)
    if imessage_thread:imessage_thread.join(timeout=30)
    store.db.close()
    LOG.info('receiver_stop')


if __name__ == '__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--role',choices=['combined','receiver','imessage'],default='combined')
    main(parser.parse_args().role)
