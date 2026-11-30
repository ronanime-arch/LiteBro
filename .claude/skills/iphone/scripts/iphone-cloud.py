#!/usr/bin/env python3
"""The phone's addresses for a Claude session in the cloud, with the computer off.

LiteBro on the phone («Доступ с ПК» → «Через облако») waits at a public relay (Piping Server, ppng.io by
default) and shows a code: litebro-cloud:<relay>/#<key>. This bridge takes the code and gives the same two
addresses the phone gives at home, but at 127.0.0.1 of this machine, so the iphone skill's helper
(iphone.py) works as it is:

  python3 iphone-cloud.py start "litebro-cloud:https://ppng.io/#..."   # bridge in the background, prints the addresses
  LITEBRO_IPHONE_TIMEOUT=40 python3 iphone.py connect --files <files> --screen <screen>

Commands: start <code> [--files-port 8080] [--screen-port 8081], serve [<code>] (in the foreground), hello
(what the phone has open now, and the addresses), status, stop. The code is the password to the phone: it is
kept in ~/.litebro-cloud.json (0600), never in a repository or a request to anything but the relay.

Everything to and from the phone is AES-256-GCM with a key derived from the code's; the relay's paths are
HMACs of it. Needs the `cryptography` package (pip install cryptography) and the relay's host allowed in the
network of the session. Protocol: ios/LiteBro/Phone/CloudRelay.swift and references/protocol.md.
"""

import hashlib
import hmac
import http.server
import json
import os
import socketserver
import struct
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import select
import socket

STATE = os.environ.get("LITEBRO_CLOUD_STATE") or os.path.join(os.path.expanduser("~"), ".litebro-cloud.json")
WAIT_PHONE = float(os.environ.get("LITEBRO_CLOUD_WAIT") or 20)  # seconds for the phone to take a request off the relay
WAIT_ANSWER = 120.0  # seconds for its answer (page JavaScript waits up to 20, an install longer)


class Fail(Exception):
    pass


def out(text=""):
    sys.stdout.write(text + "\n")
    sys.stdout.flush()


# --- the code and the keys ---

def b64url_decode(s):
    import base64
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def parse_code(code):
    code = code.strip()
    if not code.startswith("litebro-cloud:") or "#" not in code:
        raise Fail("not a code of LiteBro: it looks like litebro-cloud:https://ppng.io/#<key>")
    relay, key = code[len("litebro-cloud:"):].rsplit("#", 1)
    relay = relay.rstrip("/")
    key = b64url_decode(key)
    # plain http only to this machine: a relay for tests
    if not (relay.startswith("https://") or relay.startswith("http://127.0.0.1:")) or len(key) != 32:
        raise Fail("the code is cut or changed: copy it again from the phone")
    return relay, key


