import Combine
import SwiftUI

@main
struct ColabRadarApp: App {
    @StateObject private var model = RadarModel()
    var body: some Scene {
        Window("Colab Radar", id: "main") {
            RadarWindow(model: model)
        }
        .windowResizability(.contentSize)
        .commands { CommandGroup(replacing: .newItem) {} }
    }
}

struct RadarWindow: View {
    @ObservedObject var model: RadarModel
    private var t: (String, String) -> String { model.t }
    private let timer = Timer.publish(every: 15, on: .main, in: .common).autoconnect()
    @Environment(\.colorScheme) private var scheme
    private var accent: Color { scheme == .dark ? Color.signal : Color.sea }

    var body: some View {
        VStack(spacing: 18) {
            RadarScope(model: model)
            if model.showTask { currentTask } else { composer }
            if !model.note.isEmpty && !model.settings {
                Label(model.note, systemImage: model.warning ? "exclamationmark.triangle" : "info.circle")
                    .font(.callout).foregroundStyle(model.warning ? Color.orange : .secondary)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .fixedSize(horizontal: false, vertical: true)
                    .textSelection(.enabled)
            }
            Divider()
            HStack(spacing: 14) {
                Button {
                    model.settings = true
                } label: {
                    Label(t("Settings", "账号与设置"), systemImage: "gearshape")
                }
                if !model.demo {
                    Link(destination: URL(string: "https://colab.research.google.com/")!) {
                        Label(t("Colab home", "Colab 首页"), systemImage: "arrow.up.right")
                    }.help(t("Open Colab without selecting a runtime", "打开 Colab 首页，不指定实例"))
                }
                Spacer()
                if model.busy { ProgressView().controlSize(.small) }
                if !RadarCLI.preview && (!model.pending || model.demo) {
                    Button(model.demo ? t("Exit demo", "退出体验") : t("Try offline", "离线体验")) {
                        model.switchDemo()
                    }
                }
                Button {
                    model.refresh()
                } label: {
                    Image(systemName: "arrow.clockwise").frame(width: 20, height: 18)
                }.accessibilityLabel(t("Refresh local status", "刷新本地状态")).help(
                    t("Refresh local status", "刷新本地状态"))
            }.buttonStyle(.plain).foregroundStyle(.secondary)
        }
        .padding(22).frame(width: 510)
        .background(Color(nsColor: .windowBackgroundColor))
        .tint(accent)
        .disabled(model.busy)
        .sheet(isPresented: $model.settings) { Preferences(model: model) }
        .alert(item: $model.consent, content: confirmation)
        .onAppear { model.refresh() }
        .onReceive(timer) { _ in
            if (model.pending || model.canHandOff || model.linked) && !model.demo && !model.settings && model.consent == nil && NSApp.isActive {
                model.refresh()
            }
        }
        .onReceive(NotificationCenter.default.publisher(for: NSApplication.didBecomeActiveNotification)) { _ in
            if !model.settings && model.consent == nil { model.refresh() }
        }
        .onReceive(NotificationCenter.default.publisher(for: NSApplication.willTerminateNotification)) { _ in
            try? FileManager.default.removeItem(at: RadarCLI.demoHome)
        }
    }

