#!/usr/bin/env python3
"""Runs every command of the helper against the made-up phone (mock_phone.py).

    python selftest.py py            iphone.py with this Python
    python selftest.py powershell    iphone.ps1 in Windows PowerShell 5.1
    python selftest.py pwsh          iphone.ps1 in PowerShell 7
    python selftest.py py shot text  only the tests whose names contain these words

The made-up screen needs Pillow (pip install pillow). Both helpers must pass the same tests:
they are one tool in two languages.
"""
import contextlib
import json
import os
import plistlib
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.join(os.path.dirname(HERE), "scripts")
sys.path.insert(0, HERE)
import mock_phone  # noqa: E402
from mock_phone import FakeApp, MockPhone, jpeg, sample_tree  # noqa: E402


def helper(kind):
    if kind == "py":
        return [sys.executable, os.path.join(SCRIPTS, "iphone.py")]
    if kind in ("powershell", "pwsh"):
        return [kind, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", os.path.join(SCRIPTS, "iphone.ps1")]
    raise SystemExit(__doc__)


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


class Wrong(AssertionError):
    pass


class T:
    def __init__(self, kind):
        self.cmd = helper(kind)
        self.work = tempfile.mkdtemp(prefix="iphone-selftest-")
        self.state = os.path.join(self.work, "state.json")
        self.last = ""

    def run(self, *args, code=0, cwd=None, timeout=120, env=None):
        # 3 s to answer: Windows takes a second to say that nothing listens on a port
        env = dict(os.environ, LITEBRO_IPHONE_STATE=self.state, LITEBRO_IPHONE_TIMEOUT="3", PYTHONIOENCODING="utf-8", **(env or {}))
        p = subprocess.run(self.cmd + [str(a) for a in args], env=env, cwd=cwd or self.work, timeout=timeout,
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        out = p.stdout.decode("utf-8", "replace").lstrip("﻿").replace("\r\n", "\n")
        err = p.stderr.decode("utf-8", "replace").lstrip("﻿").replace("\r\n", "\n")
        self.last = "$ iphone %s\nexit %d\n--- stdout\n%s--- stderr\n%s" % (" ".join(str(a) for a in args), p.returncode, out, err)
        if p.returncode != code:
            raise Wrong("exit code %d, expected %d\n%s" % (p.returncode, code, self.last))
        return out, err

    def has(self, text, part):
        if part not in text:
            raise Wrong("%r is not in the output\n%s" % (part, self.last))

    def lacks(self, text, part):
        if part in text:
            raise Wrong("%r is in the output\n%s" % (part, self.last))

    def eq(self, a, b, what=""):
        if a != b:
            raise Wrong("%s: %r != %r\n%s" % (what or "values differ", a, b, self.last))

    def ok(self, condition, what):
        if not condition:
            raise Wrong("%s\n%s" % (what, self.last))

    @contextlib.contextmanager
    def phone(self, whole=True, broadcast=True, connect=True, app=False, scene=None, **kw):
        """A made-up phone, by default with the build that keeps its screen (GET frame); old_build=True: the one before."""
        root = tempfile.mkdtemp(prefix="phone-", dir=self.work)
        if whole:
            sample_tree(root, scene)
        else:
            os.makedirs(os.path.join(root, "Downloads"))
            os.makedirs(os.path.join(root, "Debug"))
            with open(os.path.join(root, "Debug", "log.txt"), "w", encoding="utf-8") as f:
                f.write("===== launch =====\nLiteBro 1.9.0 build abc1234, iOS 16.2.0, iPhone14,5\n[0.1s 20 MB] first screen\n")
        ph = MockPhone(root, **kw)
        if app:
            FakeApp(ph)
        ph.start(broadcast=broadcast)
        try:
            if os.path.exists(self.state):
                os.remove(self.state)
            if connect:
                args = ["connect", "--files", ph.files_url]
                if broadcast:
                    args += ["--screen", ph.screen_url]
                self.run(*args)
            yield ph
        finally:
            ph.stop()

    def write(self, name, data):
        path = os.path.join(self.work, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.write(data if isinstance(data, bytes) else data.encode("utf-8"))
        return path


def read(path):
    with open(path, "rb") as f:
        return f.read()


# --- the tests ---

def test_help_and_misuse(t):
    out, _ = t.run("help")
    t.has(out, "connect")
    t.has(out, "install")
    if os.path.exists(t.state):
        os.remove(t.state)
    _, err = t.run("ls", code=1)
    t.has(err, "no files address yet")
    _, err = t.run("shot", code=1)
    t.has(err, "no screen address yet")
    _, err = t.run("dance", code=1)
    t.has(err, "unknown command")
    _, err = t.run("status", code=1)
    t.has(err, "no address yet")
    with t.phone():
        _, err = t.run("ls", "--loud", code=1)
        t.has(err, "unknown option")
        _, err = t.run("tree", "--depth", code=1)
        t.has(err, "needs a value")
        _, err = t.run("tree", "--depth", "deep", code=1)
        t.has(err, "takes a number")


def test_connect(t):
    with t.phone(connect=False) as ph:
        out, _ = t.run("connect", ph.screen_url, ph.files_url)  # in any order: each is asked what it is
        t.has(out, "files   ok, whole phone (/var/mobile), writable")
        t.has(out, "taps    allowed")
        t.has(out, "screen  ok")
        t.has(out, "app     LiteBro 1.9.0 build 45363f3, iOS 16.2.0, iPhone14,5")
        t.has(out, "saved   ")
        state = json.loads(read(t.state).decode("utf-8"))
        t.eq(state["files"], ph.files_url, "files address")
        t.eq(state["screen"], ph.screen_url, "screen address")
        # As people paste them: no slash at the end, no http://, the address of the stream itself
        t.run("forget")
        t.ok(not os.path.exists(t.state), "forget leaves the state file")
        t.run("connect", ph.files_url.rstrip("/")[len("http://"):], ph.screen_url + "stream")
        state = json.loads(read(t.state).decode("utf-8"))
        t.eq(state["files"], ph.files_url, "files address")
        t.eq(state["screen"], ph.screen_url, "screen address")
        out, _ = t.run("status", "--json")
        info = json.loads(out)
        t.eq(info["files"]["ok"], True)
        t.eq(info["files"]["taps"], True)
        t.eq(info["screen"]["ok"], True)
        t.eq(info["files"]["url"], ph.files_url)
        # Only one address: the other stays as it was
        t.run("connect", ph.files_url)
        t.eq(json.loads(read(t.state).decode("utf-8"))["screen"], ph.screen_url, "screen address kept")
        _, err = t.run("connect", "ftp://example.invalid/x/", code=1)
        t.has(err, "not an address of the phone")


def test_key(t):
    """«Полный доступ для Claude»: one key instead of the addresses; the secrets are worked out of it."""
    import base64
    code = "litebro-cloud:https://ppng.io/#" + base64.urlsafe_b64encode(bytes(range(32))).decode().rstrip("=")
    files_token, screen_token = mock_phone.key_secrets(code)
    with t.phone(connect=False, files_token=files_token, screen_token=screen_token) as ph:
        env = {"LITEBRO_IPHONE_SCAN": "127.0.0.1:%d" % ph.files_port, "LITEBRO_IPHONE_SCREEN_PORT": str(ph.screen_port)}
        out, _ = t.run("connect", code, "--lan", env=env)
        t.has(out, "found   127.0.0.1 in this network")
        t.has(out, "files   ok, whole phone")
        t.has(out, "screen  ok")
        with open(t.state, encoding="utf-8") as f:
            st = json.load(f)
        t.eq(st.get("files"), ph.files_url, "files address")
        t.eq(st.get("screen"), ph.screen_url, "screen address")
        t.eq(st.get("code"), code, "kept key")
        # later: connect alone finds it again by the kept key
        out, _ = t.run("connect", "--lan", env=env)
        t.has(out, "found   127.0.0.1")
        out, _ = t.run("ls", "Media")
        t.has(out, "DCIM")
        # another key: the phone answers 404 to its secrets, so it is not found
        other = "litebro-cloud:https://ppng.io/#" + base64.urlsafe_b64encode(bytes(range(1, 33))).decode().rstrip("=")
        _, err = t.run("connect", other, "--lan", code=2, env=env)
        t.has(err, "not found in this network")
        _, err = t.run("connect", "litebro-cloud:https://ppng.io/#short", code=1, env=env)
        t.has(err, "cut or changed")


def test_status(t):
    with t.phone(whole=False, control=False, read_only=True) as ph:
        out, _ = t.run("status")
        t.has(out, "files   ok, LiteBro folder only, read-only")
        t.has(out, "taps    off")
        t.has(out, "app     LiteBro 1.9.0 build abc1234")
    with t.phone(broadcast=False, connect=False) as ph:
        dead = "http://127.0.0.1:%d/abcdef/" % free_port()
        out, _ = t.run("connect", "--files", ph.files_url, "--screen", dead)
        t.has(out, "files   ok")
        t.has(out, "screen  no answer")
        t.has(out, "refused")
        # LiteBro left the screen: iOS froze it. The port is open and nothing answers.
        ph.suspend()
        out, _ = t.run("status", code=2)
        t.has(out, "files   no answer")
        t.has(out, "timeout (LiteBro is not on the screen")
        _, err = t.run("ls", code=2)
        t.has(err, "timeout (LiteBro is not on the screen")
        # The person came back to LiteBro: the same address answers again
        ph.resume()
        out, _ = t.run("status")
        t.has(out, "files   ok")
        # Access closed, or its time over: nothing listens
        ph.close_access()
        out, _ = t.run("status", code=2)
        t.has(out, "refused (nothing listens there")
        _, err = t.run("ls", code=2)
        t.has(err, "refused")
    with t.phone(connect=False) as ph:
        out, _ = t.run("connect", "--files", ph.files_url.replace(ph.files_token, "oldsecret"), code=4)
        t.has(out, "wrong address")
        _, err = t.run("ls", code=4)
        t.has(err, "404")


def test_listing(t):
    with t.phone() as ph:
        out, _ = t.run("ls")
        t.eq([l.split()[-1] for l in out.splitlines()], ["Containers/", "Library/", "Media/"], "the root")
        out, _ = t.run("ls", "Media/DCIM/100APPLE")
        lines = out.splitlines()
        t.eq(len(lines), 3)
        t.ok(lines[0].startswith("f ") and lines[0].endswith("IMG_0001.JPG"), "a file line")
        size = os.path.getsize(os.path.join(ph.root, "Media", "DCIM", "100APPLE", "IMG_0003.MOV"))
        t.eq(lines[2].split()[1], str(size), "the size")
        t.ok(lines[2].split()[2].endswith("Z") and "T" in lines[2].split()[2], "the time is UTC, ISO")
        out, _ = t.run("ls", "/Media/Downloads/")
        t.has(out, "Отчёт за ноябрь.pdf")  # as typed: iOS gives the name with ё and й taken apart
        os.makedirs(os.path.join(ph.root, "Media", "Downloads", "Новый файл"))
        out, _ = t.run("ls", "Media/Downloads", "--json")
        t.eq([i["name"] for i in json.loads(out)], ["Новый файл", "Отчёт за ноябрь.pdf"], "names in the form people type")
        out, _ = t.run("find", "Media", "*отчёт*")
        t.eq(out.splitlines(), ["Media/Downloads/Отчёт за ноябрь.pdf\t17"])
        out, _ = t.run("find", "Media", "новый*")
        t.eq(out.splitlines(), ["Media/Downloads/Новый файл/"])
        os.rmdir(os.path.join(ph.root, "Media", "Downloads", "Новый файл"))
        out, _ = t.run("ls", "Media/Downloads/Отчёт за ноябрь.pdf")  # a file: its own line
        t.eq(len(out.splitlines()), 1)
        out, _ = t.run("ls", "Media", "--json")
        items = json.loads(out)
        t.eq([(i["name"], i["dir"]) for i in items], [("DCIM", True), ("Downloads", True), ("LiteBro-Debug", True)])
        os.makedirs(os.path.join(ph.root, "Media", "Empty"))
        out, _ = t.run("ls", "Media/Empty")
        t.has(out, "(empty)")
        _, err = t.run("ls", "Media/Nothing", code=4)
        t.has(err, "404")

        out, _ = t.run("tree", "Media", "--depth", "3")
        t.has(out, "DCIM/\n  100APPLE/\n    IMG_0001.JPG  (")
        out, _ = t.run("tree", "Media", "--depth", "1")
        t.lacks(out, "100APPLE")
        out, _ = t.run("tree", "Media", "--depth", "5", "--max", "2")
        t.has(out, "stopped at 2 entries")

        out, _ = t.run("find", "Media", "*.jpg")  # the case does not matter
        t.eq(sorted(l.split("\t")[0] for l in out.splitlines()), ["Media/DCIM/100APPLE/IMG_0001.JPG", "Media/DCIM/100APPLE/IMG_0002.JPG"])
        out, _ = t.run("find", "", "log.txt", "--depth", "2")
        t.has(out, "(nothing)")
        out, _ = t.run("find", "", "100*")
        t.has(out, "Media/DCIM/100APPLE/")

        out, _ = t.run("du", "Media")
        lines = out.splitlines()
        total = sum(os.path.getsize(os.path.join(d, f)) for d, _, fs in os.walk(os.path.join(ph.root, "Media")) for f in fs)
        t.eq(lines[-1].split()[0], str(total), "the total")
        t.ok(lines[-1].endswith("total"), "the total line")
        t.ok(lines[0].endswith("DCIM/"), "the biggest first")


def test_reading(t):
    with t.phone() as ph:
        out, _ = t.run("cat", "Media/LiteBro-Debug/log.txt")
        t.has(out, "===== launch")
        t.has(out, "launch finished")
        out, _ = t.run("cat", "Media/LiteBro-Debug/log.txt", "--tail", "2")
        t.eq(out.splitlines(), ["[0.44s 55 MB] first screen", "[5.45s 61 MB] launch finished"])
        out, _ = t.run("cat", "Media/LiteBro-Debug/log.txt", "--head", "2")
        t.eq(out.splitlines()[1], "===== launch 2026-11-26 15:40:02 +0000 =====")
        _, err = t.run("cat", "Media/DCIM/100APPLE/IMG_0003.MOV", code=1)
        t.has(err, "is not text")
        _, err = t.run("cat", "Media", code=1)
        t.has(err, "is a folder")
        # Russian text comes out as it is
        with open(os.path.join(ph.root, "Media", "note.txt"), "w", encoding="utf-8") as f:
            f.write("Привет, телефон\nвторая строка\n")
        out, _ = t.run("cat", "Media/note.txt")
        t.eq(out.splitlines(), ["Привет, телефон", "вторая строка"])

        app = "Containers/Data/Application/0B9D7C2E-AAAA-4BBB-8CCC-DDDDEEEEFFFF"
        out, _ = t.run("plist", app + "/Library/Preferences/io.github.ronanime-arch.LiteBro.plist")
        prefs = json.loads(out)
        t.eq(prefs["tabs"], ["https://claude.ai/", "", "http://192.168.1.10:3000/"])
        t.eq(prefs["currentTab"], 2)
        t.eq(prefs["adBlock"], True)
        # Every kind of value a property list holds, binary and XML
        import datetime
        value = {"text": "Привет 👋", "ascii": "plain", "int": -5, "big": 2 ** 40, "real": 1.5, "yes": True, "no": False,
                 "when": datetime.datetime(2026, 11, 26, 15, 40, 2), "bytes": b"\x00\x01\xff",
                 "list": [1, "two", [3]], "dict": {"inner": {"deep": "x"}}, "many": list(range(300)), "long": "я" * 40}
        for fmt, name in ((plistlib.FMT_BINARY, "b.plist"), (plistlib.FMT_XML, "x.plist")):
            with open(os.path.join(ph.root, "Media", name), "wb") as f:
                plistlib.dump(value, f, fmt=fmt)
            out, _ = t.run("plist", "Media/" + name)
            got = json.loads(out)
            t.eq(got["text"], "Привет 👋", name)
            t.eq(got["int"], -5, name)
            t.eq(got["big"], 2 ** 40, name)
            t.eq(got["real"], 1.5, name)
            t.eq((got["yes"], got["no"]), (True, False), name)
            t.eq(got["when"], "2026-11-26T15:40:02Z", name)
            t.eq(got["bytes"], {"data": "AAH/"}, name)
            t.eq(got["list"], [1, "two", [3]], name)
            t.eq(got["dict"], {"inner": {"deep": "x"}}, name)
            t.eq(got["many"], list(range(300)), name)
            t.eq(got["long"], "я" * 40, name)
        _, err = t.run("plist", "Media/note.txt", code=1)
        t.has(err, "is not a property list")
        # The text itself, not only what it means: both helpers write numbers, keys and lines the same way
        exact = {"third": 1 / 3.0, "sum": 0.1 + 0.2, "e15": 1e15, "e16": 1e16, "small": 1e-05, "tiny": -1.5e-07,
                 "whole": 2.0, "plain": 123456.789, "zero": 0.0, "int": 7, "list": [0.5, [], {}], "empty": {}}
        for fmt, name in ((plistlib.FMT_BINARY, "nb.plist"), (plistlib.FMT_XML, "nx.plist")):
            with open(os.path.join(ph.root, "Media", name), "wb") as f:
                plistlib.dump(exact, f, fmt=fmt)
            out, _ = t.run("plist", "Media/" + name)
            t.eq(out, json.dumps(exact, indent=1, sort_keys=True) + "\n", name + ": the text of the numbers")
        # A date just under a whole second stays in its second; a text of spaces stays as it is
        with open(os.path.join(ph.root, "Media", "d.plist"), "wb") as f:
            plistlib.dump({"when": datetime.datetime(2025, 11, 28, 5, 20, 2, 999600)}, f, fmt=plistlib.FMT_BINARY)
        out, _ = t.run("plist", "Media/d.plist")
        t.eq(json.loads(out), {"when": "2025-11-28T05:20:02Z"}, "a date is cut to its second, not rounded")
        with open(os.path.join(ph.root, "Media", "w.plist"), "wb") as f:
            f.write(b'<?xml version="1.0" encoding="UTF-8"?>\n<plist version="1.0"><dict><key>space</key><string> </string>'
                    b'<key>lines</key><string>\n\n</string></dict></plist>')
        out, _ = t.run("plist", "Media/w.plist")
        t.eq(json.loads(out), {"space": " ", "lines": "\n\n"}, "a text of spaces alone")

        out, _ = t.run("apps")
        t.eq(out.splitlines(), ["com.apple.mobilenotes\tContainers/Data/Application/7A1E55D0-1234-4ABC-9DEF-0123456789AB",
                                "io.github.ronanime-arch.LiteBro\t" + app])
        out, _ = t.run("apps", "litebro")
        t.eq(len(out.splitlines()), 1)
        out, _ = t.run("apps", "telegram")
        t.has(out, "(nothing)")

        out, _ = t.run("log", "--tail", "3")
        t.eq(out.splitlines()[-1], "[5.45s 61 MB] launch finished")
        t.eq(len(out.splitlines()), 3)
        out, _ = t.run("log", "--launch")
        t.ok(out.startswith("===== launch"), "the last launch from its first line")
        t.eq(out.count("===== launch"), 1, "one launch")
    with t.phone(scene="crashed"):
        # The last launch says the one before it did not finish: that one is shown too, it is where it went wrong
        out, _ = t.run("log", "--launch")
        t.eq(out.count("===== launch"), 2, "the launch that died and the one after it")
        t.has(out, "memory warning, 412 MB")
        t.has(out, "SAFE MODE")
        t.lacks(out, "15:40:02")
    with t.phone(whole=False):
        out, _ = t.run("log")
        t.has(out, "build abc1234")
        _, err = t.run("apps", code=4)
        t.has(err, "LiteBro's own folder")


def test_get(t):
    with t.phone() as ph:
        src = os.path.join(ph.root, "Media", "DCIM", "100APPLE")
        out, _ = t.run("get", "Media/DCIM/100APPLE/IMG_0003.MOV", os.path.join(t.work, "movie.mov"))
        t.has(out, "saved ")
        t.eq(read(os.path.join(t.work, "movie.mov")), read(os.path.join(src, "IMG_0003.MOV")), "the file")
        # Without a name: into the current folder under its own name; into a folder: the same
        t.run("get", "Media/Downloads/Отчёт за ноябрь.pdf")
        t.eq(read(os.path.join(t.work, "Отчёт за ноябрь.pdf")), b"%PDF-1.4 made up\n")
        os.makedirs(os.path.join(t.work, "into"))
        t.run("get", "Media/DCIM/100APPLE/IMG_0001.JPG", os.path.join(t.work, "into"))
        t.eq(read(os.path.join(t.work, "into", "IMG_0001.JPG")), read(os.path.join(src, "IMG_0001.JPG")))
        # A big one, whole
        big = os.urandom(5 * 1024 * 1024 + 123)
        with open(os.path.join(ph.root, "Media", "big.bin"), "wb") as f:
            f.write(big)
        t.run("get", "Media/big.bin", os.path.join(t.work, "big.bin"))
        t.eq(read(os.path.join(t.work, "big.bin")) == big, True, "5 MB arrive whole")
        with open(os.path.join(ph.root, "Media", "empty.txt"), "wb"):
            pass
        t.run("get", "Media/empty.txt", os.path.join(t.work, "empty.txt"))
        t.eq(read(os.path.join(t.work, "empty.txt")), b"")

        _, err = t.run("get", "Media/DCIM", os.path.join(t.work, "dcim"), code=1)
        t.has(err, "add -r")
        out, _ = t.run("get", "Media/DCIM", os.path.join(t.work, "dcim"), "-r")
        t.has(out, "(3 files, ")
        for name in ("IMG_0001.JPG", "IMG_0002.JPG", "IMG_0003.MOV"):
            t.eq(read(os.path.join(t.work, "dcim", "100APPLE", name)), read(os.path.join(src, name)), name)
        _, err = t.run("get", "Media/nothing.txt", code=4)
        t.has(err, "404")
        # A folder with a Russian name comes under the name as typed, whatever form the phone keeps it in
        out, _ = t.run("get", "Media/Downloads", os.path.join(t.work, "dl"), "-r")
        t.ok(os.path.exists(os.path.join(t.work, "dl", "Отчёт за ноябрь.pdf")), "the local name is the typed one: %r" % os.listdir(os.path.join(t.work, "dl")))
        if os.name != "nt":
            # What a link leads to, not the link: a linked folder is a folder, a linked file comes whole
            os.symlink(os.path.join(ph.root, "Media", "DCIM"), os.path.join(ph.root, "Media", "Camera"))
            os.symlink(os.path.join(src, "IMG_0003.MOV"), os.path.join(ph.root, "Media", "movie-link.mov"))
            out, _ = t.run("ls", "Media")
            t.has(out, "Camera/")
            t.run("get", "Media/movie-link.mov", os.path.join(t.work, "linked.mov"))
            t.eq(read(os.path.join(t.work, "linked.mov")) == read(os.path.join(src, "IMG_0003.MOV")), True, "a linked file whole")
            out, _ = t.run("ls", "Media/Camera/100APPLE")
            t.eq(len(out.splitlines()), 3)
            # Nothing is changed through a link: a program that empties a linked folder file by file before
            # removing it would empty the folder the link leads to. The link itself can go.
            _, err = t.run("rm", "Media/Camera/100APPLE/IMG_0002.JPG", code=3)
            t.has(err, "refused (403)")
            _, err = t.run("put", os.path.join(t.work, "movie.mov"), "Media/Camera/new.mov", code=3)
            _, err = t.run("mkdir", "Media/Camera/New", code=3)
            _, err = t.run("mv", "Media/Downloads/Отчёт за ноябрь.pdf", "Media/Camera/x.pdf", code=3)
            t.eq(sorted(os.listdir(src)), ["IMG_0001.JPG", "IMG_0002.JPG", "IMG_0003.MOV"], "what the link leads to is as it was")
            t.eq([n for n in os.listdir(os.path.join(ph.root, "Media", "DCIM")) if n.startswith(".litebro-upload-")], [], "no upload leftovers")
            t.run("rm", "Media/Camera", "-r")
            t.ok(not os.path.lexists(os.path.join(ph.root, "Media", "Camera")), "the link is gone")
            t.eq(sorted(os.listdir(src)), ["IMG_0001.JPG", "IMG_0002.JPG", "IMG_0003.MOV"], "and the folder it led to stays whole")


def test_put(t):
    with t.phone() as ph:
        local = t.write("up/привет мир.txt", "раз\nдва\n")
        out, _ = t.run("put", local, "Media/Downloads/привет мир.txt")
        t.has(out, "uploaded Media/Downloads/привет мир.txt (14 bytes)")
        t.eq(read(os.path.join(ph.root, "Media", "Downloads", "привет мир.txt")), "раз\nдва\n".encode("utf-8"))
        # Into a folder: under its own name, with or without the slash
        t.run("put", local, "Media/DCIM")
        t.ok(os.path.exists(os.path.join(ph.root, "Media", "DCIM", "привет мир.txt")), "put into a folder")
        t.run("put", local, "Media/DCIM/100APPLE/")
        t.ok(os.path.exists(os.path.join(ph.root, "Media", "DCIM", "100APPLE", "привет мир.txt")), "put into a folder/")
        # Over an existing file
        local2 = t.write("up/second.txt", "new")
        t.run("put", local2, "Media/Downloads/привет мир.txt")
        t.eq(read(os.path.join(ph.root, "Media", "Downloads", "привет мир.txt")), b"new")
        # Names that need care in an address and in a shell
        for name in ("a #1 100% [x] (y) & z+w = q, 'p'; @!$~.txt", "снимок 📱.bin"):
            data = os.urandom(2000)
            t.run("put", t.write("odd/" + name, data), "Media/Downloads/" + name)
            t.eq(read(os.path.join(ph.root, "Media", "Downloads", name)), data, name)
            t.run("get", "Media/Downloads/" + name, os.path.join(t.work, "back.bin"))
            t.eq(read(os.path.join(t.work, "back.bin")), data, name + " back")
            out, _ = t.run("ls", "Media/Downloads")
            t.has(out, name)
        big = os.urandom(6 * 1024 * 1024 + 7)
        t.run("put", t.write("up/big.bin", big), "Media/big.bin")
        t.eq(read(os.path.join(ph.root, "Media", "big.bin")) == big, True, "6 MB arrive whole")
        t.run("put", t.write("up/empty.bin", b""), "Media/empty.bin")
        t.eq(read(os.path.join(ph.root, "Media", "empty.bin")), b"")
        t.eq([n for n in os.listdir(os.path.join(ph.root, "Media")) if n.startswith(".litebro-upload-")], [], "no upload leftovers")

        t.write("tree/a.txt", "a")
        t.write("tree/sub/b.txt", "bb")
        t.write("tree/sub/deep/c с пробелом.txt", "ccc")
        os.makedirs(os.path.join(t.work, "tree", "hollow"))
        _, err = t.run("put", os.path.join(t.work, "tree"), "Media/copy", code=1)
        t.has(err, "add -r")
        out, _ = t.run("put", os.path.join(t.work, "tree"), "Media/copy", "-r")
        t.has(out, "uploaded Media/copy (3 files, 6 bytes)")
        t.eq(read(os.path.join(ph.root, "Media", "copy", "sub", "deep", "c с пробелом.txt")), b"ccc")
        t.ok(os.path.isdir(os.path.join(ph.root, "Media", "copy", "hollow")), "an empty folder is made too")

        _, err = t.run("put", local, "Media/NoSuchFolder/x.txt", code=4)
        t.has(err, "is not there")
        t.eq([n for n in os.listdir(os.path.join(ph.root, "Media")) if n.startswith(".litebro-upload-")], [], "no upload leftovers")
        _, err = t.run("put", os.path.join(t.work, "no-such-file"), "Media/x.txt", code=1)
        t.has(err, "no such file here")


def test_changes(t):
    with t.phone() as ph:
        media = os.path.join(ph.root, "Media")
        out, _ = t.run("mkdir", "Media/New/Deeper/Папка")
        t.has(out, "made Media/New/Deeper/Папка")
        t.ok(os.path.isdir(os.path.join(media, "New", "Deeper", "Папка")), "nested folders")
        t.run("mkdir", "Media/New")  # there already: fine

        out, _ = t.run("mv", "Media/DCIM/100APPLE/IMG_0001.JPG", "Media/New/first.jpg")
        t.has(out, "moved Media/DCIM/100APPLE/IMG_0001.JPG -> Media/New/first.jpg")
        t.ok(os.path.exists(os.path.join(media, "New", "first.jpg")), "moved")
        t.ok(not os.path.exists(os.path.join(media, "DCIM", "100APPLE", "IMG_0001.JPG")), "gone from the old place")
        t.run("mv", "Media/New/first.jpg", "Media/New/Deeper")  # into a folder
        t.ok(os.path.exists(os.path.join(media, "New", "Deeper", "first.jpg")), "moved into a folder")
        out, _ = t.run("cp", "Media/New/Deeper/first.jpg", "Media/New/Deeper/Папка/копия.jpg")
        t.has(out, "copied ")
        t.ok(os.path.exists(os.path.join(media, "New", "Deeper", "first.jpg")), "the original stays")
        t.eq(read(os.path.join(media, "New", "Deeper", "Папка", "копия.jpg")), read(os.path.join(media, "New", "Deeper", "first.jpg")))
        # Not over another file unless told
        _, err = t.run("mv", "Media/DCIM/100APPLE/IMG_0002.JPG", "Media/New/Deeper/first.jpg", code=1)
        t.has(err, "is there already")
        t.ok(os.path.exists(os.path.join(media, "DCIM", "100APPLE", "IMG_0002.JPG")), "nothing moved")
        second = read(os.path.join(media, "DCIM", "100APPLE", "IMG_0002.JPG"))
        t.run("mv", "Media/DCIM/100APPLE/IMG_0002.JPG", "Media/New/Deeper/first.jpg", "--force")
        t.eq(read(os.path.join(media, "New", "Deeper", "first.jpg")), second)
        t.run("mv", "Media/New/Deeper", "Media/Moved")  # a folder
        t.ok(os.path.isdir(os.path.join(media, "Moved", "Папка")), "a folder moves with what is inside")
        _, err = t.run("mv", "Media/nothing", "Media/x", code=4)
        t.has(err, "404")
        _, err = t.run("mv", "Media/Moved/first.jpg", "Media/NoSuchFolder/x.jpg", code=4)
        t.has(err, "is not there")

        _, err = t.run("rm", "Media/Moved", code=1)
        t.has(err, "rm -r")
        t.ok(os.path.isdir(os.path.join(media, "Moved")), "a folder is not deleted without -r")
        out, _ = t.run("rm", "Media/Moved/first.jpg")
        t.has(out, "deleted Media/Moved/first.jpg")
        t.ok(not os.path.exists(os.path.join(media, "Moved", "first.jpg")), "deleted")
        t.run("rm", "Media/Moved", "-r")
        t.ok(not os.path.exists(os.path.join(media, "Moved")), "the folder is deleted with -r")
        _, err = t.run("rm", "Media/Moved", code=4)
        t.has(err, "404")
        _, err = t.run("rm", "/", code=1)
    with t.phone(read_only=True) as ph:
        local = t.write("ro.txt", "x")
        for args in (("put", local, "Media/ro.txt"), ("mkdir", "Media/RO"), ("rm", "Media/Downloads/Отчёт за ноябрь.pdf"),
                     ("mv", "Media/Downloads/Отчёт за ноябрь.pdf", "Media/x.pdf")):
            _, err = t.run(*args, code=3)
            t.has(err, "refused (403)")
        t.ok(os.path.exists(os.path.join(ph.root, "Media", "Downloads", "Отчёт за ноябрь.pdf")), "read-only keeps the file")


A = jpeg(["picture A"], size=(400, 800))
B = jpeg(["picture B"], size=(300, 650), background=(90, 20, 20))
C = jpeg(["picture C"], size=(300, 650), background=(20, 90, 20))


def later(seconds, action):
    timer = threading.Timer(seconds, action)
    timer.daemon = True
    timer.start()


def test_shot(t):
    # The build that keeps its screen: one question, the screen as it is
    with t.phone() as ph:
        frames = ph.frames
        started = time.time()
        _, err = t.run("shot", os.path.join(t.work, "s.jpg"), "--wait", "2", code=5)
        t.has(err, "no picture in 2 s: the broadcast has only begun")
        t.ok(time.time() - started >= 2, "it waited for the first frame")
        _, err = t.run("shot", "--wait", "0.1234567", code=5)
        t.has(err, "no picture in 0.123457 s")
        frames.screen_changed(A)  # nobody watches: the phone keeps it all the same
        out, err = t.run("shot", os.path.join(t.work, "s.jpg"))
        t.has(out, "s.jpg 400x800 live")
        t.eq(read(os.path.join(t.work, "s.jpg")), A)
        t.lacks(err, "note:")
        frames.screen_changed(B)
        frames.screen_changed(C)  # at once after B: the older build would have lost it
        out, _ = t.run("shot")
        path = out.strip().rsplit(" ", 2)[0][len("shot "):]
        t.ok(os.path.basename(path) == "iphone-shot.jpg" and os.path.exists(path), "the default file: " + path)
        t.eq(read(path), C, "the newest frame, although it came at once after another")
        t.run("shot", "--out", os.path.join(t.work, "o.jpg"))
        t.eq(read(os.path.join(t.work, "o.jpg")), C)
        ph.stop_broadcast()
        # The broadcast is gone and the phone is there: LiteBro pictures its own screen instead, and says so
        out, err = t.run("shot", os.path.join(t.work, "own.jpg"))
        t.has(out, "own.jpg 780x1688 app")
        t.has(err, "note: the screen broadcast does not answer")
        t.eq(read(os.path.join(t.work, "own.jpg")), ph.own_picture())
        ph.app_shot = False  # a build that cannot: the first trouble is the one reported
        _, err = t.run("shot", code=2)
        t.has(err, "refused")
        ph.app_shot = True
        ph.start_broadcast()  # a new broadcast: the extension starts again, with the frames of its own start
        out, _ = t.run("shot", os.path.join(t.work, "s.jpg"))
        t.eq(read(os.path.join(t.work, "s.jpg")), C)
    # The build before: pictures only while somebody watches the stream
    with t.phone(idle=2.0, old_build=True) as ph:
        frames = ph.frames
        # A broadcast that has just begun and a still screen: the phone has nothing to send
        started = time.time()
        _, err = t.run("shot", os.path.join(t.work, "s.jpg"), "--wait", "3", code=5)
        t.has(err, "no picture in 3 s")
        t.ok(time.time() - started >= 3, "it waited (and watched again after the phone ended the stream)")
        # The screen changes while it waits: that picture is live
        frames.on_join = lambda: (setattr(frames, "on_join", None), later(1.0, lambda: frames.screen_changed(A)))
        out, err = t.run("shot", os.path.join(t.work, "s.jpg"), "--wait", "6")
        t.has(out, "s.jpg 400x800 live")
        t.eq(read(os.path.join(t.work, "s.jpg")), A, "the live picture")
        t.lacks(err, "note:")
        # Nobody watched while the screen changed: the phone still holds A, and says nothing about B
        frames.truth = B
        out, err = t.run("shot", os.path.join(t.work, "s.jpg"))
        t.has(out, "400x800 kept")
        t.has(err, "note: this is the picture the phone kept")
        t.eq(read(os.path.join(t.work, "s.jpg")), A, "the kept picture")
        # It changes again while watching: the kept one first, then the news
        frames.on_join = lambda: (setattr(frames, "on_join", None), later(0.3, lambda: frames.screen_changed(B)),
                                  later(0.6, lambda: frames.screen_changed(C)))
        out, err = t.run("shot", os.path.join(t.work, "s.jpg"))
        t.has(out, "300x650 live")
        t.eq(read(os.path.join(t.work, "s.jpg")), C, "the last of the new pictures")
        ph.stop_broadcast()
        _, err = t.run("shot", code=2)
        t.has(err, "refused")
        ph.start_broadcast()  # a new run of the extension has no picture
        _, err = t.run("shot", "--wait", "1", code=5)
    with t.phone() as ph:
        state = json.loads(read(t.state).decode("utf-8"))
        state["screen"] = state["screen"].replace(ph.screen_token, "oldsecret")
        with open(t.state, "w", encoding="utf-8") as f:
            json.dump(state, f)
        _, err = t.run("shot", code=4)
        t.has(err, "404")


def test_watch(t):
    folder = os.path.join(t.work, "watch")
    with t.phone() as ph:
        frames = ph.frames
        frames.screen_changed(A)
        later(2.0, lambda: frames.screen_changed(B))  # late enough for a helper that takes its time to start
        later(4.0, lambda: frames.screen_changed(C))
        time.sleep(0.01)
        out, _ = t.run("watch", folder, "--seconds", "6")
        lines = out.splitlines()
        if len(lines) == 3:  # the helper began before the first change
            t.ok(lines[0].endswith("now"), "the first is the screen now")
            t.eq(read(os.path.join(folder, "frame-001.jpg")), A)
            t.eq(read(os.path.join(folder, "frame-003.jpg")), C)
        t.ok(len(lines) in (2, 3), "the pictures as the screen changed")
        t.eq(read(os.path.join(folder, "frame-%03d.jpg" % len(lines))), C, "the last picture is the last change")
        _, err = t.run("watch", folder, "--seconds", "1", "--until-change", code=5)
        t.has(err, "did not change")
    with t.phone(idle=2.0, old_build=True) as ph:
        frames = ph.frames
        frames.frame, frames.number = A, 1
        frames.on_join = lambda: (setattr(frames, "on_join", None), later(0.5, lambda: frames.screen_changed(B)),
                                  later(1.0, lambda: frames.screen_changed(C)))
        out, _ = t.run("watch", folder, "--seconds", "2.5")
        lines = out.splitlines()
        t.eq(len(lines), 3, "three pictures")
        t.ok(lines[0].endswith("kept"), "the first is the kept one")
        t.eq(read(os.path.join(folder, "frame-001.jpg")), A)
        t.eq(read(os.path.join(folder, "frame-002.jpg")), B)
        t.eq(read(os.path.join(folder, "frame-003.jpg")), C)
        # Until the screen changes
        frames.on_join = lambda: (setattr(frames, "on_join", None), later(0.7, lambda: frames.screen_changed(A)))
        started = time.time()
        out, _ = t.run("watch", folder, "--seconds", "20", "--until-change")
        t.ok(time.time() - started < 15, "it stops at the first change")
        t.eq(read(os.path.join(folder, "frame-002.jpg")), A)
        _, err = t.run("watch", folder, "--seconds", "1.5", "--until-change", code=5)
        t.has(err, "did not change")


def fingers(ph):
    return [e for e in ph.take_events() if e["kind"] == "finger"]


def test_touch(t):
    with t.phone() as ph:
        out, _ = t.run("tap", "0.25", "0.75")
        t.has(out, "tap 0.2500 0.7500 sent, under the finger: UIView")
        e = fingers(ph)
        t.eq([(x["t"], x["x"], x["y"], x["inApp"], x["via"]) for x in e],
             [("down", 0.25, 0.75, True, "app"), ("up", 0.25, 0.75, True, "app")], "a tap inside the app")
        t.ok(0.03 <= e[1]["at"] - e[0]["at"] < 1.0, "the finger stays down for a moment")
        # System-wide, with the options of the request
        out, _ = t.run("tap", "0.5", "0.5", "--system", "--opt", "client=simple", "--opt", "bks=false", "--opt", "index=3",
                       "--opt", "pressure=0.5", "--opt", "sender=0x8000000817319371")
        t.has(out, "system")
        e = fingers(ph)
        t.eq(e[0]["inApp"], False)
        t.eq(e[0]["opts"], {"recipe": "trollvnc", "client": "simple", "bks": False, "index": 3, "pressure": 0.5,
                            "sender": "0x8000000817319371"}, "a system-wide finger names the recipe, and the options change it")
        t.run("tap", "0.5", "0.5", "--system", "--opt", "recipe=none", "--opt", "masks=webkit", "--opt", "radius=5", "--opt", "twist=90")
        t.eq(fingers(ph)[0]["opts"], {"recipe": "none", "masks": "webkit", "radius": 5, "twist": 90})
        t.run("tap", "0.5", "0.5", "--opt", "recipe=trollvnc")
        t.eq(fingers(ph)[0]["opts"], {"inApp": True, "recipe": "trollvnc"}, "the recipe for an in-app finger too")
        # Pixels of a picture
        t.run("tap", "250", "1500", "--of", "1000x2000")
        e = fingers(ph)
        t.eq((e[0]["x"], e[0]["y"]), (0.25, 0.75), "pixels of --of")
        ph.frames.frame, ph.frames.number = A, 1  # 400x800
        t.run("shot", os.path.join(t.work, "p.jpg"))
        t.run("tap", "100", "600")
        e = fingers(ph)
        t.eq((e[0]["x"], e[0]["y"]), (0.25, 0.75), "pixels of the last shot")
        t.run("tap", "1", "1")  # the far corner as a fraction
        t.eq(fingers(ph)[0]["x"], 1.0)
        out, _ = t.run("tap", "0.12345", "0.00015")  # rounded on the number itself, as %.4f does
        t.has(out, "tap 0.1235 0.0001 sent")
        fingers(ph)
        _, err = t.run("tap", "left", "0.5", code=1)
        t.has(err, "not a coordinate")
        _, err = t.run("tap", "0.5", "0.5", "--system", "--opt", "index=-1", code=1)
        t.has(err, "index must be 0..4294967295")
        _, err = t.run("touch", "t=down", "x=0.5", "y=0.5", "identity=5000000000", code=1)
        t.has(err, "identity must be")
        t.eq(fingers(ph), [], "nothing was sent")
        _, err = t.run("tap", "0.5", code=1)

        t.run("hold", "0.1", "0.2", "--ms", "400")
        e = fingers(ph)
        t.eq([x["t"] for x in e], ["down", "up"])
        t.ok(e[1]["at"] - e[0]["at"] >= 0.35, "a long press holds")

        out, _ = t.run("swipe", "0.5", "0.8", "0.5", "0.2", "--steps", "5", "--ms", "200")
        t.has(out, "swipe 0.5000 0.8000 0.5000 0.2000 sent")
        e = fingers(ph)
        t.eq([x["t"] for x in e], ["down"] + ["move"] * 5 + ["up"], "a swipe")
        ys = [x["y"] for x in e]
        t.ok(all(a >= b - 1e-9 for a, b in zip(ys, ys[1:])) and abs(ys[0] - 0.8) < 1e-6 and abs(ys[-1] - 0.2) < 1e-6, "it moves evenly: %r" % ys)
        t.eq((e[-2]["x"], e[-2]["y"]), (0.5, 0.2), "the last step is the end point")
        t.ok(abs(ys[3] - 0.44) < 1e-6, "the third step is at 0.44: %r" % ys)
        t.ok(e[-1]["at"] - e[0]["at"] >= 0.15, "a swipe takes its time")

        # Through the broadcast extension instead of the app
        t.run("tap", "0.5", "0.5", "--via", "screen", "--system")
        t.eq([x["via"] for x in fingers(ph)], ["screen", "screen"])

        out, _ = t.run("touch")
        t.eq(json.loads(out)["available"], True, "what the phone can do")
        t.run("touch", '{"t":"down","x":0.4,"y":0.6,"client":"admin","parentXY":false}')
        e = fingers(ph)
        t.eq((e[0]["x"], e[0]["y"], e[0]["opts"]), (0.4, 0.6, {"client": "admin", "parentXY": False}), "a raw request")
        t.run("touch", "t=up", "x=0.4", "y=0.6", "inApp=true")
        e = fingers(ph)
        t.eq((e[0]["t"], e[0]["inApp"]), ("up", True), "a raw request as key=value")
        _, err = t.run("touch", "{nonsense", code=1)
    with t.phone(control=False) as ph:
        _, err = t.run("tap", "0.5", "0.5", code=3)
        t.has(err, "refused the touch (403)")
        _, err = t.run("type", "x", code=3)
        _, err = t.run("touch", code=3)
        t.eq(ph.take_events(), [], "nothing reached the phone")
    with t.phone(broadcast=False) as ph:
        # A look without the screen address on a build that cannot picture itself: nothing is sent
        ph.app_shot = False
        _, err = t.run("tap", "0.5", "0.5", "--shot", code=1)
        t.has(err, "cannot picture its own screen")
        t.eq(ph.take_events(), [])


def test_look(t):
    for old in (False, True):
        with t.phone(app=True, old_build=old) as ph:
            app = ph.on_event.__self__

            def seen(shot, what):
                # The build that keeps its screen shows the screen at rest. The one before shows the last picture
                # it made, and that can be a frame from the middle of the movement.
                t.eq(read(shot), ph.frames.frame, what + ": the picture the phone made last")
                if not old:
                    t.eq(read(shot), ph.frames.truth, what + ": the screen at rest")

            # The made-up LiteBro: a tap on the address field brings the keyboard
            shot = os.path.join(t.work, "look.jpg")
            out, err = t.run("tap", "0.3", "0.93", "--shot", "--out", shot)
            t.has(out, "tap 0.3000 0.9300 sent" + ("" if old else ", under the finger: UITextField"))
            t.has(out, "look.jpg 591x1280 changed=yes")
            t.eq(app.focus, True, "the field took the tap")
            seen(shot, "after the tap")
            out, _ = t.run("type", "example.com", "--shot", "--out", shot)
            t.has(out, "type 11 characters sent")
            t.has(out, "changed=yes")
            seen(shot, "after the text")
            out, _ = t.run("key", "backspace", "--count", "4", "--shot", "--out", shot)
            t.has(out, "key backspace x4 sent")
            t.eq(app.field, "example")
            seen(shot, "after the backspaces")
            out, _ = t.run("type", ".org", "--enter", "--shot", "--out", shot)
            t.has(out, "type 4 characters and enter sent")
            t.eq(app.url, "https://example.org", "the made-up browser went there")
            seen(shot, "after enter")
            # A tap by the pixels of that picture
            t.run("tap", "150", "1190", "--shot", "--out", shot)
            t.eq(app.focus, True, "the field took the tap by pixels")
            # A system-wide finger does nothing, as on the phone
            time.sleep(0.3)
            out, err = t.run("tap", "0.5", "0.3", "--system", "--shot", "--out", shot)
            t.has(out, "changed=no")
            t.has(err, "did not change")
            t.has(err, "the one kept from before" if old else "the screen as it is")
            seen(shot, "after nothing")
            out, _ = t.run("swipe", "0.5", "0.8", "0.5", "0.3", "--shot", "--out", shot)
            t.has(out, "changed=no")
    with t.phone(app=True) as ph:
        # A broadcast that has only begun: the first look is already the screen
        out, _ = t.run("shot", os.path.join(t.work, "first.jpg"))
        t.has(out, "591x1280 live")
        t.eq(read(os.path.join(t.work, "first.jpg")), ph.frames.truth)
    with t.phone(app=True, old_build=True) as ph:
        # The older build has nothing yet: the first look is the action itself
        out, _ = t.run("tap", "0.3", "0.93", "--shot", "--out", os.path.join(t.work, "first.jpg"))
        t.has(out, "changed=yes")
        t.eq(read(os.path.join(t.work, "first.jpg")), ph.frames.frame)
    for old in (False, True):
        with t.phone(old_build=old) as ph:
            out, err = t.run("tap", "0.5", "0.5", "--shot")
            t.has(out, "shot none changed=no")
            t.has(err, "no picture came")


def test_own(t):
    """LiteBro's own screen, pictured by the app: no screen address and no broadcast."""
    with t.phone(app=True, broadcast=False) as ph:
        app = ph.on_event.__self__
        shot = os.path.join(t.work, "own.jpg")
        out, err = t.run("shot", shot)  # only the files address is known
        t.has(out, "own.jpg 780x1688 app")
        t.lacks(err, "note:")
        t.eq(read(shot), app.own_picture())
        out, _ = t.run("shot", "--app", "--out", shot)
        t.has(out, "780x1688 app")
        # An action and a look: before and after, by the app itself
        out, err = t.run("tap", "0.3", "0.93", "--shot", "--out", shot)
        t.has(out, "tap 0.3000 0.9300 sent, under the finger: UITextField")
        t.has(out, "own.jpg 780x1688 changed=yes app")
        t.eq(app.focus, True)
        t.eq(read(shot), app.own_picture(), "the screen after the tap")
        out, err = t.run("click", "0.5", "0.3", "--shot", "--out", shot)
        t.has(out, "changed=no app")
        t.has(err, "did not change")
        out, _ = t.run("type", "example.org", "--enter", "--shot", "--out", shot)
        t.has(out, "changed=yes app")
        t.eq(app.url, "https://example.org")
        # Pixels of that picture
        t.run("tap", "234", "1570")
        e = [x for x in ph.take_events() if x["kind"] == "finger"]
        t.ok(abs(e[-1]["x"] - 0.3) < 1e-6 and abs(e[-1]["y"] - 1570 / 1688.0) < 1e-6, "pixels of LiteBro's own picture: %r" % e[-1])
        # A button takes LiteBro off the screen: its own picture would show nothing of that
        _, err = t.run("button", "home", "--yes", "--shot", code=1)
        t.has(err, "no screen address yet")
        t.eq([x for x in ph.take_events() if x["kind"] == "button"], [], "the button was not pressed")
    with t.phone(app=True) as ph:
        # Both addresses: the phone's screen by default, LiteBro's own on request
        shot = os.path.join(t.work, "own.jpg")
        out, _ = t.run("shot", shot)
        t.has(out, "591x1280 live")
        out, _ = t.run("shot", shot, "--app")
        t.has(out, "780x1688 app")
        out, _ = t.run("tap", "0.3", "0.93", "--shot", "--app", "--out", shot)
        t.has(out, "changed=yes app")
        # The broadcast stops in the middle of the work: the look goes on with LiteBro's own screen
        ph.stop_broadcast()
        out, err = t.run("key", "backspace", "--shot", "--out", shot)
        t.has(out, "key backspace x1 sent")
        t.has(out, "app")
        t.has(err, "the screen broadcast does not answer")
        _, err = t.run("button", "side", "--yes", "--shot", code=2)
        t.has(err, "refused")
        t.eq([x for x in ph.take_events() if x["kind"] == "button"], [], "the button was not pressed")
    with t.phone(app=True, broadcast=False, control=False):
        _, err = t.run("shot", code=3)
        t.has(err, "refused (403)")
    with t.phone(app=True, broadcast=False, old_build=True):
        _, err = t.run("shot", code=1)
        t.has(err, "cannot picture its own screen")


def test_page(t):
    with t.phone(app=True) as ph:
        app = ph.on_event.__self__
        out, _ = t.run("page")
        t.eq(out.splitlines(), ["url      (the tiles: no page)", "title    ", "loading  no", "tabs     1"])
        _, err = t.run("js", "return document.title", code=1)
        t.has(err, "no page is open")
        # An address as people write it
        out, _ = t.run("open", "example.org")
        t.eq(out.splitlines()[:2], ["url      https://example.org", "title    The page of example.org"])
        t.eq(app.url, "https://example.org")
        t.eq([(e["kind"], e["url"], e["newTab"]) for e in ph.take_events()], [("open", "https://example.org", False)])
        t.run("open", "HTTP://пример.рф/путь страницы?q=1", "--new-tab")
        e = ph.take_events()
        t.eq((e[0]["url"], e[0]["newTab"]), ("http://%D0%BF%D1%80%D0%B8%D0%BC%D0%B5%D1%80.%D1%80%D1%84/%D0%BF%D1%83%D1%82%D1%8C%20%D1%81%D1%82%D1%80%D0%B0%D0%BD%D0%B8%D1%86%D1%8B?q=1", True))
        t.run("open", "https://example.org/")
        out, _ = t.run("page", "--json")
        t.eq(json.loads(out)["url"], "https://example.org/")
        # JavaScript of the page
        ph.take_events()
        out, _ = t.run("js", "return document.title")
        t.eq(out, "The page of example.org\n")
        t.eq([(e["kind"], e["code"]) for e in ph.take_events()], [("js", "return document.title")])
        out, _ = t.run("js", "return", "42")
        t.eq(out, "42\n")
        out, _ = t.run("js", "return document.title", "--json")
        t.eq(json.loads(out), "The page of example.org")
        out, _ = t.run("js", "document.querySelector('a').click()")
        t.eq(out, "null\n")
        # What the page gives back comes out as it is: a text that looks like a date, lists of one and of none,
        # numbers with a fraction
        out, _ = t.run("js", 'return "/Date(1700000000000)/"')
        t.eq(out, "/Date(1700000000000)/\n")
        out, _ = t.run("js", "return [1]")
        t.eq(out, "[1]\n")
        out, _ = t.run("js", "return []")
        t.eq(out, "[]\n")
        out, _ = t.run("js", 'return {"a": [1, 2.5, "x/y", 1.0], "b": null, "c": {"d": true}}')
        t.eq(out, '{"a": [1, 2.5, "x/y", 1.0], "b": null, "c": {"d": true}}\n')
        out, _ = t.run("js", 'return "2026-11-27T10:00:00.000Z"')
        t.eq(out, "2026-11-27T10:00:00.000Z\n")
        code = 'const s = "кавычки \'и\' такие";\nreturn document.body.innerText'
        out, _ = t.run("js", "--file", t.write("page.js", code))
        t.eq(out.splitlines(), ["The page of example.org", "loaded."])
        t.eq(ph.take_events()[-1]["code"], code)
        _, err = t.run("js", "throw new Error(1)", code=1)
        t.has(err, "the page's code failed")
        _, err = t.run("js", code=1)
        # A button of LiteBro itself, without a finger
        out, _ = t.run("tap", "0.3", "0.93")
        t.run("type", "claude.ai")
        ph.take_events()
        out, err = t.run("click", "0.87", "0.93")
        t.has(out, "click 0.8700 0.9300 sent, under the point: UIButton, control: UIButton")
        t.eq(app.url, "https://claude.ai", "the Go button got its action")
        t.eq([(e["kind"], e["control"]) for e in ph.take_events()], [("click", "UIButton")])
        out, err = t.run("click", "0.5", "0.3")
        t.has(out, "control: none")
        t.has(err, "nothing was pressed")
        out, _ = t.run("click", "0.87", "0.93", "--shot", "--out", os.path.join(t.work, "click.jpg"))
        t.has(out, "click 0.8700 0.9300 sent")
        t.has(out, "changed=")
        # Any other command of the phone, as it is
        out, _ = t.run("remote", "state")
        t.eq(json.loads(out)["page"], True)
        out, _ = t.run("remote", "open", "url=https://example.com/", "newTab=true")
        t.eq(json.loads(out)["url"], "https://example.com/")
        out, _ = t.run("remote", "js", '{"code": "return location.href"}')
        t.eq(json.loads(out), {"result": "https://example.com/"})
        _, err = t.run("remote", "dance", code=1)
        t.has(err, "does not know the command dance")
        _, err = t.run("remote", "shot", code=1)
        t.has(err, "iphone shot --app")
        _, err = t.run("open", code=1)
    with t.phone(app=True, control=False):
        for args in (("page",), ("open", "example.org"), ("js", "return 1"), ("click", "0.5", "0.5")):
            _, err = t.run(*args, code=3)
            t.has(err, "refused (403)")
    with t.phone(app=True, old_build=True):
        _, err = t.run("page", code=1)
        t.has(err, "has no page commands")
    with t.phone(app=True) as ph:
        # Fingers that do nothing, as on the user's phone on 2026-11-27: the page commands still do the work
        ph.dead_taps = True
        out, _ = t.run("tap", "0.3", "0.93", "--shot", "--out", os.path.join(t.work, "dead.jpg"))
        t.has(out, "changed=no")
        t.run("open", "example.org")
        t.eq(ph.on_event.__self__.url, "https://example.org")


def test_text(t):
    with t.phone() as ph:
        text = "Привет, мир! 👋 q&a <1> 100% it's"
        out, _ = t.run("type", text)
        t.has(out, "sent")
        t.eq([e["text"] for e in ph.take_events()], [text], "the text as typed")
        t.run("type", "two", "words")
        t.eq([e["text"] for e in ph.take_events()], ["two words"])
        t.run("type", "go", "--enter")
        t.eq([e["text"] for e in ph.take_events()], ["go", "\n"])
        # From a file: any text, whatever the shell would do to it
        hard = 'кавычки "двойные" и \'одинарные\', $HOME `x` %PATH% \\ конец\nвторая строка'
        t.run("type", "--file", t.write("text.txt", hard))
        t.eq([e["text"] for e in ph.take_events()], [hard])
        t.run("key", "backspace", "--count", "3")
        t.eq([e["text"] for e in ph.take_events()], ["\b", "\b", "\b"])
        t.run("key", "enter")
        t.eq([e["text"] for e in ph.take_events()], ["\n"])
        _, err = t.run("key", "escape", code=1)
        _, err = t.run("type", code=1)


def test_button(t):
    with t.phone(app=True) as ph:
        ph.leaves_after = None
        _, err = t.run("button", "home", code=1)
        t.has(err, "takes LiteBro off the screen")
        t.eq(ph.take_events(), [], "nothing is sent without --yes")
        _, err = t.run("button", "volume", "--yes", code=1)
        out, _ = t.run("button", "side", "--yes")
        t.has(out, "button side sent")
        t.eq([(e["kind"], e["button"]) for e in ph.take_events()], [("button", "side")])
        # Home, and a look at what the screen became: the screen server goes on while LiteBro is away
        ph.leaves_after = 0.5
        shot = os.path.join(t.work, "home.jpg")
        out, _ = t.run("button", "home", "--yes", "--shot", "--out", shot)
        t.has(out, "button home sent")
        t.has(out, "changed=yes")
        t.eq([(e["kind"], e["button"]) for e in ph.take_events()], [("button", "home")])
        t.eq(ph.on_event.__self__.screen, "springboard")
        t.eq(read(shot), ph.frames.truth, "the Home screen of iOS")
        # LiteBro is frozen now: its address takes connections and says nothing
        _, err = t.run("tap", "0.5", "0.5", code=2)
        t.has(err, "timeout (LiteBro is not on the screen")
        out, _ = t.run("shot", shot)  # the screen is still shown
        t.has(out, "live")


def pointers(ph):
    return [e for e in ph.take_events() if e["kind"] == "pointer"]


def asked(ph):
    """The requests of virtual devices the phone got: (name, the buttons or the finger it named)."""
    return [(e["name"], e["m"].get("buttons", e["m"].get("down"))) for e in ph.take_events() if e["kind"] == "hid"]


def test_mouse(t):
    """The virtual mouse: a real one to iOS, so its button is a tap where the pointer is, in any app."""
    with t.phone(app=True) as ph:
        app = ph.on_event.__self__
        out, _ = t.run("status")
        t.has(out, "mouse   virtual mouse and keyboard, AssistiveTouch on\n")
        out, _ = t.run("hid")
        t.eq(out, "devices    none made yet\nassistive  on\n", "nothing is made until asked for")
        t.eq(ph.take_events(), [], "asking what there is makes nothing")
        # A tap: the pointer goes to the place, the button goes down and up. The device is made by the first
        # request, so the pointer is sent to its place once more.
        shot = os.path.join(t.work, "mouse.jpg")
        out, err = t.run("tap", "0.3", "0.93", "--mouse", "--shot", "--out", shot)
        t.has(out, "tap 0.3000 0.9300 mouse sent\n")
        t.has(out, "mouse.jpg 591x1280 changed=yes")
        t.eq(err, "", "nothing to note")
        t.eq(app.focus, True, "the field took the click")
        t.eq(read(shot), ph.frames.truth, "the screen after the click")
        events = ph.take_events()
        t.eq([(e["name"], e["m"].get("buttons")) for e in events if e["kind"] == "hid"],
             [("mouse", 0), ("mouse", 0), ("event", 1), ("event", 0)], "the pointer arrives, then the button by events")
        e = [x for x in events if x["kind"] == "pointer"]
        t.eq([(x["t"], x["x"], x["y"], x["via"]) for x in e], [("down", 0.3, 0.93, "app"), ("up", 0.3, 0.93, "app")])
        t.ok(0.03 <= e[1]["at"] - e[0]["at"] < 1.0, "the button stays down for a moment")
        out, _ = t.run("hid")
        t.eq(out, "devices    mouse (0x100000a01)\nassistive  on\n")
        t.eq(json.loads(t.run("hid", "--json")[0])["kinds"], ["mouse", "relative", "touch", "keyboard", "consumer"])
        # What says the button: a report of the mouse itself, or an ordinary mouse beside it
        t.run("tap", "0.5", "0.5", "--mouse", "--opt", "click=report")
        t.eq(asked(ph), [("mouse", 0), ("mouse", 1), ("mouse", 0)], "the button in the mouse's own reports")
        t.run("tap", "0.5", "0.5", "--mouse", "--opt", "click=relative")
        t.eq(asked(ph), [("mouse", 0), ("relative", None), ("relative", None), ("relative", 1), ("relative", 0)],
             "the button of the second mouse, made before it is pressed")
        # A touch screen instead of a mouse: the finger says it all
        t.run("tap", "0.25", "0.75", "--mouse", "--opt", "device=touch", "--opt", "builtIn=true", "--opt", "note= 1", "--opt", "big=Infinity",
              "--opt", "after=1 ", "--opt", "far=[1e400]", "--opt", "none=[NaN]", "--opt", "old=[01]", "--opt", "loose={a:1}",
              "--opt", "long=1" + "0" * 400, "--opt", "fine=[1, 2.5, -3e2]", "--opt", 'word="x"')
        first = [e["m"] for e in ph.events if e["kind"] == "hid"][0]
        t.eq([first.get(k) for k in ("note", "big", "after", "far", "none", "old", "loose", "long")],
             [" 1", "Infinity", "1 ", "[1e400]", "[NaN]", "[01]", "{a:1}", "1" + "0" * 400],
             "a value that is not exactly JSON goes as the text it is")
        t.eq((first.get("fine"), first.get("word")), ([1, 2.5, -300.0], "x"), "and one that is JSON goes as JSON")
        events = ph.take_events()
        t.eq([(e["name"], e["m"].get("down"), e["m"].get("builtIn")) for e in events if e["kind"] == "hid"],
             [("touch", False, True), ("touch", False, True), ("touch", True, True), ("touch", False, True)])
        t.eq([(x["t"], x["x"], x["y"]) for x in events if x["kind"] == "pointer"], [("down", 0.25, 0.75), ("up", 0.25, 0.75)])
        out, _ = t.run("hid")
        t.eq(out, "devices    mouse (0x100000a01), relative (0x100000a02), touch (0x100000a03)\nassistive  on\n")
        # A long press and a drag
        t.run("hold", "0.1", "0.2", "--mouse", "--ms", "400")
        e = pointers(ph)
        t.eq([x["t"] for x in e], ["down", "up"])
        t.ok(e[1]["at"] - e[0]["at"] >= 0.35, "a long press holds")
        out, _ = t.run("swipe", "0.5", "0.8", "0.5", "0.2", "--mouse", "--steps", "5", "--ms", "200")
        t.has(out, "swipe 0.5000 0.8000 0.5000 0.2000 mouse sent")
        e = pointers(ph)
        t.eq([x["t"] for x in e], ["down"] + ["move"] * 5 + ["up"], "a drag")
        ys = [x["y"] for x in e]
        t.ok(abs(ys[0] - 0.8) < 1e-6 and abs(ys[3] - 0.44) < 1e-6 and ys[-2:] == [0.2, 0.2], "it moves evenly to the end point: %r" % ys)
        t.run("swipe", "0.5", "0.8", "0.5", "0.2", "--mouse", "--steps", "2", "--opt", "click=report")
        t.eq(asked(ph), [("mouse", 0), ("mouse", 1), ("mouse", 1), ("mouse", 1), ("mouse", 0)], "the button is held on the way")
        # Pixels of a picture, as for a finger
        t.run("tap", "250", "1500", "--of", "1000x2000", "--mouse")
        e = pointers(ph)
        t.eq((e[0]["x"], e[0]["y"]), (0.25, 0.75), "pixels of --of")
        # The wheel
        out, _ = t.run("scroll", "down", "4", "--x", "0.5", "--y", "0.4")
        t.has(out, "scroll down x4 sent")
        events = ph.take_events()
        t.eq([(e["wheel"], e["pan"]) for e in events if e["kind"] == "wheel"], [(-1, 0)] * 4, "four notches down")
        t.eq([(e["m"].get("x"), e["m"].get("y")) for e in events if e["kind"] == "hid"][0], (0.5, 0.4), "at the point")
        t.run("scroll", "right")
        t.eq([(e["wheel"], e["pan"]) for e in ph.take_events() if e["kind"] == "wheel"], [(0, 1)] * 3)
        out, _ = t.run("scroll", "up", "0000000002")  # the number counts, not how long it is written
        t.has(out, "scroll up x2 sent")
        out, _ = t.run("scroll", "up", "0" * 5000 + "3")
        t.has(out, "scroll up x3 sent")
        out, _ = t.run("scroll", "down", "000")
        t.has(out, "scroll down x1 sent")
        out, _ = t.run("scroll", "left", "12345678901")
        t.has(out, "scroll left x100 sent")
        ph.take_events()
        _, err = t.run("scroll", "up", "2.5", code=1)
        t.has(err, "not a number of notches: 2.5")
        _, err = t.run("scroll", "sideways", code=1)
        t.has(err, "scroll up|down|left|right")
        _, err = t.run("scroll", "up", "--x", "0.5", code=1)
        # The raw requests, answered with what was sent
        out, _ = t.run("touch", "hid=mouse", "x=0.5", "y=0.5")
        answer = json.loads(out)
        t.eq((answer["device"], answer["sent"], answer["result"], answer["service"]), ("mouse", "00004000400000", "0x0", "0x100000a01"))
        t.eq(json.loads(t.run("touch", "hid=relative", "dx=-2", "dy=300", "buttons=1", "wheel=-1")[0])["sent"], "01feff2c01ff")
        t.eq(json.loads(t.run("touch", "hid=relative")[0])["sent"], "000000000000", "the button let go")
        # A long way of the ordinary mouse in small steps, as far as fits in the time
        ph.take_events()
        answer = json.loads(t.run("touch", "hid=relative", "dx=10", "dy=-5", "step=2")[0])
        t.eq((answer["moved"], answer["reports"], answer["sent"]), ({"dx": 10, "dy": -5}, 6, "000000000000"), "five steps and a rest")
        answer = json.loads(t.run("touch", "hid=relative", "dx=-30000", "step=1", "interval=50")[0])
        t.eq((answer["moved"], answer["reports"]), ({"dx": -80, "dy": 0}, 81), "no further than its time lets")
        t.eq(json.loads(t.run("touch", "hid=relative", "step=3")[0])["moved"], {"dx": 0, "dy": 0})
        # A device that goes while it holds a button lets go of it first
        ph.take_events()
        t.run("touch", "hid=mouse", "x=0.5", "y=0.5", "buttons=1")
        t.run("hid", "off", "mouse")
        t.eq([e["t"] for e in pointers(ph)], ["down", "up"], "the button was let go before the mouse went")
        t.run("touch", "hid=mouse", "x=0.5", "y=0.5")
        t.eq(json.loads(t.run("touch", '{"hid":"touch","x":1,"y":0,"down":true,"builtIn":true}')[0])["sent"], "0300ff7f0000")
        t.run("touch", "hid=touch", "builtIn=true")
        out, err = t.run("touch", "hid=dance", code=1)
        t.has(out, '"error":"hid: mouse, relative, touch, event, scroll, keyboard, consumer, state, services, off, assistive"')
        t.has(err, "answered with an error")
        out, _ = t.run("hid", "services")
        t.ok(any(x["class"] == "AppleMultitouchDevice" for x in json.loads(out)["services"]), "every input device of the phone")
        ph.take_events()
        # The devices go when asked
        out, _ = t.run("hid", "off", "relative")
        t.eq(out, "removed    relative\n")
        out, _ = t.run("hid", "off")
        t.eq(out, "removed    mouse, touch\n")
        out, _ = t.run("hid", "off")
        t.eq(out, "removed    nothing\n")
        _, err = t.run("hid", "off", "banana", code=1)
        t.has(err, "the phone could not do it: device: mouse, relative, touch, keyboard, consumer")
        _, err = t.run("hid", "dance", code=1)
        t.has(err, "hid [state|services]")
        ph.take_events()
        _, err = t.run("tap", "0.5", "0.5", "--mouse", "--opt", "click=twice", code=1)
        t.has(err, "click=event, click=report or click=relative")
        _, err = t.run("tap", "0.5", "0.5", "--mouse", "--opt", "device=pen", code=1)
        t.has(err, "device=mouse (a mouse that names its place) or device=touch")
        t.eq(ph.take_events(), [], "nothing was sent")
    with t.phone(app=True) as ph:
        app = ph.on_event.__self__
        # Without AssistiveTouch an iPhone has no pointer: the mouse is made and nothing follows it
        out, _ = t.run("hid", "assistive", "off")
        t.eq(out, "assistive  off (was on)\n")
        t.eq(ph.assistive, False)
        out, _ = t.run("status")
        t.has(out, "mouse   virtual mouse and keyboard, AssistiveTouch off (the mouse taps only with it on: iphone hid assistive on)")
        out, _ = t.run("hid")
        t.has(out, "assistive  off: an iPhone has a pointer only with AssistiveTouch on (iphone hid assistive on)")
        out, err = t.run("tap", "0.3", "0.93", "--mouse", "--shot", "--out", os.path.join(t.work, "none.jpg"))
        t.has(out, "changed=no")
        t.has(err, "AssistiveTouch is off on the phone")
        t.eq(app.focus, False, "nothing was tapped")
        # The broadcast extension cannot reach the switch; the app can
        _, err = t.run("hid", "assistive", "on", "--via", "screen", code=1)
        t.has(err, "did not take the switch (the screen broadcast cannot reach it")
        out, _ = t.run("hid", "assistive", "on")
        t.eq(out, "assistive  on (was off)\n")
        _, err = t.run("hid", "assistive", code=1)
        ph.take_events()
        # Through the screen broadcast: it answers in any app. Its button is an ordinary mouse beside the first.
        ph.leaves_after = 0.3
        t.run("button", "home", "--yes")
        time.sleep(0.8)
        _, err = t.run("tap", "0.5", "0.5", "--mouse", code=2)  # LiteBro is frozen: its address says nothing
        t.eq(app.screen, "springboard")
        ph.take_events()
        shot = os.path.join(t.work, "back.jpg")
        out, _ = t.run("tap", "0.18", "0.35", "--mouse", "--via", "screen", "--shot", "--out", shot)
        t.has(out, "tap 0.1800 0.3500 mouse sent")
        t.has(out, "changed=yes")
        events = ph.take_events()
        t.eq([(e["name"], e["via"]) for e in events if e["kind"] == "hid"],
             [("mouse", "screen"), ("mouse", "screen"), ("relative", "screen"), ("relative", "screen"), ("relative", "screen"), ("relative", "screen")])
        t.eq(app.screen, "start", "the click on LiteBro's icon opened it again, as it was left")
        out, _ = t.run("status")
        t.has(out, "files   ok")
        out, _ = t.run("hid", "--via", "screen")
        t.eq(out, "devices    mouse (0x100000b01), relative (0x100000b02)\nassistive  on\n", "the extension has its own devices")
        out, _ = t.run("hid")
        t.eq(out, "devices    none made yet\nassistive  on\n", "LiteBro's own went when it left the screen")
    with t.phone() as ph:
        # The kernel refuses the device: the phone says what opening its maker gave
        ph.hid_refused = "0xe00002c1"
        _, err = t.run("tap", "0.5", "0.5", "--mouse", code=1)
        t.has(err, "the phone could not do it: the kernel did not make the device (opening the kernel's maker of devices "
                   "gave 0xe00002c1: not privileged, the right is not in this build's signature)")
        out, _ = t.run("touch", "hid=mouse", code=1)
        t.eq(json.loads(out), {"device": "mouse", "error": "the kernel did not make the device", "open": "0xe00002c1"})
        # The extension's sandbox may refuse where the app is let
        ph.hid_refused, ph.hid_screen = None, False
        _, err = t.run("tap", "0.5", "0.5", "--mouse", "--via", "screen", code=1)
        t.has(err, "0xe00002e2: not permitted, the sandbox of this build does not let it")
        t.run("tap", "0.5", "0.5", "--mouse")
    with t.phone(connect=False) as ph:
        # The build before the virtual devices: it takes the request for nothing and says so
        ph.hid = False
        out, _ = t.run("connect", "--files", ph.files_url, "--screen", ph.screen_url)
        t.has(out, "mouse   not in this build of LiteBro")
        _, err = t.run("tap", "0.5", "0.5", "--mouse", code=1)
        t.has(err, "this build of LiteBro has no virtual mouse and keyboard")
        _, err = t.run("hid", code=1)
        t.has(err, "has no virtual mouse and keyboard")
        _, err = t.run("type", "abc", "--hid", "--via", "screen", code=1)
        t.eq([e for e in ph.take_events() if e["kind"] != "hid"], [], "nothing came of it")
    with t.phone(control=False) as ph:
        _, err = t.run("tap", "0.5", "0.5", "--mouse", code=3)
        t.has(err, "refused the touch (403)")
        out, _ = t.run("status")
        t.lacks(out, "mouse   ")


def test_keys(t):
    """The virtual keyboard and system keys: typing into whatever has the focus, Cmd+H, the volume."""
    with t.phone(app=True) as ph:
        app = ph.on_event.__self__
        t.run("tap", "0.3", "0.93")  # the address field takes the keyboard
        ph.take_events()
        shot = os.path.join(t.work, "keys.jpg")
        out, err = t.run("type", "Example.com/a?b=1", "--hid", "--shot", "--out", shot)
        t.has(out, "type 17 characters by the keyboard sent\n")
        t.has(out, "changed=yes")
        t.eq(err, "note: the virtual keyboard stays attached for 30 s after its last key, and the on-screen keyboard is "
                  "hidden meanwhile (iphone hid off removes it now).\n")
        t.eq(app.field, "Example.com/a?b=1", "typed by the keys")
        e = [x for x in ph.take_events() if x["kind"] == "hid"]
        t.eq([(x["name"], x["m"]) for x in e], [("keyboard", {"hid": "keyboard", "text": "Example.com/a?b=1"})])
        out, _ = t.run("hid")
        t.eq(out, "devices    keyboard (0x100000a01)\nassistive  on\n")
        # Keys by name, chords, a count
        out, _ = t.run("key", "backspace", "--hid", "--count", "5")
        t.has(out, "key backspace x5 by the keyboard sent")
        t.eq(app.field, "Example.com/")
        t.eq([(e["m"]["usages"], e["m"]["modifiers"]) for e in ph.take_events() if e["kind"] == "hid"], [([0x2A], 0)] * 5)
        t.run("type", "x", "--hid", "--enter")
        t.eq(app.url, "https://Example.com/x", "enter opened what was typed")
        ph.take_events()
        for chord, usages, modifiers in (("cmd+space", [0x2C], 8), ("Ctrl+Alt+Shift+F12", [0x45], 7), ("esc", [0x29], 0),
                                         ("cmd+shift+3", [0x20], 10), ("left", [0x50], 0), ("cmd+[", [0x2F], 8), ("shift", [], 2)):
            out, _ = t.run("key", chord, "--hid")
            t.has(out, "key %s x1 by the keyboard sent" % chord.lower())
            t.eq([(e["m"]["usages"], e["m"]["modifiers"]) for e in ph.take_events() if e["kind"] == "hid"], [(usages, modifiers)], chord)
        t.run("key", "tab", "--hid", "--ms", "300")
        t.eq([e["m"].get("ms") for e in ph.take_events() if e["kind"] == "hid"], [300])
        _, err = t.run("key", "cmd+h+j", "--hid", code=1)
        t.has(err, "one key in a chord")
        _, err = t.run("key", "enter", "--hid", "--count", "5000000000", code=1)  # a whole number is one of 32 bits
        t.has(err, "--count takes a number")
        _, err = t.run("key", "enter", "--hid", "--count", "1_0", code=1)
        t.has(err, "--count takes a number")
        _, err = t.run("key", "enter", "--hid", "--count", "+", code=1)
        out, _ = t.run("key", "enter", "--hid", "--count", "0" * 30 + "2")  # zeros in front do not make it a longer number
        t.has(out, "key enter x2 by the keyboard sent")
        out, _ = t.run("key", "enter", "--hid", "--count", " +2 ")
        t.has(out, "key enter x2 by the keyboard sent")
        ph.take_events()
        _, err = t.run("key", "f13", "--hid", code=1)
        t.has(err, "no such key: f13")
        _, err = t.run("key", "escape", code=1)
        t.has(err, "key <chord> --hid")
        _, err = t.run("key", "enter", "--via", "screen", code=1)
        # Text a keyboard has no keys for
        t.run("tap", "0.3", "0.93")
        ph.take_events()
        out, err = t.run("type", "Привет, world! 👋\tok", "--hid")
        t.has(out, "type 12 characters by the keyboard sent")
        t.has(err, "note: the characters that have no key on a US keyboard were left out.")
        t.eq(app.field, ", world! \tok")
        _, err = t.run("type", "Привет", "--hid", code=1)
        t.has(err, "nothing to type")
        _, err = t.run("type", "abc", "--via", "screen", code=1)
        t.has(err, "--via goes with --hid")
        ph.take_events()
        # A long text goes in pieces the phone types within its time
        long = "".join("abcdefghij"[i % 10] for i in range(205))
        t.run("type", "--file", t.write("long.txt", long + "\r\nend"), "--hid")
        e = [x["m"]["text"] for x in ph.take_events() if x["kind"] == "hid"]
        t.eq([len(x) for x in e], [80, 80, 49], "pieces of 80")
        t.eq("".join(e), long + "\nend", "a line end of two characters is one enter")
        # The keyboard goes by itself when unused (it hides the on-screen keyboard while attached)
        out, _ = t.run("touch", "hid=keyboard", "usages=[41]", "keep=1")
        t.eq(json.loads(out)["keptFor"], 1)
        time.sleep(1.6)
        out, _ = t.run("hid")
        t.eq(out, "devices    none made yet\nassistive  on\n", "the keyboard went after its time")
        t.run("key", "esc", "--hid")
        out, _ = t.run("hid", "off", "keyboard")
        t.eq(out, "removed    keyboard\n")
        # A request that names nothing to press makes no keyboard (it would stay attached with nothing to remove it)
        out, err = t.run("touch", "hid=keyboard", code=1)
        t.has(out, '"error":"text, or usages and modifiers"')
        t.eq(t.run("hid")[0], "devices    none made yet\nassistive  on\n")
        # Slow keys: no more of them in a request than fit in its time, the rest is said back
        answer = json.loads(t.run("touch", "hid=keyboard", "text=" + "a" * 120, "ms=100")[0])
        t.eq((answer["typed"], answer["skipped"], answer["rest"]), (32, 0, 88))
        t.run("hid", "off")
        ph.take_events()
        # System keys
        out, err = t.run("button", "volup", "--hid")
        t.has(out, "button volup by the keys sent")
        t.eq([e["usage"] for e in ph.take_events() if e["kind"] == "consumer"], [0xE9])
        t.run("button", "mute", "--hid")
        t.run("button", "0xEA", "--hid")
        t.eq([e["usage"] for e in ph.take_events() if e["kind"] == "consumer"], [0xE2, 0xEA])
        _, err = t.run("button", "home", "--hid", code=1)
        t.has(err, "button home takes LiteBro off the screen")
        _, err = t.run("button", "547", "--hid", code=1)
        t.has(err, "takes LiteBro off the screen")
        _, err = t.run("button", "volume", "--hid", code=1)
        t.has(err, "button home|side|volup|voldown|mute --hid")
        _, err = t.run("button", "volup", code=1)
        _, err = t.run("key", "cmd+h", "--hid", code=1)
        t.has(err, "cmd+h is the Home screen: it takes LiteBro off the screen")
        t.eq([e for e in ph.take_events() if e["kind"] != "hid"], [], "nothing was sent without --yes")
        # Home by the keys, and a look at what the screen became
        ph.leaves_after = None
        shot = os.path.join(t.work, "home.jpg")
        out, _ = t.run("key", "cmd+h", "--hid", "--yes", "--shot", "--out", shot)
        t.has(out, "key cmd+h x1 by the keyboard sent")
        t.has(out, "changed=yes")
        t.eq(app.screen, "springboard")
        t.eq(read(shot), ph.frames.truth, "the Home screen of iOS")
        app.screen = "start"
        app.changed()
        time.sleep(0.4)
        out, _ = t.run("button", "home", "--hid", "--yes", "--via", "screen")
        t.has(out, "button home by the keys sent")
        t.eq(app.screen, "springboard", "the Home key of the extension's own device")
        t.eq([(e["usage"], e["via"]) for e in ph.take_events() if e["kind"] == "consumer"], [(0x40, "screen")])
        # The extension holds its own keyboard: the note names the side that removes it
        _, err = t.run("key", "esc", "--hid", "--via", "screen")
        t.has(err, "(iphone hid off --via screen removes it now).")
        out, _ = t.run("hid", "off", "--via", "screen")
        t.eq(out, "removed    keyboard, consumer\n")
        app.screen = "start"
        out, _ = t.run("button", "0x223", "--hid", "--yes")
        t.eq(app.screen, "springboard", "AC Home by its number")


def test_install(t):
    own = mock_phone.OWN_BUILD
    gh = mock_phone.FakeGitHub()
    env = {"LITEBRO_GITHUB_API": gh.url, "GH_TOKEN": gh.TOKEN}
    try:
        with t.phone() as ph:
            # The phone installs by itself only LiteBro's own build: the draft release "ios" is seen with the
            # owner's token, and the phone gets the signed address GitHub redirects the download to
            out, _ = t.run("install", env=env)
            t.has(out, "asked the phone to install LiteBro-PC-install.tipa of the draft release ios")
            t.has(out, "TrollStore opens on the phone")
            t.eq([x["url"] for x in ph.take_events() if x["kind"] == "install"], [own])
            t.eq([a for a in gh.asked if a[0].endswith("/assets/7")][-1][2], "application/octet-stream")
            t.eq(all(a[1] == "token " + gh.TOKEN for a in gh.asked), True, "the token went with every request to the API")
            time.sleep(0.9)  # TrollStore put the build in LiteBro's place: the old addresses are gone
            _, err = t.run("ls", code=2)
            t.has(err, "refused")
        with t.phone() as ph:
            ph.installs = False
            t.run("install", "--latest", env=env)
            t.eq([x["url"] for x in ph.take_events()], [own])
            # A token that cannot see drafts: the build is not public, nothing is asked of the phone
            _, err = t.run("install", env=dict(env, GH_TOKEN="someone-else"), code=4)
            t.has(err, "draft release")
            gh.asset = False
            _, err = t.run("install", env=env, code=4)
            t.has(err, "LiteBro-PC-install.tipa")
            gh.asset = True
            t.eq(ph.take_events(), [], "the phone was not asked")
            # The phone itself takes no other address: the old public one, another repository, another file
            for bad in ["https://github.com/ronanime-arch/LiteBro/releases/download/ios/LiteBro-PC-install.tipa",
                        own.replace("1392621808", "1392621809"),
                        own.replace("filename%3DLiteBro-PC-install.tipa", "filename%3DOther.tipa"),
                        own.replace("https://release-assets.githubusercontent.com/", "https://release-assets.githubusercontent.com.evil/"),
                        own.replace("1392621808/", "1392621808/x/")]:
                t.eq(mock_phone.is_own_build(bad), False, bad)
            # Any other build goes to the phone as a file, into LiteBro's own folder of the Files app
            build = os.urandom(300 * 1024 + 11)
            local = t.write("builds/LiteBro PR.tipa", build)
            out, _ = t.run("install", local)
            app = "Containers/Data/Application/0B9D7C2E-AAAA-4BBB-8CCC-DDDDEEEEFFFF"
            t.has(out, "uploaded %s/Documents/LiteBro PR.tipa (%d bytes)" % (app, len(build)))
            t.has(out, "TrollStore, Install")
            t.eq(read(os.path.join(ph.root, *app.split("/"), "Documents", "LiteBro PR.tipa")) == build, True, "the build is in LiteBro's folder")
            t.eq(ph.take_events(), [], "the phone was not asked to install it")
            # The log does not say where LiteBro lives: its folder is found by its name
            os.remove(os.path.join(ph.root, "Media", "LiteBro-Debug", "log.txt"))
            t.run("install", local)
            _, err = t.run("install", os.path.join(t.work, "none.tipa"), code=1)
            t.has(err, "no such file here")
            _, err = t.run("install", local, local, code=1)
            # TrollStore's URL scheme is off: the command would open the system Magnifier, and the phone says so
            ph.magnifier = True
            _, err = t.run("install", env=env, code=3)
            t.has(err, "Magnifier")
            t.has(err, "URL Scheme")
            t.eq(ph.take_events(), [])
        with t.phone(whole=False) as ph:
            # The Browser build: the whole-phone build is another kind, so it is not put over it without a word
            _, err = t.run("install", env=env, code=1)
            t.has(err, "LiteBro-Browser.tipa")
            t.has(err, "--whole-phone")
            t.eq(ph.take_events(), [], "the phone was not asked")
            ph.installs = False
            out, _ = t.run("install", "--whole-phone", env=env)
            t.has(out, "asked the phone to install")
            ph.take_events()
            # The build that shares only LiteBro's folder: the file goes to its top
            local = t.write("builds/y.tipa", b"y" * 10)
            out, _ = t.run("install", local)
            t.has(out, "uploaded y.tipa (10 bytes)")
            t.eq(read(os.path.join(ph.root, "y.tipa")), b"y" * 10)
        with t.phone(control=False) as ph:
            _, err = t.run("install", env=env, code=3)
            t.has(err, "refused the install (403)")
    finally:
        gh.close()


def test_wait(t):
    with t.phone() as ph:
        out, _ = t.run("wait", "--seconds", "5")
        t.has(out, "files answers")
        out, _ = t.run("wait", "screen", "--seconds", "5")
        t.has(out, "screen answers")
        ph.suspend()
        _, err = t.run("wait", "files", "--seconds", "1", code=2)
        t.has(err, "did not answer in 1 s")
        later(1.5, ph.resume)
        started = time.time()
        out, _ = t.run("wait", "files", "--seconds", "30")
        t.has(out, "files answers")
        t.ok(time.time() - started < 20, "it returns as soon as the phone is back")


TESTS = [test_help_and_misuse, test_connect, test_key, test_status, test_listing, test_reading, test_get, test_put, test_changes,
         test_shot, test_watch, test_touch, test_look, test_own, test_page, test_text, test_button, test_mouse, test_keys,
         test_install, test_wait]


def main():
    if len(sys.argv) < 2:
        raise SystemExit(__doc__)
    t = T(sys.argv[1])
    wanted = sys.argv[2:]
    failed = []
    try:
        for test in TESTS:
            name = test.__name__[5:]
            if wanted and not any(w in name for w in wanted):
                continue
            started = time.time()
            try:
                test(t)
                print("ok    %-18s %5.1f s" % (name, time.time() - started), flush=True)
            except Exception as e:
                failed.append(name)
                print("FAIL  %-18s %5.1f s" % (name, time.time() - started), flush=True)
                if isinstance(e, Wrong):
                    frame = traceback.extract_tb(e.__traceback__)[1]
                    print("  line %d: %s\n  %s" % (frame.lineno, frame.line, str(e).replace("\n", "\n  ")), flush=True)
                else:
                    print("  " + traceback.format_exc().replace("\n", "\n  ") + "\n  " + t.last.replace("\n", "\n  "), flush=True)
    finally:
        shutil.rmtree(t.work, ignore_errors=True)
    if failed:
        print("\n%d failed: %s" % (len(failed), ", ".join(failed)))
        return 1
    print("\nall passed (%s)" % sys.argv[1])
    return 0


if __name__ == "__main__":
    sys.exit(main())
