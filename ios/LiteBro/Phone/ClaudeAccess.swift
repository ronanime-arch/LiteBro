import CryptoKit
import Foundation
import LocalAuthentication
import SwiftUI

/// «Полный доступ для Claude»: one Face ID opens everything the iphone skill uses — the files (writable), taps,
/// the screen permission and, if asked, the cloud channel — for a while; «Вернуть защиту» closes all of it at once.
/// Its secrets do not change from one time to the next, nor with a reinstall: they are HMACs of the cloud key in
/// the keychain (`CloudRelay.key`), so Claude keeps one code (litebro-cloud:…#<key>), works the two addresses out of
/// it and finds the phone in the Wi-Fi by itself, or reaches it through the relay. «Новый ключ» makes a new key:
/// the old code and both addresses stop working.
final class ClaudeAccess: ObservableObject {
    static let shared = ClaudeAccess()

    /// Until when the access is open; nil — closed
    @Published private(set) var until: Date?
    @Published var error: String?
    /// Bumped to have the view open the system sheet of the screen broadcast (iOS starts it only by a tap there)
    @Published var askBroadcast = 0

    var active: Bool { until != nil }

    private init() {
        // A permission left from before LiteBro was closed: the files are closed now, so the screen goes too
        if ScreenShare.token == Self.screenToken { ScreenShare.revoke() }
    }

    /// The secret of an address: the first 16 bytes of HMAC-SHA256(key, label), base64url. The iphone skill does the same
    static func secret(_ label: String) -> String {
        let mac = HMAC<SHA256>.authenticationCode(for: Data(label.utf8), using: SymmetricKey(data: CloudRelay.key()))
        return CloudRelay.b64url(Data(mac).prefix(16))
    }

    static var filesToken: String { secret("litebro files") }
    static var screenToken: String { secret("litebro screen") }

    func start(minutes: Int, cloud: Bool, relay: String) {
        error = nil
        LAContext().evaluatePolicy(.deviceOwnerAuthentication, localizedReason: L("Полный доступ к телефону для Claude")) { ok, _ in
            DispatchQueue.main.async {
                guard ok else { return }
                self.open(minutes: max(minutes, 5), cloud: cloud, relay: relay)
            }
        }
    }

    private func open(minutes: Int, cloud: Bool, relay: String) {
        // Opened again while open: the screen permission stays (its secret is the same), the showing goes on
        until = nil
        let f = FileShare.shared
        f.run(minutes: minutes, readOnly: false, cloud: cloud, token: Self.filesToken)
        guard f.running else {
            error = f.error
            return
        }
        if cloud { CloudRelay.shared.start(relay: relay) }
        _ = ScreenShare.allow(minutes: minutes, token: Self.screenToken)
        ScreenShare.control = true
        until = f.until ?? Date().addingTimeInterval(TimeInterval(minutes * 60))
        if !ScreenShare.answers() { askBroadcast += 1 }
    }

    /// «Вернуть защиту»: the files, the cloud, the screen, the virtual devices
    func stop() {
        FileShare.shared.stop()
        filesStopped()
        ScreenShare.revoke()
    }

    /// The files closed (their time ran out, or by hand): the access ends with them
    func filesStopped() {
        guard until != nil else { return }
        until = nil
        ScreenShare.revoke()
    }

    /// «Новый ключ»: everything closes, the code Claude has and both addresses stop working
    func newKey() {
        stop()
        CloudRelay.deleteKey()
        _ = CloudRelay.key()
    }
}

/// While the access is open: a bar over the browser with the time and «Вернуть защиту», so it is not forgotten
struct ClaudeAccessBar: View {
    @ObservedObject private var access = ClaudeAccess.shared

    var body: some View {
        if let until = access.until {
            HStack(spacing: 8) {
                Image(systemName: "lock.open.fill")
                Text(L("Claude: полный доступ до") + " " + until.formatted(date: .omitted, time: .shortened))
                    .font(.footnote.weight(.semibold)).lineLimit(1).minimumScaleFactor(0.7)
                Spacer(minLength: 4)
                Button(L("Вернуть защиту")) { access.stop() }
                    .font(.footnote.weight(.semibold))
                    .buttonStyle(.borderedProminent).tint(.white).foregroundStyle(.orange)
                    .controlSize(.small)
            }
            .foregroundStyle(.white)
            .padding(.horizontal, 12).padding(.vertical, 6)
            .background(Color.orange.ignoresSafeArea(edges: .top))
        }
    }
}