class Channel:
    """The phone at the relay: one request at a time per lane (0 requests, 1 pictures of the screen)."""

    def __init__(self, code):
        try:
            from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        except ImportError:
            raise Fail("needs the cryptography package: pip install cryptography")
        self.relay, key = parse_code(code)
        self.aead = AESGCM(hmac.new(key, b"litebro enc", hashlib.sha256).digest())
        self.path_key = hmac.new(key, b"litebro path", hashlib.sha256).digest()
        self.lanes = [threading.Lock(), threading.Lock()]

    def url(self, name):
        return self.relay + "/" + hmac.new(self.path_key, name.encode(), hashlib.sha256).hexdigest()[:40]

    def seal(self, plain, aad):
        nonce = os.urandom(12)
        return b"LB1" + nonce + self.aead.encrypt(nonce, plain, aad)

    def open(self, blob, aad):
        if blob[:3] != b"LB1" or len(blob) < 3 + 12 + 16:
            raise Fail("the relay gave something that is not from the phone")
        try:
            return self.aead.decrypt(blob[3:15], blob[15:], aad)
        except Exception:
            raise Fail("the answer does not open with this code (another code? the relay changed it?)")

    @staticmethod
    def pack(head, body=b""):
        h = json.dumps(head).encode()
        return struct.pack(">I", len(h)) + h + body

    @staticmethod
    def unpack(plain):
        n = struct.unpack(">I", plain[:4])[0]
        return json.loads(plain[4:4 + n]), plain[4 + n:]

    def call(self, head, body=b"", lane=0, answer_wait=WAIT_ANSWER):
        """(status, [[name, value]], body) of the phone, or Fail when it does not answer."""
        rid = os.urandom(16).hex()
        head = dict(head, v=1, id=rid, t=time.time())
        blob = self.seal(self.pack(head, body), b"req")
        with self.lanes[lane]:
            send = urllib.request.Request(self.url("req-%d" % lane), data=blob, method="POST",
                                          headers={"Content-Type": "application/octet-stream"})
            try:
                with urllib.request.urlopen(send, timeout=WAIT_PHONE) as r:
                    r.read()  # the relay's notes; it ends when the phone has taken the request
            except urllib.error.HTTPError as e:
                raise Fail("the relay refused the request (%d): %s" % (e.code, e.read()[:200].decode("utf-8", "replace").strip()))
            except (OSError, urllib.error.URLError) as e:
                raise Fail("the phone did not take the request in %g s (LiteBro closed or frozen, the access is off, "
                           "or the phone has no internet): %s" % (WAIT_PHONE, getattr(e, "reason", e)))
            try:
                with urllib.request.urlopen(self.url("resp-" + rid), timeout=answer_wait) as r:
                    answer = r.read()
            except (OSError, urllib.error.URLError) as e:
                raise Fail("the phone took the request but did not answer: %s" % getattr(e, "reason", e))
        head, body = self.unpack(self.open(answer, ("resp:" + rid).encode()))
        return int(head.get("status", 502)), head.get("headers") or [], body

    def hello(self):
        status, _, body = self.call({"op": "hello"}, answer_wait=30)
        if status != 200:
            raise Fail("the phone answered %d" % status)
        return json.loads(body)


# --- the addresses at 127.0.0.1 ---

HOP = {"connection", "keep-alive", "transfer-encoding", "content-length", "host", "proxy-connection", "accept-encoding"}


