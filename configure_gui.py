#!/usr/bin/env python3
"""Local hidden dialogs; values go directly to a 600 config, never tool output."""
import json
import os
import subprocess
from forwarder import CONFIG, load_config
from notify import webhook_provider, send, PushError
from store import Store


def prompt(script):
    result=subprocess.run(['/usr/bin/osascript','-e',script],capture_output=True,text=True)
    if result.returncode:raise SystemExit('本机配置窗口已取消；未发送通知。')
    return result.stdout.strip()


def main():
    os.umask(0o077)
    webhook=prompt('text returned of (display dialog "请输入你自己的企业微信或飞书 Webhook。内容只保存到本机，不进入聊天。完成后会发一条配置测试通知。" default answer "" with hidden answer buttons {"取消", "下一步"} default button "下一步" cancel button "取消" with title "电信短信转发：接收地址")')
    provider=webhook_provider(webhook)
    if not provider:raise SystemExit('地址格式不匹配；未保存或发送。')
    secret=prompt('text returned of (display dialog "请输入飞书签名密钥；未开启签名时可留空。" default answer "" with hidden answer buttons {"取消", "保存并测试"} default button "保存并测试" cancel button "取消" with title "电信短信转发：签名密钥")') if provider=='feishu' else ''
    from service import loaded,stop
    if loaded():stop()
    config=load_config()
    if config.get('provider','feishu')!=provider:
        store=Store(CONFIG.parent/'state/messages.sqlite3');store.resegment_unsent(provider);store.db.close()
    config.update(webhook=webhook,provider=provider,signing_secret=secret,push_enabled=True)
    temporary=CONFIG.with_suffix('.tmp')
    fd=os.open(temporary,os.O_WRONLY|os.O_CREAT|os.O_TRUNC,0o600)
    with os.fdopen(fd,'w') as out:
        json.dump(config,out,ensure_ascii=False,indent=2);out.flush();os.fsync(out.fileno())
    os.replace(temporary,CONFIG)
    try:send(config,'【电信短信 · 配置测试】这是 Mac 发出的测试通知，不是真实短信。')
    except PushError as exc:raise SystemExit('配置已保存，测试未成功：'+str(exc)) from None
    print('配置已保存到本机；接收平台 API 已接受测试通知。请在你指定的群里确认，然后启动服务。')


if __name__=='__main__':main()
