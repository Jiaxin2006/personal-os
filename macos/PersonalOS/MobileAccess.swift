import AppKit
import CoreImage.CIFilterBuiltins
import SwiftUI

final class MobileAccess: ObservableObject {
    @Published private(set) var starting = false
    @Published private(set) var codes: [String: String] = [:]
    @Published private(set) var error: String?
    private var server: Process?
    private let enabledKey = "mobileAccessEnabled"

    var running: Bool { !codes.isEmpty }

    func restore(backend: () throws -> URL) {
        if UserDefaults.standard.bool(forKey: enabledKey) { start(backend: backend) }
    }

    func enable(backend: () throws -> URL) {
        UserDefaults.standard.set(true, forKey: enabledKey)
        start(backend: backend)
    }

    func disable() {
        UserDefaults.standard.set(false, forKey: enabledKey)
        stop()
    }

    private func start(backend: () throws -> URL) {
        guard server == nil else { return }
        error = nil
        do {
            guard let python = pythonInterpreter() else {
                throw CocoaError(.executableNotLoadable)
            }
            let process = Process()
            process.executableURL = URL(fileURLWithPath: python)
            process.arguments = ["-B", try backend().appendingPathComponent("personal_os/mobile_server.py").path,
                                 "--desktop-parent", String(ProcessInfo.processInfo.processIdentifier)]
            var env = ProcessInfo.processInfo.environment
            env["PATH"] = "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin:" + (env["PATH"] ?? "")
            process.environment = env
            let pipe = Pipe()
            process.standardOutput = pipe
            process.standardError = FileHandle.nullDevice
            process.terminationHandler = { [weak self] completed in
                DispatchQueue.main.async { self?.didExit(completed) }
            }
            starting = true
            server = process
            try process.run()
            let output = pipe.fileHandleForReading
            output.readabilityHandler = { [weak self, weak process] handle in
                // The server writes one short line after it has bound the port.
                let data = handle.availableData
                handle.readabilityHandler = nil
                let value = try? JSONDecoder().decode([String: String].self, from: data)
                DispatchQueue.main.async {
                    guard let self, let process, self.server === process, process.isRunning else { return }
                    if let value, value["app"] != nil, value["timer"] != nil {
                        self.codes = value
                        self.starting = false
                    } else {
                        self.stop()
                        self.error = String(localized: "无法启动手机访问。请检查端口 8765 是否已被使用。")
                    }
                }
            }
        } catch {
            stop()
            self.error = error.localizedDescription
        }
    }

    private func didExit(_ process: Process) {
        guard server === process else { return }
        server = nil
        codes = [:]
        starting = false
        error = String(localized: "无法启动手机访问。请检查端口 8765 是否已被使用。")
    }

    private func stop() {
        let process = server
        server = nil
        codes = [:]
        starting = false
        error = nil
        if let process, process.isRunning { process.terminate() }
    }
}

struct MobileAccessCard: View {
    @EnvironmentObject private var model: AppModel
    @ObservedObject var access: MobileAccess
    let backendRoot: () throws -> URL
    @AppStorage("mobileAccessAddress") private var address = ""
    @State private var showingQR = false
    @State private var copied = false
    @State private var serverAddress = ""
    @State private var serverCodes = ""

    private var isHosted: Bool { !model.hostedAccess.isEmpty }

    private func code(_ scope: String) -> String? {
        isHosted ? model.hostedAccess[scope] as? String : access.codes[scope]
    }

    private var publicOrigin: URL? {
        let url = isHosted ? model.hostedAccess.string("origin") : address
        guard let components = URLComponents(string: url.trimmingCharacters(in: .whitespacesAndNewlines)),
              components.scheme == "https", let host = components.host, !host.isEmpty,
              components.user == nil, components.password == nil, components.query == nil,
              components.fragment == nil, ["", "/"].contains(components.path) else { return nil }
        return components.url
    }

    private func pairingURL(_ origin: URL) -> URL? {
        guard let code = code("app"),
              var components = URLComponents(url: origin, resolvingAgainstBaseURL: false) else { return nil }
        components.path = "/"
        components.fragment = "pair=" + code
        return components.url
    }

