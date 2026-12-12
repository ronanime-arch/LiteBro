import SwiftUI
import UIKit

/// The «Claude» remote (template A, «Графит»): three tabs, each with one job.
/// «Claude» — where to work (repositories in ~/work and their tmux sessions), «Терминал» — the agents
/// of the session on screen, answers to Claude and keys, «Админ Pi» — the machine, services, jobs, secrets.
/// The terminal signs in once; `PiLink` reuses that sign-in for `lb` over exec channels.
/// The connection of a Claude tab: lives as long as the tab, not as long as the tab is on screen
final class ClaudeLink: ObservableObject {
    let term: TerminalSession
    let pi: PiLink
    /// The inner tab on screen: kept here, so coming back to the Claude tab shows the same place
    @Published var tab = ClaudeHub.Tab.claude
    /// An answer of the server worth showing once (an action that did not work)
    @Published var said: String?

    init(host: SSHHost) {
        let t = TerminalSession(host: host)
        // Back into the session the phone used last; without the kit — the old command (tmux «claude» in ~/work)
        t.startCommand = "if [ -x \"$HOME/.local/bin/lb\" ]; then \"$HOME/.local/bin/lb\" attach; else " + SSHHost.claudeCommand + "; fi"
        // The tab has its own row of keys: SwiftTerm's row over the keyboard would repeat it
        t.view.inputAccessoryView = nil
        term = t
        let p = PiLink()
        pi = p
        // Keys after a finger scrolled tmux back: out of its history view first, else they scroll instead of typing
        t.unscroll = { [weak p] go in
            guard let p, let s = p.status?.current?.session else { return go() }
            p.run(["unscroll", s]) { _ in go() }
        }
    }

    /// The second connection, once the terminal is in: the same sign-in and the server key it checked
    func connectPi() {
        guard term.state == .open, let a = term.auth else { return }
        pi.connect(host: term.host, auth: a)
    }

    /// Back on screen or back from the background: both connections are looked at and made again if lost
    func wake() {
        switch term.state {
        case .closed: if !term.reconnect() { term.start() }
        case .open: term.check(); pi.check()
        default: break
        }
        connectPi()
    }

    func close() { term.close(); pi.close() }
}

struct ClaudeHub: View {
    enum Tab: Hashable { case claude, terminal, admin }

    @ObservedObject var link: ClaudeLink
    @ObservedObject var term: TerminalSession
    @ObservedObject var pi: PiLink
    @Binding var sheet: Sheet?
    let back: () -> Void
    let close: () -> Void
    @State private var password = ""
    @State private var save = true

