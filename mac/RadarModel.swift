import SwiftUI

enum Job: Int { case connect, watch, request }
enum Consent: String, Identifiable {
    case request, claim, release, install, manage
    var id: String { rawValue }
}

@MainActor
final class RadarModel: ObservableObject {
    @Published var chinese =
        (RadarCLI.preview ? nil : UserDefaults.standard.object(forKey: "chinese") as? Bool)
        ?? (Locale.preferredLanguages.first?.hasPrefix("zh") == true)
    {
        didSet { if !RadarCLI.preview { UserDefaults.standard.set(chinese, forKey: "chinese") } }
    }
    @Published var demo = RadarCLI.preview
    @Published var settings = false
    @Published var busy = false
    @Published var consent: Consent?
    @Published var settingsConsent: Consent?
    @Published var mode = Job.connect
    @Published var family = "GPU"
    @Published var device = "A100"
    @Published var minutes = 60
    @Published var source = "cli" { didSet { clearNote() } }
    @Published var choicesForConnection: [ResultRow.Assignment] = []
    @Published var task: ResultRow?
    @Published var account: ResultRow?
    @Published var note = ""
    @Published var warning = false
    @Published var worker: Bool?
    private var dismissed: String?

    func t(_ en: String, _ zh: String) -> String { chinese ? zh : en }
    var state: String { task?.state ?? "idle" }
    var cancelling: Bool { state == "creating" && task?.cancelling == true }
    var pending: Bool { ["watching", "waiting", "creating", "checking", "deleting", "ready"].contains(state) }
    var showTask: Bool { pending || ["review", "protected", "claimed", "connected", "found"].contains(state) }
    var selected: String { showTask ? task?.accelerator ?? task?.targets?.first ?? device : device }
    var shownFamily: String { showTask ? task?.variant ?? family : family }
    var interval: Int { mode == .watch ? 5 : 10 }
    var choices: [String] {
        var names = family == "GPU" ? ["A100", "L4", "T4", "H100", "G4"] : ["V5E1", "V6E1"]
        for row in account?.specs ?? [] where row.eligible && row.shape == "STANDARD" {
            if let name = family == "GPU" ? row.gpu : row.tpu, !names.contains(name) { names.append(name) }
        }
        return names
    }

    func clearNote() {
        note = ""
        warning = false
        choicesForConnection = []
    }
    func reset() {
        dismissed = task?.taskId
        task = nil
        clearNote()
    }
    func switchDemo() {
        guard !busy, !RadarCLI.preview else { return }
        reset()
        account = nil
        worker = nil
        dismissed = nil
        demo.toggle()
        mode = .connect
        refresh()
    }

    func explain(_ code: String, _ fallback: String?) -> String {
        switch code {
        case "cli_login", "cli_unavailable", "cli_missing":
            return t(
                "Sign in with colab sessions, or choose Radar API in Settings.",
                "请在终端运行 colab sessions 登录，或在设置中选择 Radar API。")
        case "agent_required":
            return t("Enable background checks in Settings, then retry.", "请在设置里启用后台检查，再重试。")
        case "login_required", "reauth_required", "manage_required":
            return t("Check your Radar sign-in and permissions in Settings.", "请在设置中检查 Radar 登录和权限。")
        case "no_browser_endpoint":
            return t(
                "No verified browser address. Use the original client and check charges.",
                "未获取到可核验的网页地址，请用原客户端连接并检查计费。")
        case "client_required", "google_extra_required":
            return t(
                "Finish Google setup first. Open the setup guide in Settings.",
                "需先完成 Google 配置，请查看设置里的配置指南。")
        case "ineligible", "unknown_gpu":
            return t("Check your eligible devices in Settings.", "请在设置中查看账号可申请的设备。")
        case "existing_runtime":
            return t("Already assigned a different runtime. Check Colab first.", "账号已有其他实例，请先在 Colab 中核对。")
        case "access_denied", "quota":
            return t("Check account permissions and limits in Colab.", "请在 Colab 中检查账号权限和配额。")
        case "capacity":
            return t("Colab could not allocate the requested device.", "本次未能分配到目标设备。")
        case "rate_limit":
            return t("Rate limited. Check the task before retrying.", "触发限流，请查看当前任务，避免重复申请。")
        case "runtime_changed":
            return t("The original runtime has changed. Recheck in Colab.", "原实例已变化，请在 Colab 中核对。")
        case "already_running", "busy":
            return t("A task is active or updating. Refresh to check.", "任务正在运行或更新，请刷新查看。")
        case "multiple_matches":
            return t("Multiple matches. Choose a specific runtime before connecting.", "发现多个同型号实例，请选定要连接的实例。")
        default: return chinese ? "请检查任务状态及配置指南（\(code)）。" : fallback ?? code
        }
    }

