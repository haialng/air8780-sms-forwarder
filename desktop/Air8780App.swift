import SwiftUI
import AppKit

@MainActor final class AppModel: ObservableObject {
    @Published var info: [String: Any] = [:]
    @Published var devices: [[String: Any]] = []
    @Published var port = ""
    @Published var busy = false
    @Published var notice = "接入硬件后，从“设备”开始。配置只保存在这台 Mac。"
    @Published var error = false
    @Published var webhook = ""
    @Published var secret = ""
    @Published var groupConfirmed = false
    @Published var receiver = ""
    @Published var independent = false
    @Published var verifyReceipts = false
    @Published var phoneConfirmed = false
    @Published var hardwareConfirmed = false
    @Published var selected = 0
    @Published var confirmFlash = false
    @Published var confirmUninstall = false
    let version = "0.2.0-beta.1"

    var installed: Bool {
        let url = Bundle.main.bundleURL.standardizedFileURL.path
        return url.hasPrefix("/Applications/") || url.hasPrefix(NSHomeDirectory() + "/Applications/")
    }
    func call(_ action: String, _ values: [String: Any] = [:]) {
        guard !busy else { return }
        busy = true; error = false
        notice = action == "flash" ? "正在下载、校验并准备模块，请保持供电。这一步可能需要数分钟。" : "正在处理…"
        let request = values.merging(["action": action]) { _, b in b }
        let engine = Bundle.main.resourceURL!.appendingPathComponent("engine/sms-engine")
        Task {
            let response: [String: Any] = await Task.detached(priority: .userInitiated) {
                do {
                    let process = Process(); process.executableURL = engine
                    let input = Pipe(), output = Pipe(), err = Pipe()
                    process.standardInput = input; process.standardOutput = output; process.standardError = err
                    try process.run()
                    try input.fileHandleForWriting.write(contentsOf: JSONSerialization.data(withJSONObject: request))
                    try input.fileHandleForWriting.close()
                    let data = output.fileHandleForReading.readDataToEndOfFile()
                    process.waitUntilExit()
                    guard let result = try JSONSerialization.jsonObject(with: data) as? [String: Any] else { throw CocoaError(.fileReadCorruptFile) }
                    return result
                } catch { return ["ok": false, "message": "无法连接本机后台组件。请重新下载与芯片匹配的安装包。"] }
            }.value
            busy = false
            if response["ok"] as? Bool != true {
                error = true; notice = response["message"] as? String ?? "操作未完成，请重试。"; return
            }
            let result = response["result"] as? [String: Any] ?? [:]
            switch action {
            case "status":
                info = result
                groupConfirmed = result["http_test_confirmed"] as? Bool ?? false
                notice = "状态已刷新。平台接收、模块收信和 iPhone 提醒需要分别核对。"
            case "devices":
                devices = result["devices"] as? [[String: Any]] ?? []
                if !devices.contains(where: { $0["port"] as? String == port }) { port = devices.first?["port"] as? String ?? "" }
                notice = result["legacy_busy"] as? Bool == true ? "发现旧接收程序正在运行。可查看设备，但请先暂停旧程序再配对或刷写。" : (devices.isEmpty ? "未发现设备。检查 USB 数据线；首次准备时请按页面说明进入下载模式。" : "已发现接口。正常运行的设备可直接配对。")
            case "pair": info["paired"] = true; notice = "配对成功，模块版本：\(result["module_version"] ?? "未知")。接下来填写接收平台。"
            case "test_http":
                groupConfirmed = false; webhook = ""; secret = ""; notice = result["message"] as? String ?? "请检查目标群。"
            case "test_imessage": phoneConfirmed = false; notice = result["message"] as? String ?? "请检查手机。"
            case "confirm_imessage": info["imessage_enabled"] = true; notice = "iMessage 通道已启用。若原生投递核验关闭，提交状态不等于手机已收到。"
            case "disable_imessage": info["imessage_enabled"] = false; notice = "已关闭 iMessage，群转发保留。"
            case "stop": info["receiver"] = false; notice = "本应用后台转发已暂停，待发队列保留。"
            case "uninstall": info["receiver"] = false; notice = "本应用后台服务已移除。配置和短信仍留在本机；退出后可把应用移到废纸篓。"
            case "start": info["receiver"] = true; notice = result["message"] as? String ?? "已启动。"
            default: notice = result["message"] as? String ?? "操作完成。"
            }
        }
    }
    func installApp() {
        let manager = FileManager.default
        let folder = URL(fileURLWithPath: NSHomeDirectory()).appendingPathComponent("Applications")
        let destination = folder.appendingPathComponent("Air8780短信转发器.app")
        do {
            try manager.createDirectory(at: folder, withIntermediateDirectories: true)
            // Upgrades never overwrite a running bundle or delete existing data silently.
            if manager.fileExists(atPath: destination.path) {
                error = true; notice = "应用程序目录已有同名版本。请先在旧应用暂停后台并退出，将旧应用移至废纸篓后重新安装；本机数据会保留。"; return
            }
            try manager.copyItem(at: Bundle.main.bundleURL, to: destination)
            NSWorkspace.shared.openApplication(at: destination, configuration: NSWorkspace.OpenConfiguration()) { _, err in
                DispatchQueue.main.async {
                    if err == nil { NSApplication.shared.terminate(nil) }
                    else { self.error = true; self.notice = "已复制到用户应用程序目录，请从那里打开。" }
                }
            }
        } catch { self.error = true; self.notice = "复制未完成。请将应用拖到应用程序目录后打开。" }
    }
}