    var body: some View {
        NavigationStack {
            TabView(selection: $link.tab) {
                ClaudeTab(link: link, pi: pi, term: term)
                    .tabItem { Label(L("Claude"), systemImage: "sparkles") }
                    .tag(Tab.claude)
                TerminalTab(pi: pi, term: term, password: $password, save: $save, go: signIn)
                    .tabItem { Label(L("Терминал"), systemImage: "terminal") }
                    .tag(Tab.terminal)
                AdminTab(pi: pi)
                    .tabItem { Label(L("Админ Pi"), systemImage: "server.rack") }
                    .tag(Tab.admin)
            }
            .tint(Color(hex: "#f0a27f"))
            .navigationTitle(title)
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .navigationBarLeading) {
                    Button(action: back) {
                        HStack(spacing: 4) { Image(systemName: "chevron.left"); Text(L("Назад")) }
                    }
                }
                ToolbarItem(placement: .principal) {
                    HStack(spacing: 6) {
                        Circle().fill(linkColor).frame(width: 7, height: 7)
                        Text(verbatim: title).font(.headline).lineLimit(1)
                    }
                    .accessibilityElement(children: .combine)
                    .accessibilityLabel(title + ", " + linkText)
                }
                ToolbarItemGroup(placement: .navigationBarTrailing) {
                    Button { sheet = .tabs } label: { Image(systemName: "square.on.square") }
                        .accessibilityLabel(L("Вкладки"))
                    Menu {
                        Button(role: .destructive, action: close) { Label(L("Закрыть Claude"), systemImage: "xmark") }
                    } label: { Image(systemName: "ellipsis.circle") }
                }
            }
        }
        .preferredColorScheme(.dark)
        .onAppear {
            pi.visible = true
            if term.state == .idle { term.start() } else { link.wake() }
            link.connectPi()
            if term.state == .asking { link.tab = .terminal }
        }
        .onDisappear { pi.visible = false }
        .onChange(of: term.state) { s in
            switch s {
            case .open: link.connectPi()
            // The password form lives on the «Терминал» tab
            case .asking: link.tab = .terminal
            case .closed: term.reconnect()
            default: break
            }
        }
        .onReceive(NotificationCenter.default.publisher(for: UIApplication.didBecomeActiveNotification)) { _ in
            // iOS drops connections of a suspended app: back on screen, look and sign in again if needed
            if pi.visible { link.wake() }
        }
        .alert(L("Сервер ответил"), isPresented: Binding(get: { link.said != nil }, set: { if !$0 { link.said = nil } })) {
            Button(L("Готово")) { link.said = nil }
        } message: { Text(verbatim: link.said ?? "") }
    }

    private var title: String {
        switch link.tab {
        case .claude: return term.host.name
        case .terminal: return pi.status?.current.map { $0.repo ?? $0.session } ?? term.host.name
        case .admin: return pi.status?.machine.host ?? term.host.name
        }
    }

    private var linkColor: Color {
        if term.state == .open && pi.connected { return Look.ok }
        if term.state == .open || term.state == .connecting { return Look.soft }
        return .red
    }

    private var linkText: String {
        if term.state == .open && pi.connected { return L("на связи") }
        if term.state == .open || term.state == .connecting { return L("подключаюсь") }
        return L("нет связи")
    }

    private func signIn() {
        guard !password.isEmpty else { return }
        term.signIn(password: password, save: save)
        password = ""
    }
}

// MARK: - Look

private enum Look {
    static let accent = Color(hex: "#d97757")
    static let soft = Color(hex: "#f0a27f")
    static let ok = Color(hex: "#6fd08c")

    static func state(_ s: String?) -> (String, Color)? {
        switch s {
        case "waiting": return (L("ждёт ответа"), soft)
        case "working": return (L("думает"), ok)
        case "done": return (L("готово"), .secondary)
        default: return nil
        }
    }

    static func ago(_ t: Int?) -> String? {
        guard let t else { return nil }
        let s = max(0, Int(Date().timeIntervalSince1970) - t)
        if s < 90 { return L("только что") }
        if s < 3600 { return String(s / 60) + " " + L("мин назад") }
        if s < 86400 { return String(s / 3600) + " " + L("ч назад") }
        return String(s / 86400) + " " + L("дн назад")
    }
}

/// What is wrong with the link to the server, over any tab
private struct PiBanner: View {
    @ObservedObject var pi: PiLink
    @State private var installing = false
    @State private var output: String?

    var body: some View {
        Group {
            if pi.missing || pi.outdated {
                VStack(alignment: .leading, spacing: 8) {
                    Text(pi.missing ? L("На сервере нет набора LiteBro") : L("Набор LiteBro на сервере устарел"))
                        .font(.headline)
                    Text(L("Он нужен для списка репозиториев, агентов и «Админ Pi»: команда lb, хуки Claude Code, правила, агенты, скиллы и настройки tmux. Ставится в домашнюю папку, повторная установка ничего не ломает."))
                        .font(.footnote).foregroundStyle(.secondary)
                    Button {
                        installing = true
                        pi.install { out in installing = false; output = out }
                    } label: {
                        if installing { ProgressView() } else { Text(L("Настроить сервер")) }
                    }
                    .buttonStyle(.borderedProminent).tint(Look.accent).disabled(installing || !pi.connected)
                }
                .padding(14)
                .frame(maxWidth: .infinity, alignment: .leading)
                .background(Color(white: 0.14), in: RoundedRectangle(cornerRadius: 16))
            } else if let e = pi.error, !pi.connected {
                Text(verbatim: e).font(.footnote).foregroundStyle(Look.soft)
                    .padding(12).frame(maxWidth: .infinity, alignment: .leading)
                    .background(Color(white: 0.14), in: RoundedRectangle(cornerRadius: 16))
            }
        }
        .sheet(item: Binding(get: { output.map { Said(text: $0) } }, set: { output = $0?.text })) { s in
            NavigationStack {
                ScrollView { Text(verbatim: s.text).font(.system(.footnote, design: .monospaced)).padding().textSelection(.enabled) }
                    .navigationTitle(L("Настройка сервера")).navigationBarTitleDisplayMode(.inline)
                    .toolbar { ToolbarItem(placement: .confirmationAction) { Button(L("Готово")) { output = nil } } }
            }
        }
    }
}

