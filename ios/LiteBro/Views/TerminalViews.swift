import SwiftTerm
import SwiftUI
import UIKit

/// The computers for the terminal, and the terminal itself
struct TerminalHome: View {
    @Environment(\.dismiss) private var dismiss
    @ObservedObject private var store = SSHStore.shared
    @State var path: [UUID]
    @State private var editing: SSHHost?
    @StateObject private var finder = PCFinder()

    var body: some View {
        NavigationStack(path: $path) {
            List {
                nearby
                Section {
                    ForEach(store.hosts) { h in
                        NavigationLink(value: h.id) {
                            VStack(alignment: .leading, spacing: 2) {
                                Text(verbatim: h.name)
                                Text(verbatim: h.user + "@" + h.host + (h.port == 22 ? "" : ":\(h.port)"))
                                    .font(.footnote).foregroundStyle(.secondary)
                            }
                        }
                        .swipeActions {
                            Button(role: .destructive) { store.remove(h) } label: { Label(L("Удалить"), systemImage: "trash") }
                            Button { editing = h } label: { Label(L("Изменить"), systemImage: "pencil") }
                        }
                    }
                    Button { editing = SSHHost(name: "", host: "", user: "") } label: {
                        Label(L("Добавить компьютер"), systemImage: "plus")
                    }
                } footer: {
                    Text(L("Компьютер с LiteBro в той же Wi-Fi появляется выше сам: «Подключить» и «Да» на компьютере. Иначе — QR-код: на компьютере в LiteBro стартовая страница → «С телефона» → «Терминал»."))
                }
            }
            .onAppear { finder.search() }
            .refreshable { finder.search() }
            .navigationTitle(L("Терминал ПК"))
            .navigationBarTitleDisplayMode(.inline)
            .toolbar { ToolbarItem(placement: .confirmationAction) { Button(L("Готово")) { dismiss() } } }
            .navigationDestination(for: UUID.self) { id in
                if let h = store.hosts.first(where: { $0.id == id }) { TerminalScreen(host: h) }
            }
            .sheet(item: $editing) { h in HostEditor(host: h) }
        }
    }
}

extension TerminalHome {
    /// LiteBro on the computers of this Wi-Fi, not added yet (or added again with this iPhone's key)
    @ViewBuilder private var nearby: some View {
        let added = Set(store.hosts.filter(\.useKey).map { $0.host + "|" + $0.user })
        let list = finder.found.filter { !added.contains($0.id) || finder.pairing[$0.id] != nil }
        Section {
            ForEach(list) { f in
                HStack {
                    VStack(alignment: .leading, spacing: 2) {
                        Text(verbatim: f.name)
                        Text(verbatim: f.user + "@" + f.ip).font(.footnote).foregroundStyle(.secondary)
                        switch finder.pairing[f.id] {
                        case .asking(let code):
                            Text(L("Нажмите «Да» на компьютере. Код там:") + " " + code)
                                .font(.footnote).foregroundStyle(.orange)
                        case .failed(let why):
                            Text(verbatim: why).font(.footnote).foregroundStyle(.red)
                        default:
                            EmptyView()
                        }
                    }
                    Spacer()
                    switch finder.pairing[f.id] {
                    case .asking:
                        ProgressView()
                    case .done(let h):
                        Button(L("Открыть")) { finder.pairing[f.id] = nil; path = [h.id] }.buttonStyle(.borderedProminent)
                    default:
                        Button(L("Подключить")) { finder.pair(f) }.buttonStyle(.borderedProminent)
                    }
                }
            }
            if list.isEmpty {
                HStack {
                    Text(finder.searching ? L("Ищу компьютеры с LiteBro…") : L("В этой сети компьютеров с LiteBro не видно."))
                        .foregroundStyle(.secondary)
                    Spacer()
                    if finder.searching { ProgressView() } else { Button(L("Искать снова")) { finder.search() } }
                }
            }
        } header: {
            Text(L("В этой сети"))
        }
    }
}

private struct HostEditor: View {
    @Environment(\.dismiss) private var dismiss
    @ObservedObject private var store = SSHStore.shared
    @State var host: SSHHost
    @State private var port = ""