    private var composer: some View {
        VStack(spacing: 19) {
            Picker(t("Action", "操作"), selection: $model.mode) {
                Text(t("Connect", "连接已有")).tag(Job.connect)
                Text(t("Agent", "交给 AI")).tag(Job.agent)
                Text(t("Watch", "等卡通知")).tag(Job.watch)
                Text(t("Request", "限时申请")).tag(Job.request)
            }
            .pickerStyle(.segmented).labelsHidden().controlSize(.large)
            .onChange(of: model.mode) { value in
                model.clearNote()
                if value == .agent && model.family != "GPU" {
                    model.family = "GPU"
                    model.device = "A100"
                }
                if value == .request { model.minutes = min(model.minutes, 120) }
                if value == .watch { model.minutes = max(model.minutes, 30) }
            }
            HStack {
                Label(model.mode == .agent ? t("Browser GPU", "网页已分配的显卡") : t("Accelerator", "加速器"),
                      systemImage: "cpu").fontWeight(.medium)
                Spacer()
                if model.mode != .agent {
                    Picker(t("Type", "设备类型"), selection: $model.family) {
                        Text("GPU").tag("GPU")
                        Text("TPU").tag("TPU")
                    }.labelsHidden().pickerStyle(.segmented).frame(width: 128)
                        .onChange(of: model.family) { _ in
                            model.device = model.choices[0]
                            model.clearNote()
                        }
                }
                Picker(t("Model", "型号"), selection: $model.device) {
                    ForEach(model.choices, id: \.self) { Text($0).tag($0) }
                }.labelsHidden().frame(width: 108)
                    .onChange(of: model.device) { _ in model.clearNote() }
            }
            if model.mode == .request || model.mode == .watch {
                HStack {
                    Label(t("Wait limit", "最多等待"), systemImage: "clock").fontWeight(.medium)
                    Spacer()
                    Text(t("Every \(model.interval) min", "每 \(model.interval) 分钟一次")).foregroundStyle(.secondary)
                    Picker(t("Duration", "时长"), selection: $model.minutes) {
                        ForEach(model.mode == .watch ? [30, 60, 120, 300] : [10, 30, 60, 120], id: \.self) {
                            time in
                            Text(t("\(time) min", "\(time) 分钟")).tag(time)
                        }
                    }.labelsHidden().frame(width: 108)
                }
            }
            switch model.mode {
            case .connect, .agent:
                if model.choicesForConnection.isEmpty {
                    if model.mode == .agent {
                        primary(t("Find my GPU", "查找已分配的显卡"), "magnifyingglass", model.start)
                        Text(t("Uses Colab CLI on this Mac. Sign in with the same Google account.",
                               "通过本机 Colab CLI 查找，请使用与网页相同的 Google 账号。"))
                            .font(.callout).foregroundStyle(.secondary)
                    } else {
                        primary(t("Find & open in Colab", "查找并打开 Colab"), "arrow.up.right.square", model.start)
                    }
                } else {
                    Menu(t("Choose a runtime", "选择实例")) {
                        ForEach(model.choicesForConnection, id: \.ref) { runtime in
                            Button("\(model.device) · \(runtime.shape) · \(runtime.ref.prefix(10))") {
                                if model.mode == .agent { model.prepareHandoff(runtime.ref) }
                                else { model.connect(runtime.ref) }
                            }
                        }
                    }.controlSize(.large)
                }
            case .watch: primary(t("Start watching", "开始后台检查"), "bell", model.start)
            case .request: primary(t("Review request", "核对申请"), "bolt", model.start)
            }
        }
    }

    @ViewBuilder private var currentTask: some View {
        if let row = model.task, let id = row.taskId {
            HStack {
                Label(id, systemImage: "number").font(.system(.callout, design: .monospaced)).textSelection(
                    .enabled)
                Spacer()
                if model.state == "ready" {
                    TimelineView(.periodic(from: .now, by: 1)) { context in
                        let seconds = secondsLeft(row, at: context.date)
                        Text(
                            t("Claim within ", "接手剩余 ") + String(format: "%02d:%02d", seconds / 60, seconds % 60)
                        )
                        .font(.headline.monospacedDigit()).foregroundStyle(accent)
                    }
                } else if model.pending, let due = date(row.nextCheckAt), !model.demo {
                    Text(t("Next check ", "下次检查 ") + due.formatted(date: .omitted, time: .shortened))
                } else {
                    if let shape = row.shape, model.canHandOff || model.linked {
                        Text(shape == "STANDARD" ? "Standard" : "High RAM")
                        Text("·")
                    }
                    Text(row.source == "cli" ? "Colab CLI" : "Radar API")
                }
            }.foregroundStyle(.secondary)
            if model.linked {
                if let operation = model.lastOperation {
                    Label(operation, systemImage: "terminal")
                        .font(.headline).frame(maxWidth: .infinity, alignment: .leading)
                }
                Label(t("Use this task ID for scripts and files. Detach only unlinks this Mac.",
                        "运行脚本、传输文件时使用上方任务号。解除关联不会停止计费。"),
                      systemImage: "link")
                    .font(.callout).foregroundStyle(.secondary)
                    .fixedSize(horizontal: false, vertical: true)
                    .frame(maxWidth: .infinity, alignment: .leading)
            }
            if model.canHandOff {
                VStack(alignment: .leading, spacing: 6) {
                    Label(t("Hand off to Claude Code or Codex", "交给 Claude Code 或 Codex"), systemImage: "terminal")
                        .font(.headline)
                    Text(model.demo
                        ? t("Try the hardware check without connecting to Colab.", "模拟核验型号和显存，不连接 Colab。")
                        : t("Paste the prompt into one local chat to verify this GPU. Only continue if this is your runtime.",
                            "确认是你刚拿到的实例后，把指令粘贴到一个本地对话。仅核验显卡，不会开始训练。"))
                        .font(.callout).foregroundStyle(.secondary)
                        .fixedSize(horizontal: false, vertical: true)
                }.frame(maxWidth: .infinity, alignment: .leading)
            }
            HStack(spacing: 14) {
                switch model.state {
                case "waiting", "watching", "creating":
                    Button(model.cancelling ? t("Stopping…", "正在停止…") : t("Stop waiting", "停止等待")) {
                        model.perform(["cancel", id])
                    }.disabled(model.cancelling)
                    if model.demo {
                        primary(t("Simulate a match", "模拟发现设备"), "forward") { model.perform(["advance", "300"]) }
                    } else {
                        Spacer()
                        if let until = date(row.waitUntil) {
                            Text(t("Until ", "最晚至 ") + until.formatted(date: .omitted, time: .shortened))
                                .foregroundStyle(.secondary)
                        }
                    }
                case "ready":
                    Button(t("Decline", "放弃实例")) { model.consent = .release }
                    if model.demo {
                        Button(t("Skip 10 min", "快进 10 分钟")) { model.perform(["advance", "600"]) }
                    }
                    primary(t("Claim & open", "接手并打开"), "arrow.up.right.square") { model.consent = .claim }
                        .disabled(row.claimable != true)
                case "found", "connected", "claimed":
                    if model.linked {
                        Button(t("Detach", "解除关联")) { model.consent = .detach }
                    } else {
                        Button(t("New task", "新任务")) { model.reset() }
                    }
                    if model.canHandOff {
                        Button(t("Open in Colab", "网页打开")) { model.perform(["open", id]) }
                        if model.demo {
                            primary(t("Simulate handoff", "模拟接手"), "terminal") {
                                model.perform(["attach", id])
                            }
                        } else {
                            primary(t("Copy agent prompt", "复制接手指令"), "doc.on.doc", model.copyHandoff)
                        }
                    } else {
                        primary(t("Open in Colab", "在 Colab 中打开"), "arrow.up.right.square") {
                            model.perform(["open", id])
                        }
                    }
                case "review", "protected":
                    if model.state == "protected" { Button(t("New task", "新任务")) { model.reset() } }
                    Link(t("Recovery guide", "查看恢复指南"), destination: Preferences.guide)
                default:
                    Label(t("Waiting for verification…", "正在等待核验…"), systemImage: "clock")
                }
            }
        }
    }

