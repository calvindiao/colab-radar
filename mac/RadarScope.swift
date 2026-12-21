import SwiftUI

extension Color {
    static let sea = Color(red: 0.025, green: 0.445, blue: 0.40)
    static let signal = Color(red: 0.47, green: 0.97, blue: 0.84)
    static let amber = Color(red: 1, green: 0.76, blue: 0.35)
}

/// Static vector artwork. The dial only moves when the user changes mode or a task changes state.
private struct Scope: View {
    let bearing: Double
    let lit: Bool
    var body: some View {
        Canvas { context, size in
            let c = CGPoint(x: size.width / 2, y: size.height / 2)
            context.translateBy(x: c.x, y: c.y)
            let mint = Color.signal
            func circle(_ r: Double, at p: CGPoint = .zero) -> Path {
                Path(ellipseIn: CGRect(x: p.x - r, y: p.y - r, width: r * 2, height: r * 2))
            }
            func ray(_ r: Double, _ angle: Double) -> CGPoint {
                let a = angle * .pi / 180
                return CGPoint(x: cos(a) * r, y: sin(a) * r)
            }
            for r in [20.0, 39, 58, 77, 96, 115] {
                context.stroke(circle(r), with: .color(mint.opacity(r == 77 ? 0.43 : 0.20)), lineWidth: 0.85)
            }
            for angle in stride(from: 0.0, to: 360, by: 3) {
                var line = Path()
                line.move(to: ray(angle.truncatingRemainder(dividingBy: 30) == 0 ? 72 : 75, angle))
                line.addLine(to: ray(77, angle))
                context.stroke(line, with: .color(mint.opacity(0.48)), lineWidth: 0.7)
            }
            for angle in stride(from: 0.0, to: 360, by: 45) {
                var line = Path()
                line.move(to: .zero)
                line.addLine(to: ray(130, angle))
                context.stroke(line, with: .color(mint.opacity(0.16)), lineWidth: 0.8)
            }
            var sector = Path()
            sector.move(to: .zero)
            sector.addArc(
                center: .zero, radius: 77, startAngle: .degrees(bearing - 67), endAngle: .degrees(bearing),
                clockwise: false)
            sector.closeSubpath()
            context.fill(
                sector,
                with: .linearGradient(
                    Gradient(colors: [mint.opacity(0.02), mint.opacity(0.46)]),
                    startPoint: ray(65, bearing - 67), endPoint: ray(50, bearing)))
            var beam = Path()
            beam.move(to: .zero)
            beam.addLine(to: ray(77, bearing))
            context.stroke(beam, with: .color(mint), lineWidth: 1.8)
            context.fill(circle(3.4), with: .color(mint))
            for (r, a, color) in [(51.0, -35.0, lit ? Color.amber : mint), (37, 144, mint.opacity(0.7))] {
                context.fill(circle(8, at: ray(r, a)), with: .color(color.opacity(0.18)))
                context.fill(circle(3.2, at: ray(r, a)), with: .color(color))
            }
        }
        .accessibilityHidden(true)
    }
}

struct RadarScope: View {
    @ObservedObject var model: RadarModel
    private var t: (String, String) -> String { model.t }
    private var status: String {
        switch model.state {
        case "waiting": return t("Waiting for capacity", "正在等可用设备")
        case "creating":
            return model.cancelling ? t("Cancelling", "正在取消") : t("Verifying request", "正在核对申请")
        case "watching": return t("Watching assignments", "正在等分配")
        case "ready": return t("Ready to claim", "等待接手")
        case "claimed": return t("Claimed", "已接手")
        case "found": return t("Assignment found", "发现已有实例")
        case "connected": return model.linked ? t("GPU verified", "显卡已核验") : t("Connection reported", "已收到连接回报")
        case "checking", "deleting": return t("Verifying release", "正在核对释放状态")
        case "review", "protected": return t("Check in Colab", "请在 Colab 中核对")
        default:
            switch model.mode {
            case .agent: return t("Hand off a GPU", "让 AI 接手显卡")
            case .connect: return t("Connect to Colab", "连接到 Colab")
            case .watch: return t("Watch for a match", "等待设备分配")
            case .request: return t("Request a runtime", "限时申请实例")
            }
        }
    }

    private var detail: String {
        if model.linked, let memory = model.task?.clientMemoryMib {
            return "\(memory) MiB  ·  " + t("End in Colab when done.", "用完后请在网页结束实例。")
        }
        switch model.state {
        case "waiting":
            return t("Attempts", "已申请") + "  \(model.task?.attempts ?? 0) / \(model.task?.attemptLimit ?? 0)"
        case "watching": return t("Checks", "已检查") + "  \(model.task?.scans ?? 0)  ·  " + t("Read only", "只读")
        case "creating":
            return model.cancelling
                ? t("Stop requested. Still checking the original request.", "已请求停止，仍在核对原申请的结果。")
                : t("Waiting for the original request.", "正在等待原申请的结果。")
        case "ready": return t("Unclaimed idle sessions may be released.", "到期后将检查并释放无人接手的空闲实例。")
        case "found": return t("Managed by your original client.", "由原客户端管理和释放。")
        case "claimed", "connected": return t("End this session yourself when done.", "使用结束后请自行关闭实例。")
        case "checking", "deleting", "review", "protected":
            return t("Charges may continue. Check the runtime.", "实例可能仍在计费，请及时核对。")
        default:
            switch model.mode {
            case .agent: return t("Use a GPU from Colab in Claude Code or Codex.", "在 Claude Code 或 Codex 中用同一台实例。")
            case .connect: return t("Open an assigned device in a notebook.", "用已有设备打开笔记本，不申请新实例。")
            case .watch: return t("Read only. Get a Mac notification.", "只读检查，发现设备后通知你。")
            case .request: return t("Allocation may use compute units.", "分配成功后可能开始消耗计算单元。")
            }
        }
    }

    var body: some View {
        ZStack(alignment: .leading) {
            LinearGradient(
                colors: [
                    Color(red: 0.044, green: 0.119, blue: 0.178),
                    Color(red: 0.055, green: 0.265, blue: 0.28),
                ],
                startPoint: .leading, endPoint: .trailing)
            Scope(bearing: model.showTask ? -33 : [-18.0, 25, -52, 46][model.mode.rawValue], lit: model.showTask)
                .frame(width: 238, height: 238)
                .frame(maxWidth: .infinity, alignment: .trailing)
                .offset(x: 29)
                .mask(
                    LinearGradient(
                        stops: [
                            .init(color: .clear, location: 0.52),
                            .init(color: .black, location: 0.75),
                        ],
                        startPoint: .leading, endPoint: .trailing))
            VStack(alignment: .leading, spacing: 9) {
                HStack(spacing: 7) {
                    Circle().fill(model.demo ? Color.amber : Color.signal).frame(width: 6, height: 6)
                    Text("\(model.shownFamily)  /  \(model.selected)")
                    if model.demo { Text(t("DEMO", "离线体验")).foregroundStyle(Color.amber) }
                }
                .font(.system(size: 12, weight: .semibold, design: .monospaced))
                .foregroundStyle(Color.signal)
                Text(status).font(.system(size: 26, weight: .semibold)).tracking(-0.5)
                Text(detail).font(.system(size: 13)).foregroundStyle(Color.white.opacity(0.82))
                    .lineLimit(2).fixedSize(horizontal: false, vertical: true)
            }
            .frame(width: 291, alignment: .leading)
            .padding(.horizontal, 22)
            .foregroundStyle(.white)
        }
        .frame(height: 145)
        .clipShape(RoundedRectangle(cornerRadius: 16, style: .continuous))
    }
}