    var body: some View {
        NavigationStack {
            Form {
                TextField(L("Название"), text: $host.name)
                TextField(L("Адрес, например 192.168.1.5"), text: $host.host)
                    .keyboardType(.URL).textInputAutocapitalization(.never).autocorrectionDisabled()
                TextField(L("Порт"), text: $port).keyboardType(.numberPad)
                TextField(host.server ? L("Пользователь") : L("Пользователь Windows"), text: $host.user)
                    .textInputAutocapitalization(.never).autocorrectionDisabled()
                Section {
                    Toggle(L("Сервер Linux или macOS"), isOn: $host.server)
                    TextField(L("Команда при входе"), text: Binding(get: { host.startCommand ?? "" },
                                                                   set: { host.startCommand = $0.isEmpty ? nil : $0 }),
                              axis: .vertical)
                        .font(.system(.footnote, design: .monospaced))
                        .textInputAutocapitalization(.never).autocorrectionDisabled()
                    Toggle(L("Кнопка «Claude» на главной"), isOn: $host.claudeTile)
                        .onChange(of: host.claudeTile) { on in
                            if on && (host.startCommand ?? "").isEmpty && host.server { host.startCommand = SSHHost.claudeCommand }
                        }
                } footer: {
                    Text(L("Команда при входе набирается сама после каждого подключения. Для Claude Code на сервере: запуск в tmux — сеанс не прерывается, когда телефон блокируется или пропадает сеть, следующий вход возвращает в него."))
                }
                if let fp = host.fingerprint {
                    Section {
                        Text(verbatim: fp).font(.system(.caption, design: .monospaced)).textSelection(.enabled)
                        Button(L("Забыть ключ компьютера"), role: .destructive) { host.fingerprint = nil }
                    } header: {
                        Text(L("Ключ компьютера"))
                    }
                }
                if store.hasPassword(host) {
                    Button(L("Удалить сохранённый пароль"), role: .destructive) { store.deletePassword(host) }
                }
            }
            .navigationTitle(host.name.isEmpty ? L("Компьютер") : host.name)
            .navigationBarTitleDisplayMode(.inline)
            .onAppear { port = String(host.port) }
            .toolbar {
                ToolbarItem(placement: .cancellationAction) { Button(L("Отмена")) { dismiss() } }
                ToolbarItem(placement: .confirmationAction) {
                    Button(L("Сохранить")) {
                        host.port = Int(port) ?? 22
                        host.host = host.host.trimmingCharacters(in: .whitespaces)
                        if host.name.isEmpty { host.name = host.host }
                        store.upsert(host)
                        dismiss()
                    }
                    .disabled(host.host.trimmingCharacters(in: .whitespaces).isEmpty || host.user.isEmpty)
                }
            }
        }
    }
}

/// One terminal: signs in (key or password behind Face ID, or the password typed) and shows the shell
final class TerminalSession: NSObject, ObservableObject, TerminalViewDelegate {
    enum State: Equatable { case idle, asking, connecting, open, closed(String?) }

    @Published var state = State.idle
    @Published var note: String?
    /// The keyboard is up for this terminal
    @Published private(set) var keyboardUp = false
    let view: LiteTerminalView
    /// Face ID is being asked: a second start (onAppear runs twice in a sheet) would ask again
    private var unlocking = false
    private var keyboardWatch: [NSObjectProtocol] = []
    private var connection: SSHConnection?
    private(set) var host: SSHHost
    private var usedPassword: String?
    /// How it signed in: the «Claude» remote opens its second connection (for `lb`) the same way, without a second Face ID
    private(set) var auth: [SSHConnection.Auth]?
    /// Typed after the sign-in instead of the host's own command (the «Claude» remote: `lb attach`)
    var startCommand: String?
    /// The «Claude» remote: takes tmux out of its history view (where keys scroll and never reach Claude),
    /// then calls back. Keys typed meanwhile wait in `pending` and go in order.
    var unscroll: ((@escaping () -> Void) -> Void)?
    private var pending: [UInt8]?
    /// The shell was open: a connection lost after that comes back once by itself, without Face ID
    private var wasOpen = false
    private var openedOnce = false