@main struct Air8780App: App {
    @StateObject private var model = AppModel()
    var body: some Scene {
        WindowGroup("Air8780 短信转发器") { MainView().environmentObject(model) }
            .defaultSize(width: 850, height: 760)
            .commands { CommandGroup(replacing: .newItem) {} }
    }
}

struct MainView: View {
    @EnvironmentObject var m: AppModel
    var body: some View {
        VStack(alignment: .leading, spacing: 15) {
            HStack {
                VStack(alignment: .leading) {
                    Text("Air8780 短信转发器").font(.title2.bold())
                    Text("接入硬件 · 配置接收端 · 后台转发").foregroundStyle(.secondary)
                }
                Spacer()
                Text(m.version).font(.caption).foregroundStyle(.secondary)
            }
            if !m.installed {
                HStack {
                    Text("先安装到本机应用程序目录，再启用后台转发。")
                    Spacer()
                    Button("安装到应用程序") { m.installApp() }.buttonStyle(.borderedProminent)
                }.padding().background(.blue.opacity(0.08)).cornerRadius(8)
            }
            TabView(selection: $m.selected) {
                welcome.tag(0).tabItem { Label("开始", systemImage: "sparkles") }
                hardware.tag(1).tabItem { Label("设备", systemImage: "cable.connector") }
                destination.tag(2).tabItem { Label("接收平台", systemImage: "paperplane") }
                messages.tag(3).tabItem { Label("iMessage（可选）", systemImage: "message") }
                monitor.tag(4).tabItem { Label("状态与管理", systemImage: "waveform.path.ecg") }
            }.disabled(m.busy)
            HStack(alignment: .top, spacing: 10) {
                if m.busy { ProgressView().controlSize(.small) }
                else { Image(systemName: m.error ? "exclamationmark.triangle.fill" : "info.circle").foregroundStyle(m.error ? .orange : .blue) }
                Text(m.notice).textSelection(.enabled).font(.callout).frame(maxWidth: .infinity, alignment: .leading)
            }.padding().background(m.error ? Color.orange.opacity(0.08) : Color.gray.opacity(0.07)).cornerRadius(8)
        }.padding(22).frame(minWidth: 790, minHeight: 690)
            .onAppear { m.call("status") }
            .alert("替换模块程序？", isPresented: $m.confirmFlash) {
                Button("取消", role: .cancel) {}
                Button("确认准备模块", role: .destructive) { m.call("flash", ["port": m.port, "confirmed_h1_ehm": m.hardwareConfirmed]) }
            } message: { Text("仅用于实物已确认的 Air8780H1 / Air780EHM。刷写会替换模块程序，原有程序和数据可能受影响。请先备份；过程中不要断电。") }
            .alert("移除后台服务？", isPresented: $m.confirmUninstall) {
                Button("取消", role: .cancel) {}
                Button("移除服务", role: .destructive) { m.call("uninstall") }
            } message: { Text("只移除本应用的后台任务，保留配置与短信数据库。") }
    }
    var welcome: some View {
        VStack(alignment: .leading, spacing: 19) {
            Text("第一次使用，按这三步完成设置").font(.headline)
            Label("接上 Air8780H1 / Air780EHM，装入已开通短信的 SIM。", systemImage: "1.circle")
            Label("在“设备”页识别并配对；未准备的模块先按提示刷写。", systemImage: "2.circle")
            Label("填写机器人地址，确认测试送达，再启动后台转发。", systemImage: "3.circle")
            Divider()
            Text("你不需要安装 Python、Homebrew 或输入命令。首次硬件准备需要网络下载官方固件。")
            Text("运营商：电信卡已实测；模块支持国内移动、联通、电信，其他卡与套餐请用真实短信验证。网络注册成功不等于短信业务可用。")
            Text("当前测试版：登录 Mac 后自动运行。锁屏可继续；重启未登录时不会转发。不会修改 FileVault、自动登录或全局睡眠设置。")
                .foregroundStyle(.secondary)
            Text("本版本未完成 Apple Developer ID 签名与公证。首次打开可能需要按发布页说明在“隐私与安全”中允许打开。")
                .font(.callout).foregroundStyle(.secondary)
            Button("开始设置") { m.selected = 1; m.call("devices") }.buttonStyle(.borderedProminent)
            Spacer()
        }.padding(24)
    }
    var hardware: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 17) {
                HStack { Text("识别并绑定设备").font(.headline); Spacer(); Button("刷新设备") { m.call("devices") } }
                Picker("USB 接口", selection: $m.port) {
                    Text("请选择").tag("")
                    ForEach(m.devices.indices, id: \.self) { index in
                        let d = m.devices[index]
                        Text("\(d["port"] as? String ?? "")\((d["idVendor"] as? Int) == 0x17D1 ? "（下载模式）" : "（运行模式）")")
                            .tag(d["port"] as? String ?? "")
                    }
                }
                Button("识别并配对") { m.call("pair", ["port": m.port]) }.disabled(m.port.isEmpty)
                Text("配对只读取身份，不确认或删除模块中的短信。旧接收程序占用设备时，请先在旧程序中暂停。")
                    .font(.callout).foregroundStyle(.secondary)
                Divider()
                Text("首次准备 / 升级模块").font(.headline)
                Text("已经配对成功的设备可跳过。未写入本项目程序或使用旧版程序的硬件，需要先准备：")
                Text("1. 拔下 USB，先按住 USB-BOOT 再插线，保持约 5 秒后松开。\n2. 刷新设备，选择标为“下载模式”的接口。\n3. 确认实物型号后点击准备。完成后正常重新接线，再识别并配对。")
                Toggle("我已核对实物为 Air8780H1、板载 Air780EHM，并已备份需要保留的原程序／数据", isOn: $m.hardwareConfirmed)
                Button("下载官方固件并准备模块…") { m.confirmFlash = true }
                    .disabled(!m.hardwareConfirmed || m.port.isEmpty)
                Text("只使用固定版本且校验通过的官方固件；不提供其他型号的猜测刷写。刷写后仍需验证 SIM、网络和真实收信。")
                    .font(.callout).foregroundStyle(.secondary)
            }.padding(24)
        }
    }
    var destination: some View {
        VStack(alignment: .leading, spacing: 18) {
            Text("选择飞书或企业微信机器人").font(.headline)
            Text("粘贴完整 Webhook，应用会识别平台。每台 Mac 填写自己的接收地址。")
            SecureField("飞书／企业微信 Webhook（已保存时留空沿用）", text: $m.webhook)
                .textFieldStyle(.roundedBorder).onChange(of: m.webhook) { _ in m.groupConfirmed = false }
            SecureField("飞书签名密钥（未开启签名可留空）", text: $m.secret).textFieldStyle(.roundedBorder)
                .onChange(of: m.secret) { _ in m.groupConfirmed = false }
            Button("保存并发送配置测试") { m.call("test_http", ["webhook": m.webhook, "secret": m.secret]) }
            Text("配置不会进入 GitHub。短信将发送到你填写的平台，请核对群和机器人。")
                .font(.callout).foregroundStyle(.secondary)
            Divider()
            Toggle("我在目标群里收到了本次配置测试，并确认这是正确的接收群", isOn: $m.groupConfirmed)
            Button("启用后台转发") { m.call("start", ["confirmed": m.groupConfirmed]) }
                .buttonStyle(.borderedProminent).disabled(!m.groupConfirmed || !m.installed || !m.webhook.isEmpty || !m.secret.isEmpty)
            Text("启用后可关闭窗口。登录此 Mac 时自动恢复；完成后请从另一部手机发一条真实短信，核对正文和接收时间。")
            Spacer()
        }.padding(24)
    }
    var messages: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 15) {
                Text("在 iPhone 原生“信息”中接收").font(.headline)
                Text("Mac“信息”使用独立发送 Apple 账号，iPhone 保留日常账号。同账号自发自收不作为可靠提醒方案。")
                Button("打开 Mac 信息，登录发送账号") { NSWorkspace.shared.open(URL(fileURLWithPath: "/System/Applications/Messages.app")) }
                TextField("iPhone 接收邮箱或带国家区号的手机号", text: $m.receiver).textFieldStyle(.roundedBorder).onChange(of: m.receiver) { _ in m.phoneConfirmed = false }
                Toggle("我已在 Mac 登录独立发送账号，iPhone 使用另一个账号", isOn: $m.independent)
                Toggle("启用原生投递核验（需要额外的完全磁盘访问权限）", isOn: $m.verifyReceipts)
                Text("可先不授权，仅使用提交发送。完全磁盘访问权限范围较广；未授权时不要把“已提交”当成送达。")
                    .font(.callout).foregroundStyle(.secondary)
                if m.verifyReceipts {
                    Button("打开完全磁盘访问设置") { if let u = URL(string: "x-apple.systempreferences:com.apple.preference.security?Privacy_AllFiles") { NSWorkspace.shared.open(u) } }
                }
                Button("发送 iMessage 测试") { m.call("test_imessage", ["recipient": m.receiver, "independent_account": m.independent, "verify_receipts": m.verifyReceipts]) }
                    .disabled(!m.independent || m.receiver.isEmpty)
                Divider()
                Toggle("手机已收到测试，锁屏有横幅和声音，打开前保持未读", isOn: $m.phoneConfirmed)
                Button("启用 iMessage 通道") { m.call("confirm_imessage", ["confirmed": m.phoneConfirmed, "recipient": m.receiver]) }.disabled(!m.phoneConfirmed)
                Button("关闭 iMessage 通道") { m.call("disable_imessage") }
                Text("需要允许本应用控制“信息”。当前版本保留 Mac 发送记录，不自动删除会话，也不自动登录 Apple 账号。")
                    .font(.callout).foregroundStyle(.secondary)
            }.padding(24)
        }
    }
    var monitor: some View {
        VStack(alignment: .leading, spacing: 16) {
            HStack { Text("本机运行状态").font(.headline); Spacer(); Button("刷新状态") { m.call("status") } }
            LabeledContent("设备配对", value: (m.info["paired"] as? Bool == true) ? "已配对" : "尚未配对")
            LabeledContent("群转发服务", value: (m.info["receiver"] as? Bool == true) ? "已加载（仍需实测短信）" : "未运行")
            LabeledContent("iMessage", value: (m.info["imessage_enabled"] as? Bool == true) ? "已启用" : "未启用")
            if let module = m.info["module"] as? [String: Any], let stamp = module["seen_at"] as? Double {
                LabeledContent("最近模块心跳", value: Date(timeIntervalSince1970: stamp).formatted())
                LabeledContent("SIM 状态", value: String(describing: module["sim_state"] ?? "未知"))
                LabeledContent("网络状态码", value: String(describing: module["network_status"] ?? "未知"))
            } else { Text("尚无模块心跳。服务已加载不等于设备已连接。") }
            if let queue = m.info["queue"] as? [String: Int] {
                LabeledContent("群转发成功段数", value: "\(queue["sent"] ?? 0)")
                LabeledContent("待处理段数", value: "\(queue.filter { $0.key != "sent" }.values.reduce(0,+))")
            }
            Text("数据目录：\(m.info["data_path"] as? String ?? "未读取")").font(.caption).textSelection(.enabled)
            HStack {
                Button("暂停后台") { m.call("stop") }
                Button("恢复后台") { m.call("start", ["confirmed": m.groupConfirmed]) }
                Button("移除后台服务…") { m.confirmUninstall = true }
            }
            Text("暂停与卸载服务均保留本机队列。需要迁移接收地址时，请先处理未完成短信，避免误发到新群。")
                .font(.callout).foregroundStyle(.secondary)
            Spacer()
        }.padding(24)
    }
}