    private func date(_ value: String?) -> Date? {
        value.flatMap { ISO8601DateFormatter().date(from: $0) }
    }

    private func secondsLeft(_ row: ResultRow, at now: Date) -> Int {
        if model.demo { return row.claimSecondsRemaining ?? 0 }
        return max(0, Int(ceil((date(row.claimBy) ?? now).timeIntervalSince(now))))
    }

    private func primary(_ title: String, _ icon: String, _ action: @escaping () -> Void) -> some View {
        Button(action: action) {
            Label(title, systemImage: icon)
                .font(.system(size: 14, weight: .semibold)).foregroundStyle(.white)
                .frame(maxWidth: .infinity, minHeight: 42)
                .background(Color.sea, in: RoundedRectangle(cornerRadius: 10, style: .continuous))
                .contentShape(Rectangle())
        }.buttonStyle(.plain)
    }

    private func confirmation(_ item: Consent) -> Alert {
        let title: String
        let text: String
        switch item {
        case .request:
            title = t("Request \(model.device)?", "申请 \(model.device)？")
            text = t(
                "Up to \(model.minutes / 10) attempts in \(model.minutes) min. Allocation may cost compute units immediately. Keep this Mac online. Radar checks unclaimed, idle runtimes for release after 10 minutes. Cleanup can fail.",
                "最多等待 \(model.minutes) 分钟，最多申请 \(model.minutes / 10) 次。分配成功就可能扣费。请保持 Mac 在线。10 分钟无人接手时，Radar 会核对归属和空闲状态后尝试释放，清理可能失败。"
            )
        case .claim:
            title = t("Take responsibility for this runtime?", "接手这个实例？")
            text = t(
                "Automatic cleanup stops even if the notebook cannot open. End the runtime yourself when finished.",
                "接手后将停止自动释放。即使网页无法打开，也需要你在用完后手动关闭实例。")
        case .release:
            title = t("Decline this runtime?", "放弃这个实例？")
            text = t(
                "If confirmed idle, Radar will try to delete it and its files.", "确认空闲后，Radar 会尝试删除这个实例及其文件。")
        case .detach:
            title = t("Detach the local agent?", "解除本地关联？")
            text = t("This forgets the local link. It does not stop training or billing. End the runtime in Colab.",
                     "只解除本地关联。训练和计费可能仍在继续，请在 Colab 网页结束实例。")
        case .install, .manage: return Preferences.confirmation(item, model)
        }
        return Alert(
            title: Text(title), message: Text(text),
            primaryButton: .default(Text(t("Confirm", "确认"))) { model.approve(item) },
            secondaryButton: .cancel(Text(t("Cancel", "取消"))))
    }
}
