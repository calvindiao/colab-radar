import SwiftUI

struct Preferences: View {
    @ObservedObject var model: RadarModel
    private var t: (String, String) -> String { model.t }
    static let guide = URL(string: "https://github.com/calvindiao/colab-radar/blob/main/docs/google.md")!

    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            HStack {
                Text(t("Settings", "账号与设置")).font(.title2.bold())
                Spacer()
                Button(model.chinese ? "English" : "简体中文") {
                    model.chinese.toggle()
                    model.clearNote()
                }
                Button(t("Done", "完成")) { model.settings = false }.keyboardShortcut(.defaultAction)
            }
            Divider()
            Picker(t("Connect and watch via", "连接与检查使用"), selection: $model.source) {
                Text("Colab CLI").tag("cli")
                Text("Radar API").tag("api")
            }.pickerStyle(.segmented)
            Text(
                model.source == "cli"
                    ? t(
                        "Use the account signed in with colab sessions. Your Radar login may differ.",
                        "使用 colab sessions 登录的账号，可能与 Radar 登录的账号不同。")
                    : t(
                        "The Colab API requires management access to list runtimes.",
                        "通过 Colab API 列出实例需要管理权限。")
            )
            .foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            Divider()
            Text(t("Radar account", "Radar 账号")).font(.headline)
            HStack {
                if !model.demo {
                    Button(t("Sign in · read only", "登录 · 只读")) { model.perform(["login"]) }
                    Button(t("Allow management…", "授权管理…")) { model.settingsConsent = .manage }
                }
                Button(t("Check access", "查看权限")) { model.perform(["account"]) }
            }
            if let account = model.account {
                let eligible = (account.specs ?? []).filter { $0.eligible && $0.shape == "STANDARD" }
                let names = eligible.compactMap { $0.gpu ?? $0.tpu }.joined(separator: "  ·  ")
                VStack(alignment: .leading, spacing: 5) {
                    Text("\(account.tier ?? "—")  ·  \(account.scope ?? "—")")
                    Text(t("Eligible standard devices", "可申请的标准设备") + "  " + (names.isEmpty ? "—" : names))
                        .foregroundStyle(.secondary).lineLimit(4)
                    Text(t("Eligibility does not guarantee availability.", "账号有权限也可能暂时没有空闲实例。"))
                        .font(.caption).foregroundStyle(.secondary)
                }
            }
            if !model.demo {
                Divider()
                Text(t("Background checks", "后台检查")).font(.headline)
                HStack {
                    Button(t("Check status", "检查状态")) { model.perform(["agent", "status"]) }
                    if model.worker != true {
                        Button(t("Enable…", "启用…")) { model.settingsConsent = .install }
                    }
                    Button(t("Test notification", "测试通知")) { model.perform(["notify-test"]) }
                }
            }
            if model.busy { ProgressView().controlSize(.small) }
            if !model.note.isEmpty {
                Text(model.note).font(.callout).foregroundStyle(model.warning ? Color.orange : .secondary)
                    .fixedSize(horizontal: false, vertical: true).textSelection(.enabled)
            }
            if !model.demo { Link(t("Google setup & recovery guide", "Google 配置与恢复指南"), destination: Self.guide) }
        }
        .padding(24).frame(width: 460)
        .disabled(model.busy)
        .interactiveDismissDisabled(model.busy)
        .alert(item: $model.settingsConsent) { Self.confirmation($0, model) }
    }

    @MainActor static func confirmation(_ item: Consent, _ model: RadarModel) -> Alert {
        let t = model.t
        let install = item == .install
        let title =
            install ? t("Enable background checks?", "启用后台检查？") : t("Allow runtime management?", "允许管理实例？")
        let text =
            install
            ? t(
                "Install a per-user Mac worker. It checks local tasks every minute. No Google requests while idle.",
                "为当前 Mac 用户安装后台服务。它每分钟检查本地任务，空闲时不请求 Google。")
            : t(
                "Open Google sign-in for permission to list, create and delete runtimes. This does not start a request.",
                "将打开 Google 登录，申请列出、创建和删除实例的权限。这一步不会申请设备。")
        return Alert(
            title: Text(title), message: Text(text),
            primaryButton: .default(Text(t("Continue", "继续"))) { model.approve(item) },
            secondaryButton: .cancel(Text(t("Cancel", "取消"))))
    }
}
