import SwiftUI

/// «Claude» on the start page: Claude Code in the terminal without the computer. It runs on the person's own
/// server in the internet (a small Linux VPS), LiteBro signs in over SSH and types `SSHHost.claudeCommand`,
/// which attaches to the same tmux session every time.
enum ClaudeServer {
    /// Typed into the server's shell from the terminal's menu: tmux, git, swap on a small server, Claude Code
    /// (the official installer), PATH and a tmux that scrolls with the finger. Sent as base64, so no quoting
    /// can break it; sudo asks for the password in the terminal itself.
    static let setup = #"""
    set -e
    echo "== LiteBro: Claude Code on this server =="
    if command -v apt-get >/dev/null; then
      sudo apt-get update -qq
      sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -qq tmux git curl ca-certificates
    elif command -v dnf >/dev/null; then
      sudo dnf install -y -q tmux git curl
    elif command -v brew >/dev/null; then
      brew install tmux git
    fi
    if [ "$(uname)" = Linux ] && [ "$(awk '/MemTotal/{print $2}' /proc/meminfo)" -lt 1900000 ] && [ -z "$(swapon --show 2>/dev/null)" ]; then
      echo "Small server: adding 2 GB of swap"
      sudo fallocate -l 2G /swapfile && sudo chmod 600 /swapfile && sudo mkswap /swapfile >/dev/null && sudo swapon /swapfile
      echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab >/dev/null
    fi
    export PATH="$HOME/.local/bin:$PATH"
    command -v claude >/dev/null || curl -fsSL https://claude.ai/install.sh | bash
    grep -q '.local/bin' ~/.bashrc 2>/dev/null || echo 'export PATH="$HOME/.local/bin:$PATH"' >> ~/.bashrc
    [ -f ~/.tmux.conf ] || printf 'set -g mouse on\nset -g history-limit 50000\nset -g default-terminal "xterm-256color"\n' > ~/.tmux.conf
    mkdir -p ~/work
    echo
    echo "Done. Sign in to Claude once, one of two ways:"
    echo "  1) run: claude   and open the link it shows (in LiteBro), paste the code back"
    echo "  2) on the PC while it is on: claude setup-token   then here:"
    echo "     echo 'export CLAUDE_CODE_OAUTH_TOKEN=<token>' >> ~/.bashrc"
    echo "Then disconnect and connect again: LiteBro starts Claude in tmux (folder ~/work)."
    """#

    /// What the shell gets: the script decoded and run by bash, in one line
    static var setupLine: String {
        "echo " + Data(setup.utf8).base64EncodedString() + " | base64 -d > /tmp/litebro-claude.sh && bash /tmp/litebro-claude.sh\r"
    }
}

/// The «Claude» button: the server's terminal, or the form that adds the server the first time
struct ClaudeButton: View {
    @EnvironmentObject var browser: Browser
    @ObservedObject private var store = SSHStore.shared
    @State private var adding: SSHHost?

    var body: some View {
        let hosts = store.hosts.filter(\.claudeTile)
        Group {
            if hosts.count > 1 {
                Menu {
                    ForEach(hosts) { h in Button(h.name) { browser.openTerminal(at: h.id) } }
                    Button { adding = Self.blank } label: { Label(L("Добавить сервер"), systemImage: "plus") }
                } label: { label }
            } else {
                Button {
                    if let h = hosts.first { browser.openTerminal(at: h.id) } else { adding = Self.blank }
                } label: { label }
            }
        }
        .sheet(item: $adding) { h in ClaudeSetup(host: h) }
    }

    private static var blank: SSHHost {
        var h = SSHHost(name: "Claude", host: "", user: "")
        h.server = true
        h.claudeTile = true
        h.startCommand = SSHHost.claudeCommand
        h.useKey = true
        return h
    }

    private var label: some View {
        Label(L("Claude"), systemImage: "sparkles")
            .padding(.horizontal, 16).padding(.vertical, 10)
            .background(Capsule().fill(Color(hex: "#d97757").opacity(0.3)))
    }
}

/// The first time: where Claude Code will run, and how to make the server
private struct ClaudeSetup: View {
    @Environment(\.dismiss) private var dismiss
    @EnvironmentObject var browser: Browser
    @State var host: SSHHost
    @State private var port = "22"
    @State private var keyLine: String?

    var body: some View {
        NavigationStack {
            Form {
                Section {
                    Text(L("Claude Code работает на вашем сервере в интернете, поэтому компьютер может быть выключен. LiteBro входит на сервер по SSH и сам запускает Claude; сеанс живёт на сервере и после того, как телефон заблокирован."))
                        .font(.footnote)
                }
                Section {
                    TextField(L("Адрес сервера, например 203.0.113.5"), text: $host.host)
                        .keyboardType(.URL).textInputAutocapitalization(.never).autocorrectionDisabled()
                    TextField(L("Порт"), text: $port).keyboardType(.numberPad)
                    TextField(L("Пользователь, например ubuntu или root"), text: $host.user)
                        .textInputAutocapitalization(.never).autocorrectionDisabled()
                    Toggle(L("Входить по ключу телефона"), isOn: $host.useKey)
                } header: {
                    Text(L("Сервер"))
                }
                Section {
                    if let k = keyLine {
                        Text(verbatim: k).font(.system(.caption2, design: .monospaced)).textSelection(.enabled)
                        Button { UIPasteboard.general.string = k } label: { Label(L("Копировать"), systemImage: "doc.on.doc") }
                    } else {
                        Button { SSHStore.shared.publicKeyLine { keyLine = $0 } } label: {
                            Label(L("Показать ключ телефона"), systemImage: "key")
                        }
                    }
                } header: {
                    Text(L("Ключ телефона"))
                } footer: {
                    Text(L("Вставьте его при создании сервера: у Oracle — «Add SSH keys» → «Paste public keys», у других — поле SSH key. Тогда пароль не нужен, вход — по Face ID. Сам секретный ключ не покидает телефон."))
                }
                Section {
                    Text(L("1. Возьмите сервер Linux (Ubuntu) с адресом в интернете: бесплатно — Oracle Cloud Always Free, или недорогой VPS (Hetzner, DigitalOcean и другие, от 5 $ в месяц). Хватит 1 ГБ памяти, лучше 2."))
                    Text(L("2. При создании сервера вставьте ключ телефона (выше). Затем впишите адрес и пользователя и нажмите «Подключить»."))
                    Text(L("3. В терминале: меню «…» → «Установить Claude Code на сервер». Затем один раз войдите в Claude, как подскажет терминал."))
                    Text(L("4. Дальше кнопка «Claude» на главной сразу открывает Claude, в той же беседе, где вы остановились."))
                } header: {
                    Text(L("Как подготовить"))
                }
            }
            .navigationTitle(L("Claude без компьютера"))
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) { Button(L("Отмена")) { dismiss() } }
                ToolbarItem(placement: .confirmationAction) {
                    Button(L("Подключить")) {
                        host.port = Int(port) ?? 22
                        host.host = host.host.trimmingCharacters(in: .whitespaces)
                        host.user = host.user.trimmingCharacters(in: .whitespaces)
                        SSHStore.shared.upsert(host)
                        dismiss()
                        let id = host.id
                        DispatchQueue.main.asyncAfter(deadline: .now() + 0.4) { browser.openTerminal(at: id) }
                    }
                    .disabled(host.host.trimmingCharacters(in: .whitespaces).isEmpty || host.user.trimmingCharacters(in: .whitespaces).isEmpty)
                }
            }
        }
    }
}
