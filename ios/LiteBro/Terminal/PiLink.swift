import Foundation
import NIOCore

/// What `lb status` on the server says (ios/pi-kit/lb)
struct PiStatus: Decodable {
    struct Machine: Decodable {
        var host: String
        var temp: Double?
        var memTotal: Int?
        var memUsed: Int?
        var disk: Int?
        var uptime: Int?
    }
    struct Repo: Decodable, Identifiable {
        var name: String
        var git: Bool?
        var branch: String?
        var dirty: Bool?
        var session: String?
        var activity: Int?
        var agents: Int?
        var state: String?
        var id: String { name }
    }
    struct Service: Decodable, Identifiable {
        var title: String
        var unit: String
        var state: String
        var id: String { unit }
    }
    struct Job: Decodable {
        var name: String
        var state: String
        var at: Int?
    }
    struct Window: Decodable, Identifiable {
        var index: Int
        var name: String
        var active: Bool
        var state: String?
        var kind: String?
        var message: String?
        /// When the hook wrote the state: a new question in the same window has a new time
        var at: Int?
        var id: Int { index }
    }
    struct Current: Decodable {
        var session: String
        var repo: String?
        var windows: [Window]
    }
    var kit: Int
    var machine: Machine
    var repos: [Repo]
    var services: [Service]
    var secrets: [String]
    var job: Job?
    var iphone: Bool?
    var current: Current?
}

/// The second SSH connection of the «Claude» remote: no terminal, only `lb` commands over exec channels.
/// It signs in the same way the terminal did, so Face ID is asked once. It checks the server's key the
/// terminal has remembered, comes back by itself after a lost connection and rests while the remote is hidden.
final class PiLink: ObservableObject {
    @Published private(set) var status: PiStatus?
    /// The server answered, but `lb` is not there: the kit is not set up yet
    @Published private(set) var missing = false
    @Published private(set) var connected = false
    @Published var error: String?

    private var connection: SSHConnection?
    private var timer: Timer?
    private var asking = false
    /// Answers lost in a row: two mean the connection is gone even if it did not say so
    private var misses = 0
    /// What to sign in with again after a lost connection; nil after `close()`
    private var again: (host: SSHHost, auth: [SSHConnection.Auth])?
    private var retry: DispatchWorkItem?
    private var retryDelay: TimeInterval = 2
    /// The remote is on screen: the state is read every 3 s, else not at all
    var visible = true {
        didSet { if visible && !oldValue { refresh() } }
    }

    /// `host` is the terminal's, with the server's key it remembered: without one there is nothing to check
    /// the second connection against, so it waits for the terminal's first sign-in.
    func connect(host: SSHHost, auth: [SSHConnection.Auth]) {
        guard connection == nil, host.fingerprint != nil else { return }
        again = (host, auth)
        retry?.cancel()
        let c = SSHConnection()
        connection = c
        c.onOpen = { [weak self, weak c] in
            DispatchQueue.main.async {
                guard let self, self.connection === c else { return }
                self.connected = true
                self.error = nil
                self.misses = 0
                self.retryDelay = 2
                self.refresh()
                self.timer?.invalidate()
                // Agents change state on their own: a quiet look every 3 s while the remote is on screen
                self.timer = Timer.scheduledTimer(withTimeInterval: 3, repeats: true) { [weak self] _ in
                    guard let self, self.visible else { return }
                    self.refresh()
                }
            }
        }
        c.onClose = { [weak self, weak c] why in
            DispatchQueue.main.async {
                guard let self, self.connection === c else { return }
                self.lost(why ?? L("Связь с сервером прервалась, подключаюсь снова…"))
            }
        }
        c.connect(to: host, auth: auth, cols: 80, rows: 24, shell: false)
    }

    func close() {
        again = nil
        retry?.cancel()
        retry = nil
        drop()
    }

    private func drop() {
        timer?.invalidate()
        timer = nil
        connection?.close()
        connection = nil
        connected = false
        asking = false
    }

    /// The connection is gone: say so and sign in again a little later (2, 4, 8 … 30 s)
    private func lost(_ why: String) {
        drop()
        error = why
        guard again != nil else { return }
        let w = DispatchWorkItem { [weak self] in
            guard let self, let a = self.again else { return }
            self.connect(host: a.host, auth: a.auth)
        }
        retry = w
        DispatchQueue.main.asyncAfter(deadline: .now() + retryDelay, execute: w)
        retryDelay = min(retryDelay * 2, 30)
    }

    /// Back from the background: one quick look tells whether the connection survived
    func check() {
        guard connection != nil else {
            if let a = again { connect(host: a.host, auth: a.auth) }
            return
        }
        asking = false
        refresh()
    }

    func refresh() {
        guard !asking, let c = connection else { return }
        asking = true
        c.exec(Self.lb + " status 2>&1", timeout: .seconds(8)) { [weak self] out in
            DispatchQueue.main.async {
                guard let self, self.connection === c else { return }
                self.asking = false
                guard let out else {
                    self.misses += 1
                    if self.misses >= 2 { self.lost(L("Сервер не отвечает, подключаюсь снова…")) }
                    return
                }
                self.misses = 0
                if let s = try? JSONDecoder().decode(PiStatus.self, from: Data(out.utf8)) {
                    self.status = s
                    self.missing = false
                    self.error = nil
                } else if out.contains("No such file") || out.contains("not found") {
                    self.missing = true
                } else {
                    let t = out.trimmingCharacters(in: .whitespacesAndNewlines)
                    self.error = L("lb status ответил не то:") + " " + String(t.prefix(200))
                }
            }
        }
    }

    /// `lb <args>`; the answer comes on the main thread, and the state is read again
    func run(_ args: [String], timeout: TimeAmount = .seconds(10), done: ((String) -> Void)? = nil) {
        guard let c = connection else { done?(L("Нет связи с сервером.")); return }
        c.exec(Self.lb + " " + args.map(Self.quote).joined(separator: " ") + " 2>&1", timeout: timeout) { [weak self] out in
            DispatchQueue.main.async {
                done?(out ?? L("Сервер не ответил."))
                self?.refresh()
            }
        }
    }

    /// Sets up the kit on the server (PiKit.installer), again if it is older than this app's
    func install(done: @escaping (String) -> Void) {
        guard let c = connection else { return done(L("Нет связи с сервером.")) }
        let b64 = Data(PiKit.installer.utf8).base64EncodedString()
        c.exec("f=$(mktemp \"${TMPDIR:-/tmp}/litebro-kit.XXXXXX\") && echo " + b64 + " | base64 -d > \"$f\" && bash \"$f\" 2>&1; rm -f \"$f\"",
               timeout: .seconds(600)) { [weak self] out in
            DispatchQueue.main.async {
                done(out ?? L("Сервер не ответил."))
                self?.refresh()
            }
        }
    }

    var outdated: Bool { (status?.kit ?? PiKit.version) < PiKit.version }

    static let lb = "\"$HOME/.local/bin/lb\""

    /// One shell word, whatever it holds
    static func quote(_ s: String) -> String { "'" + s.replacingOccurrences(of: "'", with: "'\\''") + "'" }

    /// A repository or session name the phone may show and type: letters, digits, «.», «_», «-»
    static func safeName(_ s: String) -> Bool {
        !s.isEmpty && !s.hasPrefix(".") && s.unicodeScalars.allSatisfy { CharacterSet.alphanumerics.contains($0) || "._-".unicodeScalars.contains($0) }
    }
}