private struct Said: Identifiable {
    let text: String
    var id: String { text }
}

// MARK: - «Claude»: where to work

private struct ClaudeTab: View {
    @ObservedObject var link: ClaudeLink
    @ObservedObject var pi: PiLink
    @ObservedObject var term: TerminalSession
    @State private var adding = false
    @State private var address = ""
    @State private var cloning = false

    var body: some View {
        List {
            Section {
                PiBanner(pi: pi).listRowInsets(EdgeInsets()).listRowBackground(Color.clear)
                Button { link.tab = .terminal } label: {
                    VStack(alignment: .leading, spacing: 2) {
                        Text(L("Продолжить")).font(.footnote).opacity(0.85)
                        Text(verbatim: pi.status?.current.map { $0.repo ?? $0.session } ?? L("последнюю беседу"))
                            .font(.title3.weight(.semibold))
                    }
                    .foregroundStyle(.white)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .padding(.vertical, 14).padding(.horizontal, 16)
                    .background(Look.accent, in: RoundedRectangle(cornerRadius: 16))
                }
                .buttonStyle(.plain)
                .listRowInsets(EdgeInsets()).listRowBackground(Color.clear)
            }
            if let repos = pi.status?.repos {
                Section {
                    ForEach(repos.filter { PiLink.safeName($0.name) }) { r in
                        Button { open(r.name, new: false) } label: { RepoRow(repo: r) }
                            .contextMenu {
                                Button { open(r.name, new: false) } label: { Label(L("Продолжить беседу"), systemImage: "arrow.uturn.forward") }
                                Button { open(r.name, new: true) } label: { Label(L("Новая беседа"), systemImage: "plus.bubble") }
                            }
                            .swipeActions {
                                Button { open(r.name, new: true) } label: { Label(L("Новая"), systemImage: "plus.bubble") }.tint(Look.accent)
                            }
                    }
                    Button { address = ""; adding = true } label: {
                        HStack {
                            if cloning { ProgressView() } else { Image(systemName: "plus") }
                            Text(cloning ? L("Скачиваю репозиторий…") : L("Добавить репозиторий"))
                        }
                    }
                    .disabled(cloning)
                } header: {
                    Text(L("Репозитории в ~/work"))
                } footer: {
                    Text(L("У каждого репозитория своя сессия tmux с Claude: она живёт на сервере, пока телефон заблокирован или без сети. Смахните влево или удерживайте — новая беседа."))
                }
            } else if let e = pi.error, pi.connected {
                Section { Text(verbatim: e).font(.footnote).foregroundStyle(Look.soft) }
            } else if pi.connected && !pi.missing {
                Section { HStack { ProgressView(); Text(L("Читаю список…")).foregroundStyle(.secondary) } }
            } else if term.state == .open || term.state == .connecting {
                Section { HStack { ProgressView(); Text(L("Подключаюсь к серверу…")).foregroundStyle(.secondary) } }
            } else {
                Section {
                    Button(L("Войти на сервер")) { link.tab = .terminal; if term.state != .asking { link.wake() } }
                }
            }
        }
        .refreshable { pi.refresh() }
        .alert(L("Добавить репозиторий"), isPresented: $adding) {
            TextField(L("имя, владелец/имя или адрес git"), text: $address)
                .textInputAutocapitalization(.never).autocorrectionDisabled()
            Button(L("Отмена"), role: .cancel) {}
            Button(L("Скачать")) { clone() }
        } message: {
            Text(L("Сервер скачает его в ~/work. Просто имя — у того же владельца на GitHub, что и остальные."))
        }
    }

