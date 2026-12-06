#!/usr/bin/env python3
"""The phone through the cloud (scripts/iphone-cloud.py) against the made-up phone, end to end.

    python cloud_selftest.py

A made-up relay (Piping Server: a POST waits for a GET of the same path and hands it its body), the
phone's side of the relay as LiteBro does it (CloudPhone: ios/LiteBro/Phone/CloudRelay.swift in Python)
in front of mock_phone.py, then the bridge and iphone.py through it. Needs `cryptography` and Pillow.
"""
import base64
import hashlib
import hmac
import json
import os
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.join(os.path.dirname(HERE), "scripts")
sys.path.insert(0, HERE)
from mock_phone import FakeApp, MockPhone, key_secrets, sample_tree  # noqa: E402

os.environ["NO_PROXY"] = os.environ["no_proxy"] = "127.0.0.1,localhost"


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


class Relay:
    """Piping Server in small: one sender and one receiver meet at a path."""

    def __init__(self):
        self.waiting = {}
        self.cv = threading.Condition()
        self.seen = []  # every body that went through: the relay must see nothing readable
        self.paths = []  # and where it went
        relay = self

        class H(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a):
                pass

            def do_POST(self):
                body = self.rfile.read(int(self.headers["Content-Length"]))
                done = threading.Event()
                with relay.cv:
                    relay.waiting.setdefault(self.path, []).append((body, done))
                    relay.seen.append(body)
                    relay.paths.append(self.path)
                    relay.cv.notify_all()
                if not done.wait(30):
                    with relay.cv:
                        if (body, done) in relay.waiting.get(self.path, []):
                            relay.waiting[self.path].remove((body, done))
                    self.send_response(400)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                self.send_response(200)
                self.send_header("Content-Length", "0")
                self.end_headers()

            def do_GET(self):
                with relay.cv:
                    if not relay.cv.wait_for(lambda: relay.waiting.get(self.path), timeout=5):
                        self.send_response(200)  # nobody came: an empty answer, the phone waits again
                        self.send_header("Content-Length", "0")
                        self.end_headers()
                        return
                    body, done = relay.waiting[self.path].pop(0)
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                done.set()

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = "http://127.0.0.1:%d" % self.server.server_address[1]

    def stop(self):
        self.server.shutdown()
        self.server.server_close()


class CloudPhone:
    """LiteBro's side of the relay (CloudRelay.swift): waits on two lanes, does each request on its own servers."""

    def __init__(self, phone, relay, key):
        self.phone, self.relay = phone, relay
        self.aead = AESGCM(hmac.new(key, b"litebro enc", hashlib.sha256).digest())
        self.path_key = hmac.new(key, b"litebro path", hashlib.sha256).digest()
        self.seen = set()
        self.running = True
        self.files_open = True
        for lane in (0, 1):
            threading.Thread(target=self.listen, args=(lane,), daemon=True).start()

    def url(self, name):
        return self.relay + "/" + hmac.new(self.path_key, name.encode(), hashlib.sha256).hexdigest()[:40]

    def listen(self, lane):
        while self.running:
            try:
                data = urllib.request.urlopen(self.url("req-%d" % lane), timeout=100).read()
            except OSError:
                time.sleep(0.2)
                continue
            if data and self.running:
                threading.Thread(target=self.handle, args=(data,), daemon=True).start()

    def handle(self, data):
        try:
            plain = self.aead.decrypt(data[3:15], data[15:], b"req")
        except Exception:
            return
        n = struct.unpack(">I", plain[:4])[0]
        head, body = json.loads(plain[4:4 + n]), plain[4 + n:]
        if abs(time.time() - head["t"]) > 300 or head["id"] in self.seen:
            return
        self.seen.add(head["id"])
        if head["op"] == "hello":
            ph = self.phone
            info = {"files": {"port": ph.files_port, "token": ph.files_token} if self.files_open else None,
                    "screen": {"port": ph.screen_port, "token": ph.screen_token}, "screenLive": True,
                    "taps": ph.control, "wholePhone": True, "background": True}
            return self.reply(head["id"], 200, [["Content-Type", "application/json"]], json.dumps(info).encode())
        port = self.phone.screen_port if head.get("target") == "screen" else self.phone.files_port
        if head.get("target") != "screen" and not self.files_open:
            return self.reply(head["id"], 502, [["X-LiteBro-Cloud", "refused"]], b"")
        req = urllib.request.Request("http://127.0.0.1:%d%s" % (port, head["path"]), data=body or None,
                                     method=head["method"], headers=head.get("headers") or {})

        class Keep(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, *a, **k):
                return None

        try:
            r = urllib.request.build_opener(Keep).open(req, timeout=60)
            status, headers, data = r.status, r.getheaders(), r.read()
        except urllib.error.HTTPError as e:
            status, headers, data = e.code, list(e.headers.items()), e.read()
        except OSError:
            return self.reply(head["id"], 502, [["X-LiteBro-Cloud", "refused"]], b"")
        headers = [[k, v] for k, v in headers if k.lower() not in ("content-length", "connection", "transfer-encoding")]
        self.reply(head["id"], status, headers, data)

    def reply(self, rid, status, headers, body):
        h = json.dumps({"status": status, "headers": headers}).encode()
        nonce = os.urandom(12)
        blob = b"LB1" + nonce + self.aead.encrypt(nonce, struct.pack(">I", len(h)) + h + body, ("resp:" + rid).encode())
        try:
            urllib.request.urlopen(urllib.request.Request(self.url("resp-" + rid), data=blob, method="POST"), timeout=60).read()
        except OSError:
            pass


