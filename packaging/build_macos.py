#!/usr/bin/env python3
"""Build an arm64 beta bundle. No device I/O, service install, or user config."""
import hashlib
import importlib.metadata
import json
import os
from pathlib import Path
import plistlib
import shutil
import subprocess
import sys
import tarfile
import urllib.request

ROOT=Path(__file__).resolve().parents[1]
VERSION='0.2.0-beta.1'
APP_NAME='Air8780短信转发器.app'
BUILD=ROOT/'build/macos'
DIST=ROOT/'dist'


def run(args):subprocess.run([str(x) for x in args],check=True,cwd=ROOT)


def main():
    if sys.platform!='darwin' or os.uname().machine!='arm64':raise SystemExit('This release target is macOS arm64.')
    BUILD.mkdir(parents=True,exist_ok=True);DIST.mkdir(exist_ok=True)
    source=json.loads((ROOT/'docs/sources.json').read_text())
    archive=BUILD/'luatos-cli.tar.gz'
    item=source['vendor/cli.tar.gz']
    if not archive.exists() or hashlib.sha256(archive.read_bytes()).hexdigest()!=item['sha256']:
        run(['/usr/bin/curl','--fail','--location','--retry','2','--max-time','90','--output',archive,item['url']])
    assert hashlib.sha256(archive.read_bytes()).hexdigest()==item['sha256'],'CLI archive checksum'
    binary=BUILD/'luatos-cli'
    with tarfile.open(archive) as tar:
        matches=[m for m in tar.getmembers() if m.isfile() and Path(m.name).name=='luatos-cli']
        assert len(matches)==1
        binary.write_bytes(tar.extractfile(matches[0]).read())
    assert hashlib.sha256(binary.read_bytes()).hexdigest()==source['tools/luatos-cli']['sha256'],'CLI binary checksum'
    binary.chmod(0o755)
    decoder=BUILD/'decode-message-body'
    run(['xcrun','swiftc','-target','arm64-apple-macosx13.0',ROOT/'tools/decode-message-body.swift','-o',decoder])
    args=[sys.executable,'-m','PyInstaller','--noconfirm','--clean','--onedir','--name','sms-engine',
          '--distpath',BUILD/'engine-dist','--workpath',BUILD/'pyinstaller','--specpath',BUILD,
          '--exclude-module','lupa','--copy-metadata','pyserial','--copy-metadata','certifi',
          '--add-data',str(ROOT/'send_imessage.applescript')+':.',
          '--add-data',str(ROOT/'module')+':module','--add-data',str(ROOT/'vendor/exair153x_wdt.lua')+':vendor',
          '--add-data',str(ROOT/'docs/sources.json')+':docs',
          '--add-binary',str(decoder)+':tools','--add-binary',str(binary)+':tools',ROOT/'desktop_backend.py']
    run(args)
    app=DIST/APP_NAME
    if app.exists():shutil.rmtree(app)
    macos=app/'Contents/MacOS';resources=app/'Contents/Resources'
    macos.mkdir(parents=True);resources.mkdir()
    shutil.copytree(BUILD/'engine-dist/sms-engine',resources/'engine',symlinks=True)
    run(['xcrun','swiftc','-parse-as-library','-O','-target','arm64-apple-macosx13.0',
         ROOT/'desktop/Air8780App.swift','-o',macos/'Air8780App'])
    info={'CFBundleExecutable':'Air8780App','CFBundleIdentifier':'io.github.haialng.air8780-sms-forwarder',
          'CFBundleName':'Air8780 短信转发器','CFBundleDisplayName':'Air8780 短信转发器',
          'CFBundlePackageType':'APPL','CFBundleShortVersionString':'0.2.0','CFBundleVersion':'2',
          'LSMinimumSystemVersion':'13.0','NSHighResolutionCapable':True,
          'NSAppleEventsUsageDescription':'仅在你启用 iMessage 通道时，向你指定的接收地址发送短信与配置测试。'}
    (app/'Contents/Info.plist').write_bytes(plistlib.dumps(info))
    notices=resources/'Licenses';notices.mkdir()
    for src in ['LICENSE','THIRD_PARTY_NOTICES.md','vendor/LuatOS-LICENSE','vendor/cli-LICENSE','vendor/OpenSSL-LICENSE']:
        shutil.copyfile(ROOT/src,notices/Path(src).name)
    for package in ('pyserial','certifi','pyinstaller'):
        distribution=importlib.metadata.distribution(package)
        for f in distribution.files or []:
            if 'license' in str(f).lower() or 'copying' in str(f).lower():
                source_path=Path(distribution.locate_file(f))
                if source_path.is_file():shutil.copyfile(source_path,notices/(package+'-'+source_path.name))
    python_license=Path(sys.base_prefix)/'Resources/Python.app/Contents/Resources/English.lproj/Documentation/License.html'
    candidates=[Path(sys.base_prefix)/'LICENSE.txt',Path(sys.base_prefix)/'lib/python3.13/LICENSE.txt',python_license]
    for path in candidates:
        if path.is_file():shutil.copyfile(path,notices/'Python-LICENSE.txt');break
    else:
        # Frozen stdlib distribution needs Python's bundled license text as well.
        license_obj=__import__('builtins').license
        license_obj._Printer__setup()
        (notices/'Python-LICENSE.txt').write_text('\n'.join(license_obj._Printer__lines)+'\n')
    run(['/usr/bin/codesign','--force','--deep','--sign','-',app])
    run(['/usr/bin/codesign','--verify','--deep','--strict',app])
    # ZIP plus DMG; both contain the same ad-hoc signed (not notarized) app.
    zip_path=DIST/f'Air8780-SMS-Forwarder-{VERSION}-macOS-arm64.zip'
    zip_path.unlink(missing_ok=True)
    run(['/usr/bin/ditto','-c','-k','--sequesterRsrc','--keepParent',app,zip_path])
    image=BUILD/'dmg-content'
    if image.exists():shutil.rmtree(image)
    image.mkdir();shutil.copytree(app,image/APP_NAME,symlinks=True)
    (image/'Applications').symlink_to('/Applications')
    (image/'先读我.txt').write_text('macOS 13+，Apple Silicon 测试版。\n将应用拖到 Applications，或打开后点击“安装到应用程序”。\n未完成 Developer ID 签名与公证。首次打开请按 GitHub 发布说明操作。\n不需要 Python、Homebrew 或终端命令。\nhttps://github.com/haialng/air8780-sms-forwarder/releases\n')
    dmg=DIST/f'Air8780-SMS-Forwarder-{VERSION}-macOS-arm64.dmg';dmg.unlink(missing_ok=True)
    run(['/usr/bin/hdiutil','create','-volname','Air8780 SMS Forwarder','-srcfolder',image,'-format','UDZO','-o',dmg])
    (DIST/'SHA256SUMS.txt').write_text(''.join(hashlib.sha256(p.read_bytes()).hexdigest()+'  '+p.name+'\n' for p in (zip_path,dmg)))
    print(json.dumps({'version':VERSION,'app':str(app),'assets':[str(zip_path),str(dmg)],'notarized':False}))


if __name__=='__main__':main()
