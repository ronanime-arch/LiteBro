import Foundation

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
/// It signs in the same way the terminal did, so Face ID is asked once.
final class PiLink: ObservableObject {
    @Published private(set) var status: PiStatus?
    /// The server answered, but `lb` is not there: the kit is not set up yet
    @Published private(set) var missing = false
    @Published private(set) var connected = false
    @Published var error: String?
    /// The answer of the last action, shown once
    @Published var said: String?

    let host: SSHHost
    private var connection: SSHConnection?
    private var timer: Timer?
    private var asking = false

    init(host: SSHHost) { self.host = host }

    func connect(auth: [SSHConnection.Auth]) {
        guard connection == nil else { return }
        let c = SSHConnection()
        connection = c
        c.onOpen = { [weak self] in
            DispatchQueue.main.async {
                guard let self else { return }
                self.connected = true
                self.error = nil
                self.refresh()
                self.timer?.invalidate()
                // Agents change state on their own: a quiet look every 3 s while the remote is open
                self.timer = Timer.scheduledTimer(withTimeInterval: 3, repeats: true) { [weak self] _ in self?.refresh() }
            }
        }
        c.onClose = { [weak self] why in
            DispatchQueue.main.async {
                guard let self else { return }
                self.connected = false
                self.connection = nil
                self.timer?.invalidate()
                if let why { self.error = why }
            }
        }
        c.connect(to: host, auth: auth, cols: 80, rows: 24, shell: false)
    }

    func close() {
        timer?.invalidate()
        timer = nil
        connection?.close()
        connection = nil
        connected = false
    }

    func refresh() {
        guard !asking, let c = connection else { return }
        asking = true
        c.exec(Self.lb + " status 2>&1") { [weak self] out in
            DispatchQueue.main.async {
                guard let self else { return }
                self.asking = false
                guard let out else { return }
                if let s = try? JSONDecoder().decode(PiStatus.self, from: Data(out.utf8)) {
                    self.status = s
                    self.missing = false
                } else if out.contains("No such file") || out.contains("not found") {
                    self.missing = true
                }
            }
        }
    }

    /// `lb <args>`; the answer comes on the main thread, and the state is read again
    func run(_ args: [String], done: ((String) -> Void)? = nil) {
        guard let c = connection else { return }
        c.exec(Self.lb + " " + args.map(Self.quote).joined(separator: " ") + " 2>&1") { [weak self] out in
            DispatchQueue.main.async {
                done?(out ?? "")
                self?.refresh()
            }
        }
    }

    /// Sets up the kit on the server (PiKit.installer), again if it is older than this app's
    func install(done: @escaping (String) -> Void) {
        guard let c = connection else { return }
        let b64 = Data(PiKit.installer.utf8).base64EncodedString()
        let f = "\"${TMPDIR:-/tmp}/litebro-kit.sh\""
        c.exec("echo " + b64 + " | base64 -d > " + f + " && bash " + f + " 2>&1; rm -f " + f) { [weak self] out in
            DispatchQueue.main.async {
                done(out ?? "")
                self?.refresh()
            }
        }
    }

    var outdated: Bool { (status?.kit ?? PiKit.version) < PiKit.version }

    static let lb = "\"$HOME/.local/bin/lb\""

    /// One shell word, whatever it holds
    static func quote(_ s: String) -> String { "'" + s.replacingOccurrences(of: "'", with: "'\\''") + "'" }
}
