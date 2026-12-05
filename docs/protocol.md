# USB 交付协议 v1

业务口是实际 USB 设备树中 VID:PID `19D1:0001`、数据接口 7 下的 `/dev/cu.*`。序列号和物理 locationID 从本机配置读取。先关联描述符，再打开串口；不按后缀猜口。相同序列号可能是出厂通用值，因此当前还固定了本次实测的物理 USB 位置。换 USB 孔时先运行 `discovery.py` 核对，再更新配置中的 `usb_location`。多个候选或无接口信息时停止探测。设备 ID 另由双向握手核对。

每帧是一行 UTF-8 JSON，LF 结尾，最长 32768 字节；正文换行由 JSON 转义。接收器先按字节缓冲完整帧，再解码 UTF-8，支持半包和粘包。超长帧丢弃到下一换行，再重新同步。串口参数 115200/8N1 用于打开虚拟串口，不代表 USB 物理速率。

1. Mac 发 `{"v":1,"type":"hello","device_id":"配置中的 ID","nonce":"32位随机十六进制"}`。
2. 模块回 `hello_ack`，原样返回 nonce，并带 `device_id`、项目版本、启动计数和运行模式。Mac 校验版本、nonce、设备 ID 后才接收短信。模块只有在收到指向自己的 hello 后才交付队列。Mac 每 20 秒重新握手，65 秒没有有效回复就关闭并重新发现端口。
3. `sms` 帧字段为 `v`、`type`、`device_id`、`device_name`、`message_id`、`sender`、`text`、`received_at`、`time_confidence`。`received_at` 保存短信回调给出的日期和长短信元数据，缺失时为空对象。`sms_metadata_unverified` 表示原始短信元数据尚未验证，`unknown` 表示没有短信日期。1.1.0 另加可选 `module_received_at`，记录模块回调开始时的 `unix_s`、`clock_synced`、`clock_source`、`boot_count`。只有本次开机收到来源为 1 的蜂窝授时通知且 UTC 范围合理才标记可信。Mac 另记 UTC 入库时间。不为补时间启动模块公网对时。
4. Mac 用 `(device_id,message_id)` 建唯一键。在同一事务中写入完整帧和各段待推送任务，SQLite `synchronous=FULL`、`fullfsync=ON`，提交完成后才发送 `durable_ack`，字段为 `v`、`type`、`device_id`、`message_id`。数据库异常或同 ID 不同内容不确认。已保存的完全相同帧可以再次确认，不增加任务。
5. 模块收到匹配确认后先删除 fskv 提交标记，再清理该消息分块。没有确认就保留原 ID，按 5、10、20、40、60 秒上限重发，之后维持 60 秒间隔。队首逐条交付。
6. 模块每 30 秒发 `status`，包含启动次数、运行秒数、队列深度、容量告警次数、网络注册状态和 SIM 事件状态。网络注册状态不能代替真实短信就绪证明。

稳定消息 ID 来自先持久化保留的递增序列。消息拆成不超过 3000 字节的 fskv 分块，最后写入独立提交标记；重启只恢复有完整标记的消息。每条记录最大 24000 字节，最多 8 条，总正文帧预算 36000 字节，给 64 KiB fskv 区留出开销。容量或写入失败会报警，最多暂存 2 条 RAM 消息，每 60 秒尝试持久化；这些 RAM 消息断电会丢失，继续溢出也可能无法保存新短信。不会覆盖已有未确认消息。容量有限，不能承诺无限期离线不丢短信。fskv API 的掉电语义还须在实物上断电验证，软件故障注入测试不能替代它。

清空 fskv、换板或恢复会重置序列的固件前，必须先排空并备份，再生成新的设备 ID，同步模块 `device.lua` 与 Mac 配置；否则存在 ID 碰撞风险。普通更新不要清空 fskv/NV。

`durable_ack` 只表示 Mac 接管。接收平台各段分别保存 `pending`、`retry`、`sent`、`needs_attention`。暂时错误按指数退避，单次间隔上限 3600 秒，最多自动尝试 20 次；配置、签名等永久错误或耗尽次数后保留任务供人工处理。运行 `service.py retry` 可重新安排所有未成功段。HTTP 成功和平台业务码 0 同时成立才记成功。当前企业微信检查 `errcode=0`，完整通知内容按 UTF-8 2048 字节上限分段；按用户本次反馈，正文直接放在最前面，末尾加发件人、简短稳定编号和接收时间，分段时另加序号。设备和时间元数据完整保留在 SQLite，不放在正文前。每次请求后至少等待 3.2 秒，避免超过每分钟 20 条。可选飞书适配按请求体 20 KB 上限留出空间，检查 `code=0`。正文不静默截断，各段状态分别入库；同一消息依次发送，已成功段不重发。响应丢失仍可能造成重复通知，因此每段保留稳定消息编号。

`ping` / `pong` 只回显最长 4096 字节文本，用于本地 USB UTF-8 验收，不调用短信发送、拨号、接听、挂断或模块网络接口。

## 并行 iMessage 通道

在本机启用 `imessage.enabled` 后，`messages`、原 `deliveries`（企业微信）和新的 `imessage_deliveries` 在同一事务中写入；任何写入失败均不向模块回 durable_ack。旧消息重复交付只重新确认，不补建新的通道任务，因此启用前的短信不会被批量回放。