    init(host: SSHHost) {
        self.host = host
        view = LiteTerminalView(frame: CGRect(x: 0, y: 0, width: 320, height: 480),
                                font: UIFont.monospacedSystemFont(ofSize: 12, weight: .regular))
        super.init()
        view.terminalDelegate = self
        let nc = NotificationCenter.default
        keyboardWatch = [
            nc.addObserver(forName: UIResponder.keyboardDidShowNotification, object: nil, queue: .main) { [weak self] _ in
                guard let self else { return }
                self.keyboardUp = self.view.isFirstResponder
            },
            nc.addObserver(forName: UIResponder.keyboardDidHideNotification, object: nil, queue: .main) { [weak self] _ in
                self?.keyboardUp = false
            },
        ]
        view.nativeBackgroundColor = UIColor(white: 0.07, alpha: 1)
        view.nativeForegroundColor = UIColor(white: 0.92, alpha: 1)
    }

    /// Key first if this computer has it, then the saved password; else the password is asked
    func start() {
        guard state != .connecting && state != .open && !unlocking else { return }
        let store = SSHStore.shared
        if host.useKey && store.hasKey {
            unlocking = true
            store.key { [weak self] k in
                guard let self else { return }
                self.unlocking = false
                guard let k else { return self.state = .closed(L("Вход отменён.")) }
                self.connect([.key(k)])
            }
        } else if store.hasPassword(host) {
            unlocking = true
            store.password(host) { [weak self] p in
                guard let self else { return }
                self.unlocking = false
                guard let p else { return self.state = .asking }
                self.usedPassword = p
                self.connect([.password(p)])
            }
        } else {
            state = .asking
        }
    }

    func signIn(password: String, save: Bool) {
        usedPassword = password
        if save { SSHStore.shared.savePassword(password, for: host) }
        connect([.password(password)])
    }

    private func connect(_ auth: [SSHConnection.Auth]) {
        state = .connecting
        self.auth = auth
        let c = SSHConnection()
        connection = c
        // Bytes come on the NIO thread; SwiftTerm touches UIKit, so it is fed on the main thread (in order)
        c.onData = { [weak self] bytes in
            DispatchQueue.main.async { self?.view.feed(byteArray: bytes) }
        }
        c.onOpen = { [weak self, weak c] in
            DispatchQueue.main.async {
                guard let self, self.connection === c else { return }
                self.state = .open
                self.wasOpen = true
                // The keyboard comes up at the first sign-in only, not at every reconnect
                if !self.openedOnce { _ = self.view.becomeFirstResponder() }
                self.openedOnce = true
                if let cmd = (self.startCommand ?? self.host.startCommand)?.trimmingCharacters(in: .whitespacesAndNewlines), !cmd.isEmpty {
                    self.send(cmd + "\r")
                }
            }
        }
        c.onNewHostKey = { [weak self] fp in
            DispatchQueue.main.async {
                guard let self else { return }
                self.host.fingerprint = fp
                SSHStore.shared.upsert(self.host)
                self.note = L("Ключ компьютера запомнен:") + " " + fp
            }
        }
        c.onClose = { [weak self, weak c] why in
            DispatchQueue.main.async {
                guard let self, self.connection === c else { return }
                self.connection = nil
                // A wrong saved password: ask for it again
                if why != nil, self.state == .connecting, self.usedPassword != nil, !self.host.useKey {
                    self.note = why
                    self.state = .asking
                } else {
                    self.state = .closed(why)
                }
            }
        }
        let t = view.getTerminal()
        c.connect(to: host, auth: auth, cols: t.cols, rows: t.rows)
    }

    func close() {
        wasOpen = false
        connection?.close()
        connection = nil
        if state != .idle { state = .closed(nil) }
    }

    /// After a lost connection: signs in again with what worked, once, without asking. False — nothing to do.
    @discardableResult
    func reconnect() -> Bool {
        guard case .closed = state, wasOpen, let a = auth else { return false }
        wasOpen = false
        note = L("Связь прервалась, подключаюсь снова…")
        connect(a)
        return true
    }

