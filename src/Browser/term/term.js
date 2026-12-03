// The page side of a terminal tab: xterm.js draws, the browser runs PowerShell in a pseudo console
(() => {
  const dark = matchMedia("(prefers-color-scheme: dark)");
  const themes = {
    dark: { background: "#1e1e1e", foreground: "#e8e8e8", cursor: "#e8e8e8", selectionBackground: "#4d6bfe80" },
    light: { background: "#ffffff", foreground: "#1f1f1f", cursor: "#1f1f1f", selectionBackground: "#4d6bfe55",
      // Yellow and white of the dark palette are unreadable on white
      yellow: "#9a6700", brightYellow: "#7d5500", white: "#6e6e6e", brightWhite: "#3a3a3a" },
  };
  const post = m => window.chrome.webview.postMessage(m);

  // Addresses printed by programs: underlined under the mouse with a tip, and a click asks the browser to open
  // them (a new tab beside, or the main browser for the internet). Links a program marks itself (OSC 8) the same
  // way, without xterm's confirmation dialog. The page never navigates itself: that would end the shell.
  const tip = document.getElementById("tip");
  const link = {
    activate: (e, uri) => {
      tip.hidden = true;
      // A drag that selected part of the address copies it, it does not open it
      if (!term.hasSelection()) post({ type: "openLink", url: uri });
    },
    hover: (e, uri) => {
      tip.firstElementChild.textContent = uri;
      tip.hidden = false;
      tip.style.left = Math.max(4, Math.min(e.clientX + 12, innerWidth - tip.offsetWidth - 4)) + "px";
      tip.style.top = (e.clientY + 20 + tip.offsetHeight > innerHeight ? e.clientY - tip.offsetHeight - 8 : e.clientY + 20) + "px";
    },
    leave: () => { tip.hidden = true; },
  };
  const term = new Terminal({
    fontFamily: "'Cascadia Mono', Consolas, monospace",
    fontSize: 14,
    cursorBlink: true,
    scrollback: 5000,
    allowProposedApi: false,
    theme: dark.matches ? themes.dark : themes.light,
    linkHandler: link,
  });
  const fit = new FitAddon.FitAddon();
  term.loadAddon(fit);
  term.loadAddon(new WebLinksAddon.WebLinksAddon(link.activate, { hover: link.hover, leave: link.leave }));
  term.open(document.getElementById("term"));
  fit.fit();
  dark.addEventListener("change", () => { term.options.theme = dark.matches ? themes.dark : themes.light; });

  const note = document.getElementById("note");
  let ended = false;

  function start() {
    ended = false;
    note.hidden = true;
    post({ type: "termStart", cols: term.cols, rows: term.rows });
  }

  window.chrome.webview.addEventListener("message", e => {
    const m = e.data;
    if (!m || typeof m !== "object") return;
    if (m.type === "termOut") term.write(m.data);
    else if (m.type === "termPaste") { if (m.text) term.paste(m.text); term.focus(); }
    else if (m.type === "termExit") {
      ended = true;
      term.write("\r\n\x1b[90m[Процесс завершён. Enter — запустить снова]\x1b[0m\r\n");
    } else if (m.type === "termError") {
      ended = true;
      term.write("\r\n\x1b[31m" + m.text + "\x1b[0m\r\n");
    }
  });

  term.onData(d => {
    if (ended) { if (d === "\r") { term.clear(); start(); } return; }
    post({ type: "termIn", data: d });
  });
  term.onResize(s => post({ type: "termSize", cols: s.cols, rows: s.rows }));
  term.onTitleChange(t => { document.title = t || "Терминал"; });

  // The clipboard goes through the browser: the engine does not let this page read it
  const copy = () => {
    const s = term.getSelection();
    if (!s) return false;
    post({ type: "termCopy", text: s });
    term.clearSelection();
    return true;
  };
  const paste = () => post({ type: "termPaste" });

  // As in Windows Terminal: Ctrl+C copies a selection (else it stops the command), Ctrl+V pastes.
  // By the key's place (code), not its letter: on the Russian layout e.key is "с" and "м"
  term.attachCustomKeyEventHandler(e => {
    if (e.type !== "keydown") return true;
    if (e.shiftKey && !e.ctrlKey && !e.altKey && e.code === "Insert") { paste(); e.preventDefault(); return false; }
    if (!e.ctrlKey || e.altKey) return true;
    if (e.code === "KeyC" && (e.shiftKey || term.hasSelection())) { copy(); e.preventDefault(); return false; }
    if (e.code === "KeyV") { paste(); e.preventDefault(); return false; }
    return true;
  });
  // OSC 52 from programs (tmux selects with the mouse and sends the text this way): to the clipboard
  term.parser.registerOscHandler(52, data => {
    const b64 = data.slice(data.indexOf(";") + 1);
    if (!b64 || b64 === "?") return true; // reading the clipboard is not given to programs
    try {
      const bytes = Uint8Array.from(atob(b64), c => c.charCodeAt(0));
      const text = new TextDecoder().decode(bytes);
      if (text) post({ type: "termCopy", text });
    } catch (e) { }
    return true;
  });
  // Right click: copy the selection, or paste
  document.addEventListener("contextmenu", e => {
    e.preventDefault();
    if (!copy()) paste();
  });

  let timer = 0;
  addEventListener("resize", () => {
    clearTimeout(timer);
    timer = setTimeout(() => fit.fit(), 60);
  });
  term.focus();
  start();
})();