    /// `lb clone` on the server; a private repo needs the server signed in to GitHub
    private func clone() {
        let a = address.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !a.isEmpty else { return }
        cloning = true
        pi.run(["clone", a], timeout: .seconds(320)) { out in
            cloning = false
            let t = out.trimmingCharacters(in: .whitespacesAndNewlines)
            if t.hasPrefix("cloned") { return }
            if t.hasPrefix("private") {
                link.said = L("Репозиторий закрытый, а сервер не вошёл в GitHub. Во вкладке «Терминал» попросите Claude: «поставь gh и войди в GitHub», затем добавьте снова.")
            } else if t.hasPrefix("exists") {
                link.said = L("Такая папка в ~/work уже есть.")
            } else if t.hasPrefix("owner") {
                link.said = L("Не знаю владельца: напишите владелец/имя.")
            } else {
                link.said = t.isEmpty ? L("Сервер ничего не ответил.") : t
            }
        }
    }

    /// The phone's tmux goes to the repo's session (made if needed); outside tmux the shell attaches to it
    private func open(_ repo: String, new: Bool) {
        guard PiLink.safeName(repo) else { return }
        link.tab = .terminal
        pi.run(["go", repo] + (new ? ["--new"] : [])) { out in
            let t = out.trimmingCharacters(in: .whitespacesAndNewlines)
            if t.hasPrefix("noclient") {
                term.send(PiLink.lb + " attach " + PiLink.quote(repo) + (new ? " --new" : "") + "\r")
            } else if !t.hasPrefix("switched") {
                link.said = t.isEmpty ? L("Сервер ничего не ответил.") : t
            }
        }
    }
}

private struct RepoRow: View {
    let repo: PiStatus.Repo

    var body: some View {
        HStack {
            VStack(alignment: .leading, spacing: 2) {
                Text(verbatim: repo.name).font(.body.weight(.semibold)).foregroundStyle(.primary)
                Text(verbatim: detail).font(.footnote).foregroundStyle(.secondary)
            }
            Spacer()
            if let st = Look.state(repo.state) {
                Text(st.0).font(.footnote.weight(.semibold)).foregroundStyle(st.1)
            } else {
                Image(systemName: "chevron.right").font(.footnote).foregroundStyle(.tertiary)
            }
        }
        .contentShape(Rectangle())
    }

    private var detail: String {
        var p: [String] = []
        if let b = repo.branch, !b.isEmpty { p.append(b + (repo.dirty == true ? " •" : "")) }
        if let n = repo.agents, n > 1 { p.append(String(n) + " " + L("агента")) }
        if let a = Look.ago(repo.activity) { p.append(a) } else if repo.session == nil { p.append(L("нет сессии")) }
        return p.joined(separator: " · ")
    }
}

// MARK: - «Терминал»: agents, answers, keys

private struct TerminalTab: View {
    @ObservedObject var pi: PiLink
    @ObservedObject var term: TerminalSession
    @Binding var password: String
    @Binding var save: Bool
    let go: () -> Void
    /// The question answered (window and the time the hook wrote it): the card hides until a new one comes
    @State private var answered: String?

    var body: some View {
        VStack(spacing: 0) {
            if let cur = pi.status?.current { agents(cur) }
            TerminalCanvas(session: term, password: $password, save: $save, go: go)
            if let w = asking, answered != question(w) { ask(w) }
            keys
        }
        .background(Color(white: 0.07))
    }

    private func question(_ w: PiStatus.Window) -> String { String(w.index) + "@" + String(w.at ?? 0) }

    /// The window on screen waits for a permission
    private var asking: PiStatus.Window? {
        pi.status?.current?.windows.first { $0.active && $0.state == "waiting" && $0.kind == "permission" }
    }