    /// Back from the background: iOS may have dropped the connection without a word. A quick command tells;
    /// no answer in 4 s — the connection is closed and made again.
    func check() {
        guard state == .open, let c = connection else { return }
        c.exec("true", timeout: .seconds(4)) { [weak self] out in
            DispatchQueue.main.async {
                guard let self, out == nil, self.connection === c else { return }
                c.close()
                self.connection = nil
                self.state = .closed(nil)
                self.reconnect()
            }
        }
    }

    /// This iPhone's key into the computer's list (the administrators' one for an administrator, as OpenSSH of Windows reads it)
    func installKey() {
        guard let c = connection else { return }
        note = L("Добавляю ключ на компьютер…")
        let store = SSHStore.shared
        let finish: (String?) -> Void = { [weak self] line in
            guard let self else { return }
            guard let line else { return self.note = nil }
            if self.host.server {
                // Linux and macOS: the user's own list, as OpenSSH reads it
                let sh = "umask 077; mkdir -p ~/.ssh && touch ~/.ssh/authorized_keys && (grep -qxF '\(line)' ~/.ssh/authorized_keys || echo '\(line)' >> ~/.ssh/authorized_keys) && echo litebro-key-ok"
                return c.exec(sh) { out in
                    DispatchQueue.main.async { self.keyInstalled(out?.contains("litebro-key-ok") == true) }
                }
            }
            let script = """
            $k = '\(line)'
            $admin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
            if ($admin) { $f = Join-Path $env:ProgramData 'ssh\\administrators_authorized_keys' } else { $d = Join-Path $env:USERPROFILE '.ssh'; New-Item -ItemType Directory -Force $d | Out-Null; $f = Join-Path $d 'authorized_keys' }
            if (-not (Test-Path $f) -or -not (Select-String -Path $f -SimpleMatch $k -Quiet)) { Add-Content -Path $f -Value $k -Encoding ascii }
            if ($admin) { icacls $f /inheritance:r /grant '*S-1-5-32-544:F' /grant '*S-1-5-18:F' | Out-Null }
            'litebro-key-ok'
            """
            let encoded = Data(script.utf16.flatMap { [UInt8($0 & 0xff), UInt8($0 >> 8)] }).base64EncodedString()
            c.exec("powershell -NoProfile -NonInteractive -EncodedCommand " + encoded) { out in
                DispatchQueue.main.async { self.keyInstalled(out?.contains("litebro-key-ok") == true) }
            }
        }
        if store.hasKey {
            store.key { k in finish(k.map { SSHStore.publicLine($0) }) }
        } else {
            finish(SSHStore.publicLine(store.makeKey()))
        }
    }

    private func keyInstalled(_ ok: Bool) {
        if ok {
            host.useKey = true
            SSHStore.shared.upsert(host)
            note = L("Готово: дальше вход по ключу с Face ID. Сохранённый пароль можно удалить в настройках компьютера.")
        } else {
            note = L("Не удалось добавить ключ на компьютер.")
        }
    }

    func send(_ text: String) { type(Array(text.utf8)) }

    /// Keys to the shell; out of tmux's history view first when a finger scrolled it
    func type(_ bytes: [UInt8]) {
        if pending != nil { pending! += bytes; return }
        guard view.inHistory, let u = unscroll else { connection?.send(bytes); return }
        view.inHistory = false
        pending = bytes
        u { [weak self] in
            guard let self else { return }
            let b = self.pending ?? []
            self.pending = nil
            self.connection?.send(b)
        }
    }

    /// A paste as one piece: in bracketed paste mode (Claude Code, shells) newlines inside do not send it early
    func paste(_ text: String) {
        let t = text.replacingOccurrences(of: "\r\n", with: "\n")
        if view.getTerminal().bracketedPasteMode {
            // The end marker inside the text would end the paste early and run the rest
            send("\u{1b}[200~" + t.replacingOccurrences(of: "\u{1b}[201~", with: "") + "\u{1b}[201~")
        } else {
            send(t)
        }
    }

    /// SwiftTerm's own keyboard button swaps keyboards; this one puts the keyboard away (and back)
    func toggleKeyboard() {
        if view.isFirstResponder { _ = view.resignFirstResponder() } else { _ = view.becomeFirstResponder() }
    }

    // MARK: TerminalViewDelegate