class Wrong(AssertionError):
    pass


def main():
    work = tempfile.mkdtemp(prefix="iphone-cloud-")
    env = dict(os.environ, LITEBRO_CLOUD_STATE=os.path.join(work, "cloud.json"),
               LITEBRO_IPHONE_STATE=os.path.join(work, "iphone.json"), LITEBRO_IPHONE_TIMEOUT="40")
    root = os.path.join(work, "phone")
    os.makedirs(root)
    sample_tree(root)
    relay = Relay()
    key = os.urandom(32)
    code = "litebro-cloud:%s/#%s" % (relay.url, base64.urlsafe_b64encode(key).decode().rstrip("="))
    # «Полный доступ для Claude»: the secrets come from the key
    files_token, screen_token = key_secrets(code)
    phone = MockPhone(root, files_token=files_token, screen_token=screen_token)
    FakeApp(phone)
    phone.start()
    cloud = CloudPhone(phone, relay.url, key)
    fp, sp = free_port(), free_port()
    last = [""]

    def run(script, *args, code_=0):
        p = subprocess.run([sys.executable, os.path.join(SCRIPTS, script)] + list(args), env=env, cwd=work,
                           capture_output=True, text=True, encoding="utf-8", timeout=180)
        last[0] = "$ %s %s\n%s%s" % (script, " ".join(args), p.stdout, p.stderr)
        if p.returncode != code_:
            raise Wrong("exit %d, wanted %d\n%s" % (p.returncode, code_, last[0]))
        return p.stdout + p.stderr

    def has(text, part):
        if part not in text:
            raise Wrong("no %r in:\n%s" % (part, last[0]))

    failed = 0
    tests = []

    def test(f):
        tests.append(f)
        return f

    @test
    def wrong_code():
        has(run("iphone-cloud.py", "start", "litebro-cloud:%s/#%s" % (relay.url, "A" * 43), code_=2), "error:")
        has(run("iphone-cloud.py", "start", "nonsense", code_=2), "not a code of LiteBro")

    @test
    def start_and_connect():
        o = run("iphone-cloud.py", "start", code, "--files-port", str(fp), "--screen-port", str(sp))
        has(o, "files   http://127.0.0.1:%d/%s/" % (fp, phone.files_token))
        has(o, "screen  http://127.0.0.1:%d/%s/" % (sp, phone.screen_token))
        has(o, "taps    allowed")
        has(run("iphone-cloud.py", "status"), "running")
        o = run("iphone.py", "connect", "--files", "http://127.0.0.1:%d/%s/" % (fp, phone.files_token),
                "--screen", "http://127.0.0.1:%d/%s/" % (sp, phone.screen_token))
        has(o, "files   ok, whole phone")
        has(o, "screen  ok")

    @test
    def key_alone():
        # only the key: not in this network (nothing listens at the scanned host), so through the cloud
        env["LITEBRO_IPHONE_SCAN"] = "127.0.0.9"
        try:
            o = run("iphone.py", "connect", code)
        finally:
            env.pop("LITEBRO_IPHONE_SCAN")
        has(o, "found   through the cloud")
        has(o, "files   ok, whole phone")
        has(o, "screen  ok")
        has(run("iphone.py", "status"), "taps    allowed")

    @test
    def files():
        has(run("iphone.py", "ls", "Media"), "DCIM")
        has(run("iphone.py", "cat", "Media/LiteBro-Debug/log.txt", "--tail", "5"), "")
        src = os.path.join(work, "up.bin")
        with open(src, "wb") as f:
            f.write(os.urandom(300000))
        run("iphone.py", "put", src, "Media/Downloads/")
        dst = os.path.join(work, "down.bin")
        run("iphone.py", "get", "Media/Downloads/up.bin", dst)
        if open(src, "rb").read() != open(dst, "rb").read():
            raise Wrong("the file came back different")

    @test
    def page():
        has(run("iphone.py", "open", "example.org"), "example.org")
        run("iphone.py", "js", "return document.title")

    @test
    def screen():
        o = run("iphone.py", "shot", os.path.join(work, "s.jpg"))
        has(o, "live")
        if open(os.path.join(work, "s.jpg"), "rb").read()[:2] != b"\xff\xd8":
            raise Wrong("not a JPEG")
        # the stream made of frame?after=N
        s = socket.create_connection(("127.0.0.1", sp), timeout=20)
        s.sendall(("GET /%s/stream HTTP/1.1\r\nHost: x\r\n\r\n" % phone.screen_token).encode())
        got = b""
        while got.count(b"--litebroframe") < 1:
            piece = s.recv(65536)
            if not piece:
                break
            got += piece
        s.close()
        if b"multipart/x-mixed-replace" not in got or b"image/jpeg" not in got:
            raise Wrong("no stream: %r" % got[:300])

    @test
    def relay_sees_nothing():
        plain = (phone.files_token.encode(), b"DCIM", b"example.org", b"PROPFIND")
        for body in relay.seen:
            for p in plain:
                if p in body:
                    raise Wrong("the relay saw %r" % p)

    @test
    def replay_does_nothing():
        def request_id(body):
            try:
                plain = cloud.aead.decrypt(body[3:15], body[15:], b"req")
            except Exception:
                return None
            n = struct.unpack(">I", plain[:4])[0]
            return json.loads(plain[4:4 + n])["id"]

        old = next(b for b in relay.seen if request_id(b))
        answer = cloud.url("resp-" + request_id(old))[len(relay.url):]
        answered = sum(1 for p in relay.paths if p == answer)
        # the same request again, as somebody who copied it off the relay would send it
        try:
            urllib.request.urlopen(urllib.request.Request(cloud.url("req-0"), data=old, method="POST"), timeout=10).read()
        except OSError:
            pass
        time.sleep(1)
        if sum(1 for p in relay.paths if p == answer) != answered:
            raise Wrong("the phone answered a replayed request")

    @test
    def closed_access():
        cloud.files_open = False
        try:
            o = run("iphone.py", "ls", code_=1)
            has(o, "502")
        finally:
            cloud.files_open = True

    @test
    def phone_away():
        cloud.running = False
        time.sleep(6)  # the lanes' waits at the relay end
        try:
            env["LITEBRO_CLOUD_WAIT"] = "3"
            has(run("iphone-cloud.py", "hello", code_=2), "did not take the request")
        finally:
            env.pop("LITEBRO_CLOUD_WAIT")
            cloud.running = True

    for f in tests:
        try:
            f()
            print("ok   " + f.__name__)
        except Exception:
            failed += 1
            print("FAIL " + f.__name__)
            traceback.print_exc()
    run("iphone-cloud.py", "stop")
    phone.stop()
    relay.stop()
    shutil.rmtree(work, ignore_errors=True)
    print("%d of %d failed" % (failed, len(tests)) if failed else "all %d passed" % len(tests))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