iMessage 有独立线程和队列，不与 HTTP 任务互相阻塞。每段保存目标接收地址、发送账户 ID、完整正文和状态；目标地址在入库时固定。状态是 pending、retry、sending、submitted、delivered、needs_attention。调用 AppleScript 前先持久化 sending，命令明确返回后进入 submitted；submitted 仅代表命令已接受。启动时遗留的 sending 转为待核验，不直接再发。实际投递核验另见下节。普通离线采用有上限的退避和 20 次自动尝试；权限/账户配置错误进入 needs_attention。发送超时可能已经提交，为避免自动重复，要求先检查“信息”App，再决定 retry-imessage。

应用层按 4096 UTF-8 字节分段，这是本项目选择的保守上限，不是对 Apple 服务限制的声明。显示仍为正文加简短尾注。运行时明确选择指定的已连接 iMessage 账户，不调用 SMS/RCS 回退。该更改不涉及模块 Lua、无线网络设置或短信接收逻辑。

## 无人登录时的接收与补发

系统 LaunchDaemon 以普通用户身份执行 receiver 角色，只启动 USB 接收和企业微信线程；登录 Agent 执行 imessage 角色，只处理 iMessage。receiver 在无人登录时仍在同一事务里建立两边任务。注销时仅 iMessage Agent 退出，系统接收不因用户会话结束而退出。登录后 Agent 处理保留的 iMessage 队列，成功的企业微信任务不会重发。

receiver.lock 与 imessage.lock 分别保证每个角色只有一个进程；保留的 combined 模式同时取得两个锁，防止手动启动旧入口造成重复消费。两个角色使用不同日志，避免轮转时互相影响。系统 daemon 仍是 caffeinate utility 模式，防睡眠声明随接收进程恢复。

## 接收时间显示（2026-11-26）

模块脚本 1.1.0 在短信回调的首行捕获 receipt_clock.capture()，先于序号保留和 fskv 写入；完整长短信的时间指完整拼接后触发回调的时刻。module_received_at 与原帧一起持久化，跨模块重启、USB 重连和重试不重算。若接收时尚未校时，后续校时也不追溯修改已保存记录。

receipt_clock 只接收 NTP_UPDATE 来源参数 1，已对照固定官方源码中的蜂窝 TIME_SYNC 事件。没有使用 SNTP 或公网数据请求。当前开机收到该通知、os.time() 在合理范围内时才设置 clock_synced；重启后须重新确认。时间为 UTC Unix 整秒，输出统一为 Asia/Shanghai。网络授时本身不等于独立计量校准。

企业微信与 iMessage 共用 receipt_time.py。可信模块时间显示为“接收：YYYY-MM-DD HH:MM:SS（北京时间）”。旧帧显示“模块接收时间未记录”；未校时帧显示“模块接收时间未校准”。后两者可另列“Mac入库：…”作为明确区分的参考，不能冒充模块接收时刻。各段尾注计入 UTF-8 长度预算，两边保存同一时间，不使用发送时钟，不修改旧的已生成任务。

短信元数据原样保存在 received_at 中，其 year=26、tz=0 的时区语义未核准，不将其用于实际接收时间显示。新增只读 clock_probe / clock_info 用于检查模块版本、当前校时状态和队列深度；不确认、删除或发送短信。module_time_probe.py 只保存时间和 ID 等验收元数据，不保存短信正文。

## 2026-12-02 iMessage 发送保护与实际投递核验

发送前先提交 sending 意图，进程中断后不会因任务还在 pending 而再次提交。同一角色仍由独占锁限制为一个进程。明确发生在发送前的账号断连等错误保留有限重试；原生“信息”失败、提交超时或结果不明的任务进入 needs_attention，通用 retry / retry-imessage 不会批量回放这些任务，也不会重发 delivered。

登录 Agent 每 15 秒尝试只读核对本机 ~/Library/Messages/chat.db。查询仅匹配已保存任务的目标地址和完整正文，限定 outgoing iMessage；收到的回声、SMS/RCS 和其它会话不作发送凭据。attributedBody 经本机 Foundation 解码后须完整相等，不因出现相同编号或正文子串就判为同一消息。原生 error 非零判为失败；原生 is_delivered / date_delivered / date_read 的正值判为本机记录已送达。该记录仍不能证明某一台指定 iPhone 已显示消息。

缺少权限、数据库模式不支持或正文解码失败时明确报告核验不可用，不伪造 delivered。新发送意图超过 10 分钟仍未得到确认时进入待处理；没有新发送时间记录的历史消息，不因原生历史已被删除而批量报警。核验可能需要在 macOS“完全磁盘访问权限”中授权本项目 Python；这项系统权限范围较广，必须由用户单独确认，程序不修改系统隐私数据库。

检测到原生失败、长期未确认或核验不可用，会在既有 HTTP 通道排入一条单独状态提醒；提醒只包含编号及状态，不重复短信正文。相同故障键只建立一个提醒，保留发送结果。真实短信优先于提醒，提醒沿用平台节流和有限重试。新表 imessage_tracking、channel_alerts、runtime_health 是增量迁移，不重建已有短信任务。