    func sizeChanged(source: SwiftTerm.TerminalView, newCols: Int, newRows: Int) {
        connection?.resize(cols: newCols, rows: newRows)
    }
    func setTerminalTitle(source: SwiftTerm.TerminalView, title: String) {}
    func hostCurrentDirectoryUpdate(source: SwiftTerm.TerminalView, directory: String?) {}
    func send(source: SwiftTerm.TerminalView, data: ArraySlice<UInt8>) { type(Array(data)) }
    func scrolled(source: SwiftTerm.TerminalView, position: Double) {}
    func requestOpenLink(source: SwiftTerm.TerminalView, link: String, params: [String: String]) {
        if let u = URL(string: link) { UIApplication.shared.open(u) }
    }
    func bell(source: SwiftTerm.TerminalView) {}
    func clipboardCopy(source: SwiftTerm.TerminalView, content: Data) {
        UIPasteboard.general.string = String(decoding: content, as: UTF8.self)
    }
    /// A program on the server never reads the phone's clipboard (passwords live there): pasting is the person's act
    func clipboardRead(source: SwiftTerm.TerminalView) -> Data? { nil }
    func iTermContent(source: SwiftTerm.TerminalView, content: ArraySlice<UInt8>) {}
    func rangeChanged(source: SwiftTerm.TerminalView, startY: Int, endY: Int) {}
}

/// SwiftTerm's view that scrolls a full-screen program by finger. When the program asked for the mouse
/// (tmux with `mouse on`, Claude Code), SwiftTerm turns a drag into a held mouse button — tmux selects text
/// and nothing scrolls. A vertical drag is sent as the mouse wheel instead, a line per text row moved;
/// without the mouse mode SwiftTerm scrolls its own history as before.
final class LiteTerminalView: SwiftTerm.TerminalView {
    private var wheel: UIPanGestureRecognizer?
    private var wheelRest: CGFloat = 0
    /// A wheel step up was sent: tmux may be in its history view now (`TerminalSession.type` takes it out)
    var inHistory = false
    /// Text rows a finger moves for one wheel step; tmux of the kit scrolls 3 lines a step
    static let rowsPerStep: CGFloat = 3

    override init(frame: CGRect, font: UIFont?) {
        super.init(frame: frame, font: font)
        let g = UIPanGestureRecognizer(target: self, action: #selector(wheelPan(_:)))
        g.maximumNumberOfTouches = 1
        wheel = g
        super.addGestureRecognizer(g)
        for other in gestureRecognizers ?? [] where other !== g && other is UIPanGestureRecognizer { other.require(toFail: g) }
    }

    required init?(coder: NSCoder) { fatalError("not used") }

    /// SwiftTerm adds its drag recognizers when the program turns the mouse on: they wait for the wheel
    override func addGestureRecognizer(_ g: UIGestureRecognizer) {
        super.addGestureRecognizer(g)
        if let w = wheel, g !== w, g is UIPanGestureRecognizer { g.require(toFail: w) }
    }

    override func gestureRecognizerShouldBegin(_ g: UIGestureRecognizer) -> Bool {
        guard g === wheel, let p = g as? UIPanGestureRecognizer else { return super.gestureRecognizerShouldBegin(g) }
        guard getTerminal().mouseMode != .off else { return false }
        let v = p.velocity(in: self)
        return abs(v.y) > abs(v.x)
    }

    @objc private func wheelPan(_ g: UIPanGestureRecognizer) {
        let t = getTerminal()
        let rowHeight = max(bounds.height / CGFloat(max(t.rows, 1)), 8)
        let step = rowHeight * Self.rowsPerStep
        switch g.state {
        case .began:
            wheelRest = 0
        case .changed:
            wheelRest += g.translation(in: self).y
            g.setTranslation(.zero, in: self)
            let p = g.location(in: self)
            let col = min(max(Int(p.x / max(bounds.width / CGFloat(max(t.cols, 1)), 1)), 0), t.cols - 1)
            let row = min(max(Int((p.y - contentOffset.y) / rowHeight), 0), t.rows - 1)
            while abs(wheelRest) >= step {
                // Finger down shows what was above: wheel up (button 4), as a page under the finger
                let up = wheelRest > 0
                if up { inHistory = true }
                t.sendEvent(buttonFlags: t.encodeButton(button: up ? 4 : 5, release: false, shift: false, meta: false, control: false),
                            x: col, y: row)
                wheelRest += up ? -step : step
            }
        default:
            wheelRest = 0
        }
    }
}

private struct TerminalHost: UIViewRepresentable {
    let view: LiteTerminalView
    func makeUIView(context: Context) -> LiteTerminalView { view }
    func updateUIView(_ v: LiteTerminalView, context: Context) {}
}

/// The terminal itself, with the sign-in form and the connection's state over it
struct TerminalCanvas: View {
    @ObservedObject var session: TerminalSession
    @Binding var password: String
    @Binding var save: Bool
    let go: () -> Void