def make_handler(channel, target):
    class Handler(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *a):
            pass

        def answer(self, status, headers, body, close=False):
            self.send_response(status)
            for k, v in headers:
                if k.lower() not in HOP:
                    self.send_header(k, v)
            self.send_header("Content-Length", str(len(body)))
            if close:
                self.send_header("Connection", "close")
                self.close_connection = True
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def failed(self, status, text):
            self.answer(status, [("Content-Type", "text/plain; charset=utf-8"), ("X-LiteBro-Cloud", "bridge")],
                        (text + "\n").encode())

        def handle_any(self):
            n = int(self.headers.get("Content-Length") or 0)
            body = self.rfile.read(n) if n else b""
            path = self.path
            plain = path.split("?", 1)[0]
            try:
                if target == "screen" and plain.endswith("/stream"):
                    return self.stream()
                lane = 1 if target == "screen" and plain.endswith("/frame") else 0  # pictures do not hold a tap up
                headers = {k: v for k, v in self.headers.items() if k.lower() not in HOP}
                status, headers, data = channel.call({"op": "http", "target": target, "method": self.command,
                                                      "path": path, "headers": headers}, body, lane=lane)
            except Fail as e:
                return self.failed(504, "through the cloud: " + str(e))
            if status == 502 and any(k == "X-LiteBro-Cloud" and v == "refused" for k, v in headers):
                return self.failed(502, "through the cloud: refused (nothing listens there on the phone: the access is "
                                        "closed, its time is over, or the screen broadcast is not running)")
            if status == 413:
                return self.failed(413, "through the cloud: the answer is bigger than 48 MB; read the file in parts (Range)")
            self.answer(status, headers, data)

        def stream(self):
            """The phone's stream of pictures (multipart/x-mixed-replace) made of `frame?after=N`: a stream does
            not fit into one message through the relay. It starts with the screen as it is and goes on while the
            viewer stays."""
            base = self.path.split("?", 1)[0][:-len("stream")]
            after, sent = None, False
            while True:
                try:
                    status, headers, data = channel.call({"op": "http", "target": "screen", "method": "GET",
                                                          "path": base + "frame" + ("" if after is None else "?after=%d" % after),
                                                          "headers": {}}, lane=1, answer_wait=30)
                except Fail as e:
                    if sent:
                        return
                    return self.failed(504, "through the cloud: " + str(e))
                number = next((int(v) for k, v in headers if k.lower() == "x-frame" and v.isdigit()), None)
                if status == 200:
                    if not sent:
                        self.send_response(200)
                        self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=litebroframe")
                        self.send_header("Cache-Control", "no-store")
                        self.send_header("Connection", "close")
                        self.end_headers()
                        self.close_connection = True
                        sent = True
                    try:
                        self.wfile.write(b"--litebroframe\r\nContent-Type: image/jpeg\r\nContent-Length: %d\r\n\r\n" % len(data)
                                         + data + b"\r\n")
                        self.wfile.flush()
                    except OSError:
                        return
                    after = number
                elif status in (204, 503):
                    if number is not None and status == 204:
                        after = number
                    if self.gone(0.15):
                        return
                elif sent:
                    return
                else:
                    if any(k == "X-LiteBro-Cloud" and v == "refused" for k, v in headers):
                        return self.failed(502, "through the cloud: refused (the screen broadcast is not running)")
                    return self.answer(status, headers, data)

        def gone(self, seconds):
            """Waits a little; True once the viewer has closed the connection."""
            try:
                if select.select([self.connection], [], [], seconds)[0]:
                    return not self.connection.recv(1, socket.MSG_PEEK)
            except OSError:
                return True
            return False

        do_GET = do_HEAD = do_POST = do_PUT = do_DELETE = do_OPTIONS = handle_any
        do_PROPFIND = do_PROPPATCH = do_MKCOL = do_MOVE = do_COPY = do_LOCK = do_UNLOCK = handle_any

    return Handler