    private func agents(_ cur: PiStatus.Current) -> some View {
        ScrollView(.horizontal, showsIndicators: false) {
            HStack(spacing: 6) {
                ForEach(cur.windows) { w in
                    Button { pi.run(["window", cur.session, String(w.index)]) } label: {
                        HStack(spacing: 4) {
                            Text(verbatim: w.name)
                            switch w.state {
                            case "waiting": Circle().fill(Look.soft).frame(width: 7, height: 7)
                            case "working": Circle().fill(Look.ok).frame(width: 7, height: 7)
                            case "done": Image(systemName: "checkmark").font(.caption2)
                            default: EmptyView()
                            }
                        }
                        .font(.footnote.weight(w.active ? .semibold : .regular))
                        .foregroundStyle(w.state == "waiting" ? Look.soft : (w.active ? .white : .secondary))
                        .padding(.horizontal, 12).padding(.vertical, 8)
                        .background(Color(white: w.active ? 0.2 : 0.12), in: RoundedRectangle(cornerRadius: 12))
                    }
                    .contextMenu {
                        // The last window is the session itself: closing it would end the terminal too
                        if cur.windows.count > 1 {
                            Button(role: .destructive) { pi.run(["close", cur.session, String(w.index)]) } label: {
                                Label(L("Закрыть агента"), systemImage: "xmark")
                            }
                        }
                    }
                }
                Button { pi.run(["agent", cur.session]) } label: {
                    Image(systemName: "plus").font(.footnote.weight(.semibold))
                        .padding(.horizontal, 12).padding(.vertical, 9)
                        .background(Color(white: 0.12), in: RoundedRectangle(cornerRadius: 12))
                }
                .accessibilityLabel(L("Новый агент"))
            }
            .padding(.horizontal, 10).padding(.vertical, 8)
        }
    }

    /// Claude Code's permission menu takes the number of the answer
    private func ask(_ w: PiStatus.Window) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            Text(verbatim: (w.message?.isEmpty == false ? w.message! : L("Claude спрашивает разрешение")))
                .font(.footnote).foregroundStyle(.secondary).lineLimit(2)
            HStack(spacing: 8) {
                answer("1", L("Да"), main: true, w)
                answer("2", L("Всегда"), main: false, w)
                answer("3", L("Нет"), main: false, w)
            }
        }
        .padding(12)
        .background(Color(white: 0.14), in: RoundedRectangle(cornerRadius: 16))
        .padding(.horizontal, 10).padding(.top, 8)
    }

    private func answer(_ key: String, _ title: String, main: Bool, _ w: PiStatus.Window) -> some View {
        Button {
            answered = question(w)
            // Through tmux: out of its history view first, then the key, to the window that asked
            if let s = pi.status?.current?.session {
                pi.run(["key", s, String(w.index), key]) { out in
                    if !out.hasPrefix("ok") { term.send(key) }
                }
            } else {
                term.send(key)
            }
        } label: {
            Text(key + " " + title).font(.body.weight(main ? .semibold : .regular))
                .frame(maxWidth: .infinity, minHeight: 44)
                .background(main ? Look.accent : Color(white: 0.22), in: RoundedRectangle(cornerRadius: 12))
                .foregroundStyle(.white)
        }
    }

    /// One row for Claude Code (SwiftTerm's own row is off: it repeated these keys)
    private var keys: some View {
        HStack(spacing: 4) {
            key("esc", "\u{1b}", accent: true)
            key("⇥", "\t")
            key("⇧⇥", "\u{1b}[Z")
            key("↑", "\u{1b}[A")
            key("↓", "\u{1b}[B")
            key("←", "\u{1b}[D")
            key("→", "\u{1b}[C")
            key("⌃C", "\u{03}")
            key("⏎", "\r")
            Menu {
                Button { if let t = UIPasteboard.general.string { term.paste(t) } } label: {
                    Label(L("Вставить"), systemImage: "doc.on.clipboard")
                }
                Button { term.send("\n") } label: { Label(L("Новая строка (⌃J)"), systemImage: "return") }
                Section {
                    ForEach(["/clear", "/compact", "/resume", "/model", "/cost", "/agents"], id: \.self) { c in
                        Button(c) { term.send(c) }
                    }
                }
            } label: { keyLabel("⋯", accent: false) }
            Button { term.toggleKeyboard() } label: {
                Image(systemName: term.keyboardUp ? "keyboard.chevron.compact.down" : "keyboard")
                    .font(.system(size: 14))
                    .frame(maxWidth: .infinity, minHeight: 40)
                    .background(Color(white: 0.2), in: RoundedRectangle(cornerRadius: 8))
                    .foregroundStyle(.white)
            }
            .accessibilityLabel(term.keyboardUp ? L("Спрятать клавиатуру") : L("Показать клавиатуру"))
        }
        .padding(.horizontal, 6).padding(.vertical, 6)
        .background(Color(white: 0.1))
    }

    private func key(_ title: String, _ bytes: String, accent: Bool = false) -> some View {
        Button { term.send(bytes) } label: { keyLabel(title, accent: accent) }
    }

    private func keyLabel(_ title: String, accent: Bool) -> some View {
        Text(verbatim: title)
            .font(.system(size: 14, design: .monospaced))
            .frame(maxWidth: .infinity, minHeight: 40)
            .background(accent ? Look.accent : Color(white: 0.2), in: RoundedRectangle(cornerRadius: 8))
            .foregroundStyle(.white)
    }
}