    private func connectToServer() {
        guard let codes = try? JSONDecoder().decode([String: String].self, from: Data(serverCodes.utf8)),
              let desktop = codes["desktop"], let app = codes["app"], let timer = codes["timer"] else {
            model.error = String(localized: "请粘贴服务器生成的完整配对信息。")
            return
        }
        model.send(["action": "hosted_connect", "origin": serverAddress, "desktop": desktop,
                    "app": app, "timer": timer], completion: { serverCodes = "" })
    }

    private func copy(_ text: String) {
        NSPasteboard.general.clearContents()
        NSPasteboard.general.setString(text, forType: .string)
        copied = true
    }

    private func qr(_ text: String) -> NSImage? {
        let filter = CIFilter.qrCodeGenerator()
        filter.message = Data(text.utf8)
        guard let output = filter.outputImage else { return nil }
        let scaled = output.transformed(by: CGAffineTransform(scaleX: 5, y: 5))
        guard let code = CIContext().createCGImage(scaled, from: scaled.extent) else { return nil }
        return NSImage(cgImage: code, size: CGSize(width: scaled.extent.width, height: scaled.extent.height))
    }

    var body: some View {
        Card("手机访问") {
            Text(isHosted ? "手机和 Mac 使用独立服务器。Mac 睡眠或关机时，手机仍能计时。" :
                "手机与 Mac 共用计时和记录。使用时请让 Mac 保持唤醒，并打开 Personal OS。")
                .font(.caption).foregroundStyle(.secondary)
            HStack {
                if isHosted || access.running {
                    if !isHosted { Button("关闭手机访问") { access.disable(); showingQR = false; copied = false } }
                    Button("复制应用配对码") { if let value = code("app") { copy(value) } }
                    Button("复制快捷指令配对码") { if let value = code("timer") { copy(value) } }
                } else {
                    Button("开启手机访问") { access.enable(backend: backendRoot) }.disabled(access.starting)
                    if access.error != nil { Button("关闭手机访问") { access.disable() } }
                    if access.starting { ProgressView().controlSize(.small) }
                }
                if copied { Text("已复制").font(.caption).foregroundStyle(.secondary) }
            }
            if let error = access.error { Text(error).foregroundStyle(.red).font(.caption) }
            if isHosted || access.running {
                if !isHosted {
                    Text("在 Mac 和 iPhone 登录同一 Tailscale 网络。在 Mac 终端运行下列命令，然后粘贴返回的 HTTPS 地址。")
                        .font(.caption).foregroundStyle(.secondary)
                    Text(verbatim: "tailscale serve --bg 8765").font(.system(.caption, design: .monospaced)).textSelection(.enabled)
                    Link("查看 Tailscale 设置说明", destination: URL(string: "https://tailscale.com/docs/reference/tailscale-cli/serve")!)
                        .font(.caption)
                    TextField("手机访问的 HTTPS 地址", text: $address).textFieldStyle(.roundedBorder)
                }
                if let origin = publicOrigin, let url = pairingURL(origin) {
                    HStack {
                        Button(showingQR ? "隐藏配对二维码" : "显示配对二维码") { showingQR.toggle() }
                        Button("复制配对链接") { copy(url.absoluteString) }
                    }
                    if showingQR, let image = qr(url.absoluteString) {
                        Image(nsImage: image).interpolation(.none).resizable().scaledToFit().frame(width: 188, height: 188)
                            .padding(12).background(.white).accessibilityLabel("iPhone 配对二维码")
                    }
                    Text("用 iPhone 相机扫码，在 Safari 打开，然后选择「分享 → 添加到主屏幕」。")
                        .font(.caption).foregroundStyle(.secondary)
                }
            }
            if !isHosted {
                DisclosureGroup("连接独立服务器") {
                    VStack(alignment: .leading, spacing: 8) {
                        TextField("手机访问的 HTTPS 地址", text: $serverAddress)
                        SecureField("服务器配对信息", text: $serverCodes)
                        Button("连接服务器") { connectToServer() }
                            .disabled(model.loading || serverAddress.isEmpty || serverCodes.isEmpty)
                    }.padding(.top, 8).textFieldStyle(.roundedBorder)
                }
            }
        }
    }
}