class Server(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def listen(port, handler):
    for p in [port] + list(range(port + 10000, port + 10010)):
        try:
            return Server(("127.0.0.1", p), handler)
        except OSError:
            continue
    raise Fail("no free port near %d" % port)


# --- commands ---

def load():
    try:
        with open(STATE, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save(s):
    with open(STATE, "w", encoding="utf-8") as f:
        json.dump(s, f, indent=1)
    os.chmod(STATE, 0o600)


def options(argv, names):
    pos, opt, i = [], {}, 0
    while i < len(argv):
        a = argv[i]
        if a.startswith("--") and a[2:] in names and i + 1 < len(argv):
            opt[a[2:]] = argv[i + 1]
            i += 2
        else:
            pos.append(a)
            i += 1
    return pos, opt


def the_code(pos):
    code = (pos[0] if pos else None) or os.environ.get("LITEBRO_CLOUD") or load().get("code")
    if not code:
        raise Fail("no code: start \"litebro-cloud:...\" (the phone shows it in «Доступ с ПК» → «Через облако»)")
    parse_code(code)
    return code


def addresses(info, s):
    lines = []
    f, sc = info.get("files"), info.get("screen")
    files = "http://127.0.0.1:%d/%s/" % (s["files_port"], f["token"]) if f else None
    screen = "http://127.0.0.1:%d/%s/" % (s["screen_port"], sc["token"]) if sc else None
    lines.append("files   " + (files + (", whole phone" if info.get("wholePhone") else ", LiteBro folder only") if files
                             else "closed (the files access is off on the phone)"))
    lines.append("screen  " + (screen + (", the broadcast runs" if info.get("screenLive") else ", the broadcast is not running")
                               if screen else "not allowed («Разрешить показ экрана» on the phone)"))
    lines.append("taps    " + ("allowed" if info.get("taps") else "off (pages, text and taps need the screen allowed with touch control)"))
    lines.append("background " + ("on: LiteBro keeps running off the screen" if info.get("background") else "off: LiteBro must stay on the screen"))
    if files:
        lines.append("next    LITEBRO_IPHONE_TIMEOUT=40 python3 \"%s\" connect --files %s%s"
                     % (os.path.join(os.path.dirname(os.path.abspath(__file__)), "iphone.py"), files,
                        " --screen " + screen if screen else ""))
    return lines


def cmd_serve(argv):
    pos, opt = options(argv, ("files-port", "screen-port"))
    code = the_code(pos)
    channel = Channel(code)
    files = listen(int(opt.get("files-port", 8080)), make_handler(channel, "files"))
    screen = listen(int(opt.get("screen-port", 8081)), make_handler(channel, "screen"))
    s = load()
    s.update(code=code, pid=os.getpid(), files_port=files.server_address[1], screen_port=screen.server_address[1])
    save(s)
    threading.Thread(target=screen.serve_forever, daemon=True).start()
    out("bridge  files at 127.0.0.1:%d, screen at 127.0.0.1:%d, through %s" % (files.server_address[1], screen.server_address[1], channel.relay))
    files.serve_forever()


def running(s):
    pid = s.get("pid")
    if not pid or os.name == "nt":  # on Windows os.kill(pid, 0) would end it: the bridge is for cloud sessions (Linux)
        return False
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def cmd_start(argv):
    pos, opt = options(argv, ("files-port", "screen-port"))
    code = the_code(pos)
    channel = Channel(code)
    info = channel.hello()  # first: a wrong code or a closed phone says so before anything starts
    s = load()
    if running(s) and s.get("code") == code:
        pass
    else:
        cmd_stop([], quiet=True)
        s = {"code": code}
        save(s)
        args = [sys.executable, os.path.abspath(__file__), "serve"]
        for k in ("files-port", "screen-port"):
            if k in opt:
                args += ["--" + k, opt[k]]
        log = open(os.path.join(os.path.dirname(STATE) or ".", ".litebro-cloud.log"), "a")
        subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True,
                         env=dict(os.environ, LITEBRO_CLOUD=code))
        for _ in range(50):
            time.sleep(0.1)
            s = load()
            if s.get("files_port") and running(s):
                break
        else:
            raise Fail("the bridge did not start: see %s" % log.name)
    out("phone   answers through %s" % channel.relay)
    for l in addresses(info, s):
        out(l)
    return 0


def cmd_hello(argv):
    s = load()
    info = Channel(the_code(argv)).hello()
    if not running(s):
        out("bridge  not running: start <code>")
        s = dict(s, files_port=8080, screen_port=8081)
    out(json.dumps(info) if "--json" in argv else "\n".join(addresses(info, s)))
    return 0


def cmd_status(argv):
    s = load()
    out("bridge  " + ("running, files at 127.0.0.1:%s, screen at 127.0.0.1:%s" % (s.get("files_port"), s.get("screen_port"))
                      if running(s) else "not running"))
    return 0 if running(s) else 2


def cmd_stop(argv, quiet=False):
    s = load()
    if running(s):
        try:
            os.kill(s["pid"], 15)
        except OSError:
            pass
    s.pop("pid", None)
    if s:
        save(s)
    if not quiet:
        out("stopped")
    return 0


def main(argv):
    cmds = {"start": cmd_start, "serve": cmd_serve, "hello": cmd_hello, "status": cmd_status, "stop": cmd_stop}
    if not argv or argv[0] not in cmds:
        out(__doc__.strip())
        return 0 if argv and argv[0] in ("help", "-h", "--help") else 1
    try:
        return cmds[argv[0]](argv[1:]) or 0
    except Fail as e:
        sys.stderr.write("error: %s\n" % e)
        return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