// MARK: - «Админ Pi»: the machine

private struct AdminTab: View {
    @ObservedObject var pi: PiLink
    @State private var confirm: Action?
    @State private var output: String?

    enum Action: Identifiable {
        case restart(PiStatus.Service), update, backup, reboot, setup
        var id: String {
            switch self {
            case .restart(let s): return "restart " + s.unit
            case .update: return "update"
            case .backup: return "backup"
            case .reboot: return "reboot"
            case .setup: return "setup"
            }
        }
    }

    var body: some View {
        List {
            Section { PiBanner(pi: pi).listRowInsets(EdgeInsets()).listRowBackground(Color.clear) }
            if let s = pi.status {
                Section {
                    HStack {
                        figure(s.machine.temp.map { String(format: "%.0f°", $0) }, L("процессор"))
                        figure(memory(s.machine), L("память"))
                        figure(s.machine.disk.map { String($0) + " %" }, L("диск"))
                    }
                } footer: {
                    if let u = s.machine.uptime { Text(L("Работает без перезагрузки:") + " " + days(u)) }
                }
                Section(L("Службы")) {
                    if s.services.isEmpty { Text(L("Список пуст: ~/.config/litebro/services")).foregroundStyle(.secondary) }
                    ForEach(s.services) { v in
                        Button { confirm = .restart(v) } label: {
                            HStack {
                                Text(verbatim: v.title).foregroundStyle(.primary)
                                Spacer()
                                Text(v.state == "active" ? L("работает") : L("перезапустить"))
                                    .font(.footnote.weight(.semibold))
                                    .foregroundStyle(v.state == "active" ? Look.ok : Look.soft)
                            }
                        }
                    }
                }
                Section {
                    HStack(spacing: 8) {
                        action(L("Обновить"), "arrow.down.circle") { confirm = .update }
                        action(L("Бэкап"), "externaldrive") { confirm = .backup }
                        action(L("Перезагрузка"), "power") { confirm = .reboot }
                    }
                    .listRowInsets(EdgeInsets()).listRowBackground(Color.clear)
                } footer: {
                    if let j = s.job { Text(job(j)) }
                }
                Section {
                    if s.secrets.isEmpty { Text(L("Пока пусто")).foregroundStyle(.secondary) }
                    ForEach(s.secrets, id: \.self) { n in
                        HStack {
                            Text(verbatim: n).font(.system(.body, design: .monospaced))
                            Spacer()
                            Text(verbatim: "••••••").foregroundStyle(.secondary)
                        }
                    }
                } header: {
                    Text(L("Сейф Claude · ~/.secrets"))
                } footer: {
                    Text(L("Пароли и токены лежат только в этой папке (права 700/600), программам их передаёт with-secret, не показывая. Правила Claude Code запрещают ему читать папку, но это защита от случайности, а не от злого умысла: не кладите сюда то, что нельзя доверить Claude. Значения на телефон не приходят."))
                }
                Section {
                    Text(L("Файлы, приложения, LiteBro, установка сборок — можно."))
                    Text(L("Фото, видео, заметки и аудио — закрыто.")).foregroundStyle(Look.soft)
                } header: {
                    Text(L("iPhone"))
                } footer: {
                    Text(s.iphone == true ? L("Скилл iphone на сервере установлен.") : L("Скилла iphone на сервере нет."))
                }
                Section {
                    Button { confirm = .setup } label: { Label(L("Обновить набор LiteBro на сервере"), systemImage: "wrench.and.screwdriver") }
                } footer: {
                    Text(L("Команда lb, хуки, правила ~/.claude/CLAUDE.md, агенты reviewer, researcher и ios-builder, скилл pi-admin, настройки tmux. Ваши правки агентов сохраняются."))
                }
            } else if pi.connected && !pi.missing {
                Section { HStack { ProgressView(); Text(L("Читаю состояние…")).foregroundStyle(.secondary) } }
            }
        }
        .refreshable { pi.refresh() }
        .confirmationDialog(confirmTitle, isPresented: Binding(get: { confirm != nil }, set: { if !$0 { confirm = nil } }),
                            titleVisibility: .visible, presenting: confirm) { a in
            Button(confirmButton(a), role: role(a)) { perform(a) }
        } message: { a in Text(confirmMessage(a)) }
        .alert(L("Сервер ответил"), isPresented: Binding(get: { output != nil }, set: { if !$0 { output = nil } })) {
            Button(L("Готово")) { output = nil }
        } message: { Text(verbatim: output ?? "") }
    }

