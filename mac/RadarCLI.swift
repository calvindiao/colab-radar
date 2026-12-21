import Foundation

/// A small typed view of the CLI's public JSON. This app never asks for a token or runtime name.
struct ResultRow: Decodable, Sendable {
    struct Spec: Decodable, Sendable {
        let gpu, tpu, shape: String?
        let eligible: Bool
    }
    struct Assignment: Decodable, Sendable {
        let ref, shape: String
        let matches: Bool
    }
    let gpus, tpus: [Assignment]?
    let state, taskId, kind, source, errorCode, message, shape, operation: String?
    let agentAttached: Bool?
    let agentOperation, agentResult: String?
    let clientMemoryMib, assignedCount: Int?
    let targets: [String]?
    let variant, accelerator, claimBy, nextCheckAt, waitUntil: String?
    let scans, attempts, attemptLimit, claimSecondsRemaining: Int?
    let claimable, cancelling, healthy, browserRequested, authorized, submitted: Bool?
    let tier, scope: String?
    let specs: [Spec]?

    static func decode(_ data: Data) throws -> Self {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        return try decoder.decode(Self.self, from: data)
    }
}

enum RadarCLI {
    static let root = Bundle.main.bundleURL.deletingLastPathComponent().deletingLastPathComponent()
    static let preview = CommandLine.arguments.contains("--preview")
    static let demoHome = FileManager.default.temporaryDirectory
        .appendingPathComponent("colab-radar-" + UUID().uuidString, isDirectory: true)

    /// Local builds are tied to the checkout that built them. Moving the bundle cannot
    /// make it run a different adjacent program. The bundle contains no home directory path.
    static func launcher() throws -> URL {
        let fm = FileManager.default
        let attrs = try fm.attributesOfItem(atPath: root.path)
        let id = [attrs[.systemNumber], attrs[.systemFileNumber]].compactMap { ($0 as? NSNumber)?.stringValue }
        let file = root.appendingPathComponent("colab-radar")
        guard id.count == 2, Bundle.main.bundleURL.deletingLastPathComponent().lastPathComponent == "dist",
            id.joined(separator: "-") == Bundle.main.infoDictionary?["RadarCheckout"] as? String,
            fm.isExecutableFile(atPath: file.path)
        else { throw CocoaError(.fileReadNoPermission) }
        return file
    }

    static func run(_ args: [String], demo: Bool) async throws -> ResultRow {
        try await Task.detached(priority: .userInitiated) {
            let command = Process()
            let pipe = Pipe()
            let offline = preview || demo
            let env = ProcessInfo.processInfo.environment
            var clean = env.filter {
                ["USER", "LOGNAME", "HOME", "TMPDIR", "LANG", "COLAB_CLI_PUBLIC_API"].contains($0.key)
            }
            clean["PATH"] = "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
            if offline {
                try FileManager.default.createDirectory(
                    at: demoHome, withIntermediateDirectories: true,
                    attributes: [.posixPermissions: 0o700])
                clean["HOME"] = demoHome.path
            }
            command.executableURL = try launcher()
            command.currentDirectoryURL = root
            command.environment = clean
            command.arguments = args + ["--json"] + (offline ? ["--simulate"] : [])
            command.standardInput = FileHandle.nullDevice
            command.standardOutput = pipe
            command.standardError = FileHandle.nullDevice
            try command.run()
            let data = pipe.fileHandleForReading.readDataToEndOfFile()
            command.waitUntilExit()
            // Exit 1 can mean a valid empty check. Decide from the structured result.
            return try ResultRow.decode(data)
        }.value
    }
}