    /// All actions are explicit. Polls below only read Radar's local task record.
    func perform(_ args: [String], quiet: Bool = false, thenOpen: Bool = false) {
        guard !busy else { return }
        busy = true
        if !quiet { clearNote() }
        let offline = demo
        Task {
            defer { busy = false }
            do {
                let row = try await RadarCLI.run(args, demo: offline)
                apply(row, action: args.first ?? "", quiet: quiet)
                if args.first == "connect" && row.errorCode == "multiple_matches" {
                    let list = try await RadarCLI.run(
                        ["discover", "--source", source, "--" + family.lowercased(), device], demo: offline)
                    if list.errorCode != nil { apply(list, action: "discover", quiet: false) }
                    choicesForConnection = ((list.gpus ?? []) + (list.tpus ?? [])).filter { $0.matches }
                } else if thenOpen, let id = row.taskId, row.state == "found" || row.state == "claimed" {
                    apply(try await RadarCLI.run(["open", id], demo: offline), action: "open", quiet: false)
                }
            } catch {
                warning = true
                note = t("Cannot read Radar. Rebuild the app from this checkout.", "无法读取 Radar，请从当前项目重新构建应用。")
            }
        }
    }

    private func apply(_ row: ResultRow, action: String, quiet: Bool) {
        if action == "account" { account = row.specs == nil ? nil : row }
        if action == "login", row.authorized == true {
            account = nil
            note = t("Signed in. Check access to see eligible devices.", "已登录，点击查看权限即可核对设备。")
        }
        if let value = row.healthy {
            worker = value
            note =
                value
                ? t("Background checks are ready.", "后台检查已就绪。")
                : t("Waiting for the worker. Check again shortly.", "等待后台服务响应，请稍后再检查。")
        }
        if row.submitted == true { note = t("Test notification submitted.", "测试通知已提交。") }
        if action == "connect", row.state == "unassigned" {
            note = t("No matching assignment. Open Colab home to choose a notebook.",
                     "没有已分配的匹配设备，可从 Colab 首页选择笔记本。")
            return
        }
        if action != "connect", row.state != nil, row.taskId != dismissed || row.taskId == nil {
            let changed = task?.state != row.state || task?.taskId != row.taskId
            task = row
            if changed { clearNote() }
            if row.state == "expired" && (!quiet || changed) {
                note =
                    row.kind == "watch"
                    ? t("No matching assignment found.", "没有发现已分配的匹配设备。")
                    : t("Wait ended. No more attempts.", "等待已结束，不再申请。")
            } else if ["released", "cancelled", "closed"].contains(state) && changed {
                note = state == "released" ? t("Runtime released.", "实例已释放。") : t("Task closed.", "任务已结束。")
            }
        }
        if let code = row.errorCode, !(quiet && code == "busy") {
            warning = true
            note = explain(code, row.message)
        } else if let opened = row.browserRequested {
            note =
                opened
                ? t("Check the notebook connection in your browser.", "已请求打开网页，请在浏览器确认连接。")
                : t("Demo only. No browser was opened.", "离线体验完成，未打开浏览器。")
        }
    }

    func refresh() { perform(["status"], quiet: true) }

    func connect(_ ref: String? = nil) {
        let selection = ref.map { ["--ref", $0] } ?? []
        let deviceArgs = ["--" + family.lowercased(), device]
        let command = ["connect", "--source", source] + deviceArgs + selection
        perform(command + (demo ? ["--scenario", "all"] : []))
    }

    func start() {
        let pair = ["--" + family.lowercased(), device]
        switch mode {
        case .connect:
            connect()
        case .watch:
            perform(
                ["watch", "--source", source, "--max-minutes", String(minutes)] + pair
                    + (demo ? ["--scenario", "appears"] : []))
        case .request:
            if demo { request() } else { consent = .request }
        }
    }

    private func request() {
        let duration = min(minutes, 120)
        perform(
            [
                "wait", "--" + family.lowercased(), device, "--max-minutes", String(duration),
                "--attempts", String(duration / 10),
            ] + (demo ? [] : ["--live", "--yes"]))
    }

    func approve(_ action: Consent) {
        switch action {
        case .request: request()
        case .install: perform(["agent", "install"])
        case .manage: perform(["login", "--manage"])
        case .claim, .release:
            guard let id = task?.taskId else { return }
            perform([action.rawValue, id], thenOpen: action == .claim)
        }
    }
}