    private var confirmTitle: String { L("Точно?") }

    private func role(_ a: Action) -> ButtonRole? {
        if case .reboot = a { return .destructive }
        return nil
    }

    private func confirmButton(_ a: Action) -> String {
        switch a {
        case .restart: return L("Перезапустить")
        case .update: return L("Обновить")
        case .backup: return L("Сделать бэкап")
        case .reboot: return L("Перезагрузить")
        case .setup: return L("Обновить набор")
        }
    }

    private func confirmMessage(_ a: Action) -> String {
        switch a {
        case .restart(let s): return L("Служба") + " " + s.title + " (" + s.unit + ")"
        case .update: return L("Пакеты системы и Claude Code, в фоне. Займёт несколько минут.")
        case .backup: return L("~/work и ~/.claude в ~/backups, хранятся 5 последних.")
        case .reboot: return L("Сервер перезагрузится: терминал и Claude пропадут примерно на минуту, сессии tmux закроются.")
        case .setup: return L("Набор LiteBro ставится заново поверх старого.")
        }
    }

    private func perform(_ a: Action) {
        let show: (String) -> Void = { out in
            let t = out.trimmingCharacters(in: .whitespacesAndNewlines)
            if !t.isEmpty && t != "started" && t != "active" { output = t }
        }
        switch a {
        case .restart(let s): pi.run(["restart", s.unit], done: show)
        case .update: pi.run(["job", "update"], done: show)
        case .backup: pi.run(["job", "backup"], done: show)
        case .reboot: pi.run(["reboot"])
        case .setup: pi.install { output = $0.split(separator: "\n").suffix(6).joined(separator: "\n") }
        }
    }

    private func figure(_ value: String?, _ label: String) -> some View {
        VStack(alignment: .leading, spacing: 2) {
            Text(verbatim: value ?? "—").font(.title2.weight(.semibold))
            Text(label).font(.footnote).foregroundStyle(.secondary)
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }

    private func action(_ title: String, _ icon: String, _ go: @escaping () -> Void) -> some View {
        Button(action: go) {
            VStack(spacing: 6) {
                Image(systemName: icon)
                Text(title).font(.footnote)
            }
            .frame(maxWidth: .infinity, minHeight: 64)
            .background(Color(white: 0.16), in: RoundedRectangle(cornerRadius: 14))
            .foregroundStyle(.white)
        }
        .buttonStyle(.plain)
    }

    private func memory(_ m: PiStatus.Machine) -> String? {
        guard let u = m.memUsed, let t = m.memTotal, t > 0 else { return nil }
        return String(format: "%.1f/%.0f", Double(u) / 1024, Double(t) / 1024) + " " + L("ГБ")
    }

    private func days(_ s: Int) -> String {
        s >= 86400 ? String(s / 86400) + " " + L("дн") : String(s / 3600) + " " + L("ч")
    }

    private func job(_ j: PiStatus.Job) -> String {
        let name = j.name == "update" ? L("Обновление") : L("Бэкап")
        let state = j.state == "running" ? L("идёт") : j.state == "done" ? L("готово") : L("не удалось, журнал: ~/.cache/litebro/job.log")
        return name + ": " + state + (Look.ago(j.at).map { " · " + $0 } ?? "")
    }
}