    var body: some View {
        VStack(spacing: 0) {
            if let n = session.note {
                Text(verbatim: n)
                    .font(.footnote)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .padding(8)
                    .background(.thinMaterial)
                    .onTapGesture { session.note = nil }
            }
            ZStack {
                TerminalHost(view: session.view)
                switch session.state {
                case .asking:
                    Form {
                        Section {
                            SecureField(session.host.server ? L("Пароль") : L("Пароль Windows"), text: $password)
                                .textContentType(.password)
                                .onSubmit(go)
                            Toggle(L("Сохранить пароль (Face ID)"), isOn: $save)
                            Button(L("Войти"), action: go).disabled(password.isEmpty)
                        } header: {
                            Text(verbatim: session.host.user + "@" + session.host.host)
                        } footer: {
                            Text(session.host.server ? L("Пароль пользователя на сервере. После входа: меню «…» → «Входить по ключу с Face ID», и пароль больше не нужен.")
                                 : L("Пароль от учётной записи Windows, не ПИН-код. Если вы входите в Windows через учётную запись Microsoft, это её пароль."))
                        }
                    }
                case .connecting, .idle:
                    ProgressView(L("Подключаюсь…")).padding().background(.thinMaterial, in: RoundedRectangle(cornerRadius: 12))
                case .closed(let why):
                    VStack(spacing: 12) {
                        Text(why ?? L("Сеанс завершён.")).multilineTextAlignment(.center)
                        Button(L("Подключиться снова")) { session.start() }.buttonStyle(.borderedProminent)
                    }
                    .padding()
                    .background(.thinMaterial, in: RoundedRectangle(cornerRadius: 12))
                    .padding()
                case .open:
                    EmptyView()
                }
            }
        }
    }
}

struct TerminalScreen: View {
    @StateObject private var session: TerminalSession
    @State private var password = ""
    @State private var save = true

    init(host: SSHHost) {
        _session = StateObject(wrappedValue: TerminalSession(host: host))
    }

    var body: some View {
        TerminalCanvas(session: session, password: $password, save: $save, go: go)
        .background(Color(white: 0.07))
        .navigationTitle(session.host.name)
        .navigationBarTitleDisplayMode(.inline)
        .toolbar {
            ToolbarItem(placement: .primaryAction) {
                Menu {
                    if session.state == .open {
                        Button { session.send("claude\r") } label: { Label(L("Запустить Claude Code"), systemImage: "sparkles") }
                        if session.host.server {
                            Button { session.send(ClaudeServer.setupLine) } label: {
                                Label(L("Установить Claude Code на сервер"), systemImage: "arrow.down.circle")
                            }
                        }
                        if !session.host.useKey {
                            Button { session.installKey() } label: { Label(L("Входить по ключу с Face ID"), systemImage: "key") }
                        }
                        Button { if let t = UIPasteboard.general.string { session.paste(t) } } label: {
                            Label(L("Вставить"), systemImage: "doc.on.clipboard")
                        }
                    }
                    Button(role: .destructive) { session.close() } label: { Label(L("Отключиться"), systemImage: "xmark") }
                } label: {
                    Image(systemName: "ellipsis.circle")
                }
            }
        }
        .onAppear { session.start() }
        .onDisappear { session.close() }
    }

    private func go() {
        guard !password.isEmpty else { return }
        session.signIn(password: password, save: save)
        password = ""
    }
}
