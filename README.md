# Air8780 短信转发器

把 Air8780H1 / Air780EHM 收到的短信通过 USB 交给 Mac，再转发到飞书或企业微信群。iPhone 用户还可选用原生 iMessage，由独立 Apple 账号发送给自己的日常账号。

**当前状态：提供 macOS Apple Silicon 图形测试版安装包（未公证 prerelease）。** 普通用户从 [Releases](https://github.com/haialng/air8780-sms-forwarder/releases) 下载 DMG，按 [图形安装说明](docs/install-macos.md) 操作，无需安装 Python 或敲命令。核心转发流程已在原有开发部署中运行验证；新安装包仍需全新硬件与实际收信验收，不代表所有 Mac、SIM、板卡版本都已兼容。

## 当前能力

- 模块先持久保存短信，Mac 数据库提交成功后才确认接管。
- 飞书或企业微信二选一，iMessage 可并行启用，各通道独立排队。
- 正文优先展示，保留发件人、消息编号和模块接收时间；长短信分段。
- iMessage 区分“已提交”和原生投递状态，结果不明时暂停处理，避免盲目重复发送。
- macOS 系统接收服务与登录后的 iMessage 发送服务分开运行。

## 使用条件与边界

图形测试版面向 macOS 13+ 的 Apple Silicon Mac；以下开发者章节用于源码运行。已验证的硬件为 Air8780H1、板载 Air780EHM；其它型号、Intel Mac 和其它运营商需要另行测试。

模块需预先写入匹配的 LuatOS 固件和本项目 Lua 程序，普通 AT 固件不能直接使用。仓库不包含官方固件二进制，来源及校验值见 [sources.json](docs/sources.json)。刷写前核对具体板卡与官方步骤；首次进入下载模式可能需要手动按 USB-BOOT。不要把整个项目根目录作为模块脚本目录。

iMessage 仅适用于 Mac。为获得正常的新来信、未读与提醒，应使用独立发送 Apple 账号，手机保留日常账号；同一账号下另加邮箱不等于独立账号。是否出现通知需在真实 iPhone 上验收，API 接受或 Mac 显示已投递不等于手机已经提醒。

当前 iMessage 依赖已登录的 macOS 图形会话；登录后锁屏可继续工作，重启后停在登录界面会等待登录。HTTP 系统服务可配置为开机启动，但网络、FileVault 和数据目录在登录前的可用性需要逐机检查。程序不会为了无人值守自动关闭磁盘加密或启用自动登录。

## 开发环境

Python 3.13；在 macOS 上安装 Xcode Command Line Tools，以构建原生消息正文解码工具。

```sh
python3.13 -m venv .venv
.venv/bin/python -m pip install -r requirements-dev.txt
xcrun swiftc tools/decode-message-body.swift -o tools/decode-message-body
.venv/bin/python -m unittest discover -s tests -v
```

上面的命令只准备开发依赖并运行测试，不会烧写硬件或安装常驻服务。

## 开发者手动配置

1. 将 `config.example.json` 复制为 `config.local.json`，并设置为 `chmod 600 config.local.json`。
2. 用 `discovery.py` 查看 USB 业务接口，填写所选设备的 `usb_serial` 和可选 `usb_location`；不能用示例位置冒充本机设备。
3. 为设备生成独立 ID，同时填写本机配置和 `module/device.lua` 的 `id`。首次接入前完成；已有持久短信队列时不要随意换 ID。
4. 根据官方资料准备固件，只将 `module/` 中的 Lua 文件和 `vendor/exair153x_wdt.lua` 放入独立刷写目录。实际烧录及恢复流程仍需人工核对。
5. 执行 `.venv/bin/python configure_gui.py`，在本机隐藏窗口填入自己的飞书/企业微信地址；飞书签名密钥按需填写。它会发送一条配置测试，群里确认后再启用转发。
6. 在专用终端运行 `.venv/bin/python forwarder.py --role receiver` 进行前台验证。前台运行只在进程存活时接收；正式后台安装仍需管理员授权和逐机验收。
7. 若启用 iMessage，先在 Mac“信息”登录独立发送账号，执行 `.venv/bin/python service.py configure-imessage`，根据提示填写手机的接收地址并确认配置测试。重新启动运行中的程序以加载配置。再用另一部手机发送真实短信，核对各通道。

`service.py`、`unattended.py`、`system_install.py` 是已有服务工具，不是成品安装向导。当前开发版在停止系统服务、切换配置、首次建立数据库等环节仍需人工处理；不要在未读源码和备份数据前执行系统安装。缺少原生投递核验权限时应显示核验不可用，不能把提交状态显示为送达。

## 数据与权限

Webhook、签名密钥、账号配置、短信数据库和日志只保存在本机，不上传到本仓库。消息会发往用户自己配置的平台；飞书/企业微信不是端到端加密短信存储。分享问题报告时只提供脱敏的状态信息。

调用“信息”发送需要 macOS 自动化授权；读取原生投递状态可能需要完全磁盘访问权限。后者授权范围较广，须由用户自行决定。程序不直接修改系统隐私权限数据库，不自动删除原生信息历史。

## 发布与许可

本项目自有代码采用 [MIT](LICENSE)。第三方来源与许可见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。GitHub 源码 ZIP 不等于可直接安装的应用。Releases 中的 DMG/应用 ZIP 才是内置运行时的图形测试版；它没有 Developer ID 发行签名或 Apple 公证，正式签名版仍需另行完成签名、公证及全新硬件验收。


## 从源码构建安装包

构建需要 Apple Silicon Mac 和 Xcode Command Line Tools；仅构建者需要这些依赖，应用使用者不需要。

```sh
.venv/bin/python -m pip install -r requirements-build.txt
.venv/bin/python packaging/build_macos.py
.venv/bin/python packaging/smoke_bundle.py dist/Air8780短信转发器.app
```

构建脚本从固定官方来源获取 luatos-cli 并校验，生成 ad-hoc 签名的 `.app`、DMG、ZIP 和 SHA256SUMS。不会复制开发机配置、短信或固件，不执行设备烧录或安装后台服务。桌面版本使用独立数据目录和用户登录启动任务；源代码中保留的旧系统服务工具不是图形测试版的安装路径。
