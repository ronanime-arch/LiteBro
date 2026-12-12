#!/usr/bin/env python3
# iphone.py - the user's iPhone from a computer in the same Wi-Fi, through LiteBro for iOS
# ("Access from PC"): files, pictures of the screen, taps and text, builds.
# Python 3.8+, no packages. The same commands and output as iphone.ps1 beside it.
import base64
import datetime
import fnmatch
import hashlib
import hmac
import http.client
import json
import os
import plistlib
import select
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unicodedata
import urllib.parse
import xml.etree.ElementTree as ET

HELP = """iphone - the user's iPhone through LiteBro for iOS. Addresses come from the phone: LiteBro,
menu "...", "Access from PC" (files: port 8080 or 8082-8089, screen: port 8081).

  connect <key>                the key from the phone ("Full access for Claude", litebro-cloud:...): works the
                               addresses out of it, finds the phone in this network, else goes through the cloud
                               (--lan: only this network; --cloud: only the cloud). The key is kept: later
                               "connect" alone finds the phone again (new IP, cloud or home)
  connect <url> [<url>]        remember the files and/or screen address and check them
                               (or --files <url> --screen <url> to say which is which)
  status                       what answers now: files, taps, screen, the app's build
  wait [files|screen] [--seconds 120]      until the address answers
  forget                       drop the remembered addresses

  ls [path] [--json]           a folder of the phone (paths start at the shared root)
  tree [path] [--depth 2] [--max 1000]
  find <path> <pattern> [--depth 6] [--max 200]     names by a wildcard, e.g. "*.mov"
  du [path]                    sizes of what is inside
  cat <path> [--tail N] [--head N]        a text file
  plist <path>                 a property list (binary too) as JSON
  apps [filter] [--groups]     data folders of the apps with their bundle ids
  get <remote> [local] [-r]    download a file (a folder with -r)
  put <local> <remote> [-r]    upload
  mkdir <remote>   rm <remote> [-r]   mv <from> <to> [--force]   cp <from> <to> [--force]

  shot [file] [--wait 12]      a picture of the phone's screen (needs the broadcast)
  shot [file] --app            a picture of LiteBro's own screen, made by the app: no broadcast needed
                               (shot alone gives it too when the screen address is not set or does not answer)
  watch [dir] [--seconds 10] [--until-change]       pictures as the screen changes

  page [--json]                what LiteBro shows: the address, the title, whether it is loading
  open <address> [--new-tab] [--wait 20]   open an address in LiteBro on the phone
  js <code> | --file <file> [--timeout 20] JavaScript in the page: the body of an async function, its return comes back
  click <x> <y>                press a button or a switch of LiteBro itself at a point (not what a page draws)
  remote <name> [json | key=value ...]     any other test command of the phone, as it is

  tap <x> <y>                  a tap inside LiteBro; x y are 0..1 or pixels of the last shot
  hold <x> <y> [--ms 800]      a long press
  swipe <x1> <y1> <x2> <y2> [--ms 300] [--steps 12]
  type <text> [--enter]        text into the focused field of LiteBro (--file <file>: any text)
  key backspace|enter [--count N]
  button home|side --yes       a button of the phone (takes LiteBro off the screen)
  touch [json | key=value ...] [--via app|screen]    the raw request; alone: what the phone can do
    for tap, hold, swipe, type, key, click, button: --shot [--out file] looks at the screen after the action
    (without the screen address, or with --app: at LiteBro's own screen; a button needs the screen address);
    for tap, hold, swipe: --system sends a system-wide finger, --opt key=value passes an option of the
    touch request (recipe, masks, sender, ...), --of WxH says what the pixels are of

  The virtual mouse and keyboard: devices the phone makes for itself and takes for real ones. The button of
  a mouse is a tap where the pointer is, in any app; an iPhone has the pointer only with AssistiveTouch on.
  tap, hold, swipe ... --mouse   the same gestures by the mouse (--opt device=touch: by a touch screen;
                               --opt click=event|report|relative: what says the button)
  scroll up|down|left|right [N] [--x X --y Y]      the wheel of the mouse, N notches (3), at a point
  type <text> --hid            the text by the keys of a US keyboard, into whatever has the focus
  key <chord> --hid [--count N]            cmd+h (Home, with --yes), cmd+space, enter, esc, tab, left, f5 ...
  button home|side|volup|voldown|mute --hid        a system key (home and side with --yes)
  hid [state|services]         what is made and whether AssistiveTouch is on (services: every input device)
  hid off [device]             remove the devices (a keyboard hides the on-screen one while attached)
  hid assistive on|off         the switch of AssistiveTouch
    --via screen sends any of these through the screen broadcast, which answers in any app

  log [--tail 60] [--launch]   LiteBro's own log on the phone (--launch: the last launch, and the one before
                               it when that one did not finish)
  install                      TrollStore installs LiteBro's build from the draft release "ios" (not public: needs
                               a GitHub token of the owner, GH_TOKEN, GITHUB_TOKEN or gh signed in): the whole-phone
                               LiteBro.tipa; over the Browser build only with --whole-phone
  install <file.tipa>          put another build into LiteBro's folder on the phone, to open with TrollStore by hand

Exit codes: 0 done, 1 wrong use, 2 the phone does not answer, 3 the phone refused (403),
4 not found (404), 5 no picture."""

STATE = os.environ.get("LITEBRO_IPHONE_STATE") or os.path.join(os.path.expanduser("~"), ".litebro-iphone.json")
try:
    TIMEOUT = float(os.environ.get("LITEBRO_IPHONE_TIMEOUT") or 8)  # seconds to wait for an answer
except ValueError:
    TIMEOUT = 8.0
REFUSED = "refused (nothing listens there: access is closed, its time is over, or the broadcast is not running)"
SILENT = "timeout (LiteBro is not on the screen, or the phone is asleep, in another network, or the address is wrong)"
# The build LiteBro on the phone takes for an install asked from a computer (FileShare.isOwnBuild): this file
# of the draft release "ios", by the signed address GitHub gives for an hour to a download with a token
OWN_REPO = "ronanime-arch/LiteBro"
OWN_FILE = "LiteBro-PC-install.tipa"
LOGS = ["Media/LiteBro-Debug/log.txt", "Debug/log.txt"]


class Fail(Exception):
    def __init__(self, code, text, refused=False):
        Exception.__init__(self, text)
        self.code = code
        self.refused = refused  # nothing listens at the address, while the phone itself is there


def out(text=""):
    sys.stdout.write(text + "\n")
    sys.stdout.flush()


def note(text):
    sys.stderr.write(text + "\n")
    sys.stderr.flush()


# --- arguments ---

def parse(argv, flags=(), options=(), many=()):
    """Positional arguments, --flags without a value, --options with one, --many that repeat."""
    pos, opt = [], {}
    i = 0
    while i < len(argv):
        a = argv[i]
        name = a[2:] if a.startswith("--") else ("recursive" if a == "-r" else None)
        if name is None or a == "--":
            pos.append(a)
        elif name in flags:
            opt[name] = True
        elif name in options or name in many:
            if i + 1 >= len(argv):
                raise Fail(1, "--%s needs a value" % name)
            i += 1
            if name in many:
                opt.setdefault(name, []).append(argv[i])
            else:
                opt[name] = argv[i]
        else:
            raise Fail(1, "unknown option %s (see: iphone help)" % a)
        i += 1
    return pos, opt


def number(opt, name, default, kind=float):
    if name not in opt:
        return default
    try:
        if kind is int:
            # A whole number as both helpers read it: a sign and the digits 0-9, within 32 bits
            text = opt[name].strip(" \t\n\r\x0b\x0c")
            sign = text[:1] if text[:1] in ("+", "-") else ""
            digits = text[len(sign):]
            if not (digits.isascii() and digits.isdigit()):
                raise ValueError(text)
            digits = digits.lstrip("0") or "0"  # (zeros in front do not make it a longer number)
            value = int(sign + digits) if len(digits) <= 10 else 2 ** 31
            if not -2 ** 31 <= value < 2 ** 31:
                raise ValueError(text)
            return value
        return kind(opt[name])
    except ValueError:
        raise Fail(1, "--%s takes a number" % name)


# --- the remembered addresses ---

def load_state():
    try:
        with open(STATE, "r", encoding="utf-8") as f:
            s = json.load(f)
        return s if isinstance(s, dict) else {}
    except (OSError, ValueError):
        return {}


def save_state(s):
    with open(STATE, "w", encoding="utf-8") as f:
        json.dump(s, f, indent=1)
    try:
        os.chmod(STATE, 0o600)  # the address is the password
    except OSError:
        pass


class Server:
    """One of the phone's two addresses: http://host:port/<secret>/"""

    def __init__(self, url, timeout=None):
        u = urllib.parse.urlsplit(url.strip())
        if u.scheme != "http" or not u.hostname or not u.path.strip("/"):
            raise Fail(1, "not an address of the phone: %s (it looks like http://192.168.1.23:8080/<secret>/)" % url)
        self.host = u.hostname
        self.port = u.port or 80
        self.base = "/" + u.path.strip("/").split("/")[0] + "/"  # the secret; a pasted .../stream still works
        self.url = "http://%s:%d%s" % (self.host, self.port, self.base)
        self.timeout = min(timeout, TIMEOUT) if timeout else TIMEOUT
        self.conn = None

    def path(self, rel):
        parts = [p for p in rel.replace("\\", "/").split("/") if p]
        return self.base + "/".join(urllib.parse.quote(p, safe="") for p in parts)

    def close(self):
        if self.conn:
            try:
                self.conn.close()
            except OSError:
                pass
        self.conn = None

    def open(self, method, path, body=None, headers=None, timeout=None):
        """Sends a request and returns the open answer; a connection the phone closed meanwhile is made again."""
        for attempt in (0, 1):
            fresh = self.conn is None
            try:
                if fresh:
                    self.conn = http.client.HTTPConnection(self.host, self.port, timeout=timeout or self.timeout)
                elif self.conn.sock:
                    self.conn.sock.settimeout(timeout or self.timeout)
                if hasattr(body, "seek"):
                    body.seek(0)
                self.conn.request(method, path, body=body, headers=headers or {})
                return self.conn.getresponse()
            except ConnectionRefusedError:
                self.close()
                raise Fail(2, "no answer from %s:%d: %s" % (self.host, self.port, REFUSED), refused=True)
            except (socket.timeout, TimeoutError):
                self.close()
                raise Fail(2, "no answer from %s:%d: %s" % (self.host, self.port, SILENT))
            except (http.client.HTTPException, OSError) as e:
                self.close()
                if fresh or attempt:
                    raise Fail(2, "no answer from %s:%d: %s" % (self.host, self.port, e))

    def request(self, method, path, body=None, headers=None, timeout=None):
        r = self.open(method, path, body, headers, timeout)
        try:
            data = r.read()
        except (http.client.HTTPException, OSError) as e:
            self.close()
            raise Fail(2, "the answer from %s:%d broke off: %s" % (self.host, self.port, e))
        if r.will_close:
            self.close()
        return r.status, r, data


def nfc(name):
    """A name from the phone in the form people type: iOS stores names decomposed, and finds them in either form."""
    return unicodedata.normalize("NFC", name)


def need(kind):
    url = load_state().get(kind)
    if not url:
        raise Fail(1, "no %s address yet: iphone connect <address from the phone>" % kind)
    return Server(url)


def check(status, what, ok=(200, 201, 204, 206, 207)):
    if status in ok:
        return
    if status == 403:
        raise Fail(3, "%s: the phone refused (403)" % what)
    if status == 404:
        raise Fail(4, "%s: not found (404)" % what)
    raise Fail(1, "%s: the phone answered %d" % (what, status))


# --- files ---

DAV = "{DAV:}"


def propfind(server, rel, depth=1):
    """The folder itself first, then what is inside: name, dir, size, modified (UTC, ISO)."""
    status, _, data = server.request("PROPFIND", server.path(rel), headers={"Depth": str(depth)})
    check(status, rel or "/")
    try:
        root = ET.fromstring(data)
    except ET.ParseError:
        raise Fail(1, "the phone's answer for %s is not a WebDAV listing" % (rel or "/"))
    entries = []
    for r in root.findall(DAV + "response"):
        href = r.findtext(DAV + "href") or ""
        prop = r.find(DAV + "propstat/" + DAV + "prop")
        if prop is None:
            continue
        parts = [p for p in urllib.parse.urlsplit(href).path.split("/") if p]
        name = nfc(urllib.parse.unquote(parts[-1])) if len(parts) > 1 else ""
        is_dir = prop.find(DAV + "resourcetype/" + DAV + "collection") is not None
        size = int(prop.findtext(DAV + "getcontentlength") or 0)
        modified = ""
        text = prop.findtext(DAV + "getlastmodified")
        if text:
            try:
                modified = datetime.datetime.strptime(text, "%a, %d %b %Y %H:%M:%S GMT").strftime("%Y-%m-%dT%H:%M:%SZ")
            except ValueError:
                modified = ""
        entries.append({"name": name, "dir": is_dir, "size": 0 if is_dir else size, "modified": modified})
    if not entries:
        raise Fail(1, "the phone's listing of %s is empty" % (rel or "/"))
    return entries[0], sorted(entries[1:], key=lambda e: (not e["dir"], e["name"].lower(), e["name"]))


def join(a, b):
    return (a.strip("/") + "/" + b).strip("/")


def human(n):
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return ("%d %s" % (n, unit)) if unit == "B" else ("%.1f %s" % (n, unit))
        n /= 1024.0


def line(e):
    if e["dir"]:
        return "d %12s  %s  %s/" % ("-", e["modified"] or "-", e["name"])
    return "f %12d  %s  %s" % (e["size"], e["modified"] or "-", e["name"])


def cmd_ls(argv):
    pos, opt = parse(argv, flags=("json",))
    rel = pos[0] if pos else ""
    me, inside = propfind(need("files"), rel)
    if not me["dir"]:
        inside = [me]
    if "json" in opt:
        return out(json.dumps(inside))
    for e in inside:
        out(line(e))
    if not inside:
        out("(empty)")


def walk(server, rel, depth, visit, unreadable):
    """Folders first to last, `depth` levels down; visit(path, entry) returns False to stop everything."""
    try:
        _, inside = propfind(server, rel)
    except Fail as e:
        if e.code in (3, 4):
            unreadable.append(rel)
            return True
        raise
    for e in inside:
        p = join(rel, e["name"])
        if visit(p, e) is False:
            return False
        if e["dir"] and depth > 1 and not walk(server, p, depth - 1, visit, unreadable):
            return False
    return True


def cmd_tree(argv):
    pos, opt = parse(argv, options=("depth", "max"))
    rel = pos[0] if pos else ""
    depth, most = number(opt, "depth", 2, int), number(opt, "max", 1000, int)
    count, unreadable = [0], []
    base = len([p for p in rel.split("/") if p])

    def visit(p, e):
        if count[0] >= most:
            return False
        count[0] += 1
        level = len(p.split("/")) - base - 1
        out("  " * level + e["name"] + ("/" if e["dir"] else "  (%s)" % human(e["size"])))

    done = walk(need("files"), rel, depth, visit, unreadable)
    if not done:
        out("... stopped at %d entries (--max)" % most)
    for u in unreadable:
        note("not readable: " + u)


def cmd_find(argv):
    pos, opt = parse(argv, options=("depth", "max"))
    if len(pos) != 2:
        raise Fail(1, "find <path> <pattern>")
    depth, most = number(opt, "depth", 6, int), number(opt, "max", 200, int)
    pattern = nfc(pos[1]).lower()
    found, unreadable = [0], []

    def visit(p, e):
        if fnmatch.fnmatchcase(e["name"].lower(), pattern):
            if found[0] >= most:
                return False
            found[0] += 1
            out(p + ("/" if e["dir"] else "\t%d" % e["size"]))

    done = walk(need("files"), pos[0], depth, visit, unreadable)
    if not done:
        out("... stopped at %d matches (--max)" % most)
    elif not found[0]:
        out("(nothing)")
    for u in unreadable:
        note("not readable: " + u)


def cmd_du(argv):
    pos, opt = parse(argv, options=("max",))
    rel = pos[0] if pos else ""
    most = number(opt, "max", 20000, int)
    server = need("files")
    _, inside = propfind(server, rel)
    seen, unreadable, rows, total = [0], [], [], 0
    for e in inside:
        size = [e["size"]]
        if e["dir"]:
            def visit(p, x):
                seen[0] += 1
                size[0] += x["size"]
                return seen[0] < most
            walk(server, join(rel, e["name"]), 64, visit, unreadable)
        rows.append((size[0], e["name"] + ("/" if e["dir"] else "")))
        total += size[0]
    for size, name in sorted(rows, key=lambda r: (-r[0], r[1])):
        out("%12d  %10s  %s" % (size, human(size), name))
    out("%12d  %10s  total" % (total, human(total)))
    if seen[0] >= most:
        out("... stopped after %d entries (--max): sizes are a lower bound" % most)
    for u in unreadable:
        note("not readable: " + u)


def fetch(server, rel, headers=None):
    status, r, data = server.request("GET", server.path(rel), headers=headers)
    if status == 301:
        raise Fail(1, "%s is a folder" % rel)
    check(status, rel)
    return data, r


def text_of(data, rel):
    if b"\0" in data[:4096]:
        raise Fail(1, "%s is not text (download it with get, or read a property list with plist)" % rel)
    return data.decode("utf-8", "replace")


def cmd_cat(argv):
    pos, opt = parse(argv, options=("tail", "head"))
    if len(pos) != 1:
        raise Fail(1, "cat <path> [--tail N] [--head N]")
    server = need("files")
    limit = 256 * 1024
    if "tail" in opt:
        n = number(opt, "tail", 60, int)
        data, _ = fetch(server, pos[0], {"Range": "bytes=-%d" % limit})
        lines = text_of(data, pos[0]).splitlines()
        return out("\n".join(lines[max(0, len(lines) - n):]))
    data, r = fetch(server, pos[0], {"Range": "bytes=0-%d" % (limit - 1)})
    text = text_of(data, pos[0])
    if "head" in opt:
        return out("\n".join(text.splitlines()[:max(0, number(opt, "head", 60, int))]))
    out(text.rstrip("\n"))
    whole = (r.getheader("Content-Range") or "").rpartition("/")[2]
    if whole.isdigit() and int(whole) > len(data):
        note("... the first %d of %s bytes (use --tail, or get the file)" % (len(data), whole))


def plain(v):
    """A property list value as JSON can hold it."""
    if isinstance(v, dict):
        return {str(k): plain(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [plain(x) for x in v]
    if isinstance(v, (bytes, bytearray)):
        return {"data": base64.b64encode(bytes(v)).decode("ascii")}
    if isinstance(v, datetime.datetime):
        return v.strftime("%Y-%m-%dT%H:%M:%SZ")
    if isinstance(v, plistlib.UID):
        return {"uid": v.data}
    return v


def read_plist(server, rel):
    data, _ = fetch(server, rel)
    try:
        return plain(plistlib.loads(data))
    except Exception:
        raise Fail(1, "%s is not a property list" % rel)


def cmd_plist(argv):
    pos, _ = parse(argv)
    if len(pos) != 1:
        raise Fail(1, "plist <path>")
    out(json.dumps(read_plist(need("files"), pos[0]), indent=1, sort_keys=True))


def cmd_apps(argv):
    pos, opt = parse(argv, flags=("groups",))
    wanted = pos[0].lower() if pos else ""
    server = need("files")
    base = "Containers/Shared/AppGroup" if "groups" in opt else "Containers/Data/Application"
    try:
        _, inside = propfind(server, base)
    except Fail as e:
        if e.code == 4:
            raise Fail(4, "%s is not there: this build shares only LiteBro's own folder (LiteBro-Browser.tipa)" % base)
        raise
    rows = []
    for e in inside:
        if not e["dir"]:
            continue
        p = join(base, e["name"])
        try:
            name = read_plist(server, p + "/.com.apple.mobile_container_manager.metadata.plist").get("MCMMetadataIdentifier")
        except Fail:
            name = None
        name = name if isinstance(name, str) else "?"
        if wanted in name.lower():
            rows.append((name.lower(), name, p))
    for _, name, p in sorted(rows):
        out("%s\t%s" % (name, p))
    if not rows:
        out("(nothing)")


def download(server, rel, local):
    r = server.open("GET", server.path(rel), timeout=30)
    if r.status != 200:
        r.read()
        if r.status == 301:
            raise Fail(1, "%s is a folder: add -r" % rel)
        check(r.status, rel)
    size = 0
    try:
        with open(local, "wb") as f:
            while True:
                piece = r.read(256 * 1024)
                if not piece:
                    break
                f.write(piece)
                size += len(piece)
    except (http.client.HTTPException, OSError) as e:
        server.close()
        raise Fail(2, "%s broke off after %d bytes: %s" % (rel, size, e))
    if r.will_close:
        server.close()
    expected = r.getheader("Content-Length")
    if expected and int(expected) != size:
        raise Fail(2, "%s broke off: %d of %s bytes" % (rel, size, expected))
    return size


def local_name(name):
    """A name from the phone as this computer can hold it (Windows forbids some characters)."""
    if os.name != "nt":
        return name
    return "".join("_" if c in '<>:"/\\|?*' or ord(c) < 32 else c for c in name).rstrip(". ") or "_"


def cmd_get(argv):
    pos, opt = parse(argv, flags=("recursive",))
    if not 1 <= len(pos) <= 2:
        raise Fail(1, "get <remote> [local] [-r]")
    server = need("files")
    rel = pos[0].strip("/")
    me, _ = propfind(server, rel, 0)
    name = local_name(me["name"] or "phone")
    local = pos[1] if len(pos) > 1 else name
    if not me["dir"]:
        if os.path.isdir(local):
            local = os.path.join(local, name)
        size = download(server, rel, local)
        return out("saved %s (%d bytes)" % (local, size))
    if "recursive" not in opt:
        raise Fail(1, "%s is a folder: add -r" % rel)
    count, total, unreadable = [0], [0], []
    os.makedirs(local, exist_ok=True)

    def visit(p, e):
        target = os.path.join(local, *[local_name(x) for x in p[len(rel):].strip("/").split("/")])
        if e["dir"]:
            os.makedirs(target, exist_ok=True)
        else:
            total[0] += download(server, p, target)
            count[0] += 1

    walk(server, rel, 64, visit, unreadable)
    out("saved %s (%d files, %d bytes)" % (local, count[0], total[0]))
    for u in unreadable:
        note("not readable: " + u)


def upload(server, local, rel):
    size = os.path.getsize(local)
    with open(local, "rb") as f:
        status, _, _ = server.request("PUT", server.path(rel), body=f, headers={"Content-Length": str(size)}, timeout=60)
    if status == 409:
        raise Fail(4, "%s: the folder to put it in is not there (409)" % rel)
    check(status, rel)
    return size


def is_folder(server, rel):
    try:
        return propfind(server, rel, 0)[0]["dir"]
    except Fail as e:
        if e.code == 4:
            return None
        raise


def make_folders(server, rel):
    made = ""
    for part in [p for p in rel.replace("\\", "/").split("/") if p]:
        made = join(made, part)
        status, _, _ = server.request("MKCOL", server.path(made))
        if status not in (201, 405):  # 405: it is there already
            check(status, made)


def cmd_put(argv):
    pos, opt = parse(argv, flags=("recursive",))
    if len(pos) != 2:
        raise Fail(1, "put <local> <remote> [-r]")
    local, rel = pos
    server = need("files")
    if not os.path.exists(local):
        raise Fail(1, "no such file here: " + local)
    into = rel.endswith("/") or rel.endswith("\\") or is_folder(server, rel)
    rel = rel.strip("/")
    if into:
        rel = join(rel, os.path.basename(os.path.abspath(local)))
    if os.path.isfile(local):
        size = upload(server, local, rel)
        return out("uploaded %s (%d bytes)" % (rel, size))
    if "recursive" not in opt:
        raise Fail(1, "%s is a folder: add -r" % local)
    count = total = 0
    make_folders(server, rel)
    for folder, dirs, files in os.walk(local):
        dirs.sort()
        sub = os.path.relpath(folder, local).replace(os.sep, "/")
        here = rel if sub == "." else join(rel, sub)
        if sub != ".":
            make_folders(server, here)
        for f in sorted(files):
            total += upload(server, os.path.join(folder, f), join(here, f))
            count += 1
    out("uploaded %s (%d files, %d bytes)" % (rel, count, total))


def cmd_mkdir(argv):
    pos, _ = parse(argv)
    if len(pos) != 1:
        raise Fail(1, "mkdir <remote>")
    make_folders(need("files"), pos[0])
    out("made " + pos[0].strip("/"))


def cmd_rm(argv):
    pos, opt = parse(argv, flags=("recursive",))
    if len(pos) != 1 or not pos[0].strip("/"):
        raise Fail(1, "rm <remote> [-r]")
    server = need("files")
    rel = pos[0].strip("/")
    folder = is_folder(server, rel)
    if folder is None:
        raise Fail(4, "%s: not found (404)" % rel)
    if folder and "recursive" not in opt:
        raise Fail(1, "%s is a folder: rm -r deletes it with everything inside, for good" % rel)
    status, _, _ = server.request("DELETE", server.path(rel))
    check(status, rel)
    out("deleted " + rel)


def move(argv, method, done):
    pos, opt = parse(argv, flags=("force",))
    if len(pos) != 2:
        raise Fail(1, "%s <from> <to> [--force]" % done)
    server = need("files")
    src, dst = pos[0].strip("/"), pos[1]
    folder = is_folder(server, src)
    if folder is None:
        raise Fail(4, "%s: not found (404)" % src)
    if dst.endswith("/") or is_folder(server, dst):
        dst = join(dst, src.split("/")[-1])
    dst = dst.strip("/")
    status, _, _ = server.request(method, server.path(src), headers={
        "Destination": server.path(dst), "Overwrite": "T" if "force" in opt else "F"})
    if status == 412:
        raise Fail(1, "%s is there already (--force replaces it)" % dst)
    if status == 409:
        raise Fail(4, "%s: the folder to put it in is not there (409)" % dst)
    check(status, src)
    out("%s %s -> %s" % ("moved" if method == "MOVE" else "copied", src, dst))


# --- the screen ---

class Stream:
    """The pictures of the screen as the broadcast sends them (multipart/x-mixed-replace)."""

    def __init__(self, server):
        self.server = server
        self.sock = None
        self.buffer = b""

    def open(self):
        s = self.server
        try:
            self.sock = socket.create_connection((s.host, s.port), timeout=s.timeout)
        except ConnectionRefusedError:
            raise Fail(2, "no answer from %s:%d: refused (the screen broadcast is not running)" % (s.host, s.port), refused=True)
        except (socket.timeout, TimeoutError):
            raise Fail(2, "no answer from %s:%d: %s" % (s.host, s.port, SILENT))
        except OSError as e:
            raise Fail(2, "no answer from %s:%d: %s" % (s.host, s.port, e))
        self.buffer = b""
        self.sock.sendall(("GET %sstream HTTP/1.1\r\nHost: %s:%d\r\nConnection: close\r\n\r\n" % (s.base, s.host, s.port)).encode("ascii"))
        head = self.until(b"\r\n\r\n", s.timeout)
        if head is None:
            raise Fail(2, "no answer from %s:%d: the stream did not start" % (s.host, s.port))
        status = head.split(b"\r\n", 1)[0].split(b" ")
        code = int(status[1]) if len(status) > 1 and status[1].isdigit() else 0
        if code != 200:
            self.close()
            check(code, "the screen address")

    def close(self):
        if self.sock:
            try:
                self.sock.close()
            except OSError:
                pass
        self.sock = None

    def fill(self, deadline):
        """More bytes into the buffer. False: the time is out. None: the phone ended the stream."""
        left = deadline - time.monotonic()
        if left <= 0 or not select.select([self.sock], [], [], left)[0]:
            return False
        try:
            piece = self.sock.recv(256 * 1024)
        except OSError:
            piece = b""
        if not piece:
            return None
        self.buffer += piece
        return True

    def until(self, mark, timeout):
        deadline = time.monotonic() + timeout
        while mark not in self.buffer:
            if not self.fill(deadline):
                return None
        i = self.buffer.index(mark)
        head, self.buffer = self.buffer[:i], self.buffer[i + len(mark):]
        return head

    def frame(self, timeout):
        """The next picture. False: none within the time. None: the phone ended the stream."""
        deadline = time.monotonic() + timeout
        while True:
            while self.buffer[:2] == b"\r\n":
                self.buffer = self.buffer[2:]
            if b"\r\n\r\n" in self.buffer:
                break
            got = self.fill(deadline)
            if not got:
                return got
        head, _, self.buffer = self.buffer.partition(b"\r\n\r\n")
        length = None
        for h in head.split(b"\r\n"):
            if h.lower().startswith(b"content-length:"):
                length = int(h.split(b":", 1)[1].strip())
        if length is None:
            return None
        while len(self.buffer) < length:
            got = self.fill(deadline + 5)  # a picture that began is read to its end
            if not got:
                return got
        picture, self.buffer = self.buffer[:length], self.buffer[length:]
        return picture


def jpeg_size(data):
    """Width and height from the JPEG's frame header."""
    i = 2
    while i + 9 < len(data):
        if data[i] != 0xFF:
            i += 1
            continue
        marker = data[i + 1]
        if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:
            i += 2
            continue
        if marker == 0xFF:
            i += 1
            continue
        size = (data[i + 2] << 8) + data[i + 3]
        if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):
            return (data[i + 7] << 8) + data[i + 8], (data[i + 5] << 8) + data[i + 6]
        i += 2 + size
    return 0, 0


KEPT = 0.4   # the kept picture is sent at once; what comes later than this is live
PACE = 0.15  # the phone encodes a picture at most every 0.12 s: changes closer than that are not all seen


def observe(server, action=None, wait=12.0, react=2.5, settle=0.6, total=None, on_frame=None):
    """Watches the screen around an action and returns the last picture.

    The phone encodes pictures only while somebody watches and only when the screen changes, and a new
    watcher first gets the picture kept from the last time: it can be older than the screen. So the
    stream is opened first, the kept picture is taken, then the action runs, and the pictures that come
    after it are the truth. Returns (picture or None, how many came after the kept one, was one kept).

    The first live picture is waited for `react` s after an action, `settle` s when a kept one came,
    else `wait` s; after each one, `settle` s more; `total` s at most (the first wait + 5 by default).
    """
    stream = Stream(server)
    stream.open()
    try:
        last = stream.frame(KEPT) or None
        kept = last is not None
        if kept and on_frame:
            on_frame(last, True)
        if action:
            action()
        start = time.monotonic()
        first = react if action else (settle if kept else wait)
        end = start + (first + 5.0 if total is None else total)
        quiet = start + first
        new = 0
        while True:
            left = min(quiet, end) - time.monotonic()
            if left <= 0:
                break
            got = stream.frame(left)
            if got is False:
                break
            if got is None:
                # The phone ends the stream after 10 s without a change: watch again while there is time.
                # It then sends its kept picture once more; that is news only if it is another one.
                stream.close()
                stream.open()
                got = stream.frame(min(KEPT, max(0.05, min(quiet, end) - time.monotonic())))
                if not got or got == last:
                    continue
            last = got
            new += 1
            if on_frame:
                on_frame(got, False)
            quiet = time.monotonic() + settle
        return last, new, kept
    finally:
        stream.close()


NEVER = 2 ** 31 - 1  # no picture has this number: asking after it brings the number alone
POLL = 0.12          # how often the screen is asked while it is followed


def frame(server, after=None):
    """The screen as it is now, from a build that always keeps its newest frame (GET frame).

    None: the phone has no such address (an older build: see observe). Else (picture or None, number):
    no picture when nothing is newer than `after`, or when iOS has given the phone no frame yet (number 0).
    """
    status, r, data = server.request("GET", server.base + "frame" + ("" if after is None else "?after=%d" % after))
    if status == 404:
        return None
    if status == 503:
        return None, 0
    check(status, "the screen address", ok=(200, 204))
    text = r.getheader("X-Frame") or ""
    return (data if status == 200 else None), (int(text) if text.isdigit() else 0)


def follow(server, action=None, wait=0.0, react=2.5, settle=0.6, total=None, on_frame=None):
    """observe() for a build with GET frame: the phone knows its screen, so it is asked.

    Returns None, before the action is run, when the build has no GET frame. Else (picture or None, how
    many times the screen changed after the action, False). With on_frame the screen as it is at the
    start is reported too. The times are those of observe().
    """
    got = frame(server) if on_frame else frame(server, NEVER)
    if got is None:
        return None
    last, number = got if on_frame else (None, got[1])
    if on_frame and last is not None:
        on_frame(last, True)
    if action:
        action()
    start = time.monotonic()
    first = react if action else wait
    end = start + (first + 5.0 if total is None else total)
    quiet = start + first
    new = 0
    while True:
        left = min(quiet, end) - time.monotonic()
        if left <= 0:
            break
        time.sleep(min(POLL, left))
        got = frame(server, number)
        if got is None:
            break
        if got[0] is not None and got[1] > number:
            last, number, new = got[0], got[1], new + 1
            if on_frame:
                on_frame(last, False)
            quiet = time.monotonic() + settle
    if last is None:
        got = frame(server)
        last = got[0] if got else None
    return last, new, False


def shot_path(opt, pos=()):
    return (pos[0] if pos else None) or opt.get("out") or os.path.join(tempfile.gettempdir(), "iphone-shot.jpg")


def save_shot(picture, path):
    with open(path, "wb") as f:
        f.write(picture)
    w, h = jpeg_size(picture)
    s = load_state()
    s["shot"] = {"w": w, "h": h}
    save_state(s)
    return w, h


OWN_SETTLE = 0.8  # s after an action before LiteBro pictures its own screen


def app_shot(files):
    """LiteBro's own screen as a JPEG, made by the app itself (the phone's command shot): no broadcast is needed.
    None: this build of LiteBro has no such command."""
    status, _, data = files.request("POST", files.base + "_remote/shot", body=b"{}", headers={"Content-Type": "application/json"})
    if status == 403:
        raise Fail(3, "the phone refused (403): touch control is not switched on with the screen permission, or the "
                      "permission ran out")
    if status == 405 or (status == 404 and data.lstrip().startswith(b"{")):
        return None
    if status == 409:
        raise Fail(5, "LiteBro has no window to picture right now")
    check(status, "shot", ok=(200,))
    return data


NO_OWN = ("this build of LiteBro cannot picture its own screen: update it on the phone (iphone install), "
          "or use the screen broadcast (iphone connect <the screen address from the phone>)")


def own_screen(opt, pos=(), why=None):
    """shot --app: LiteBro's own screen, pictured by the app."""
    picture = app_shot(need("files"))
    if picture is None:
        raise Fail(1, NO_OWN)
    path = shot_path(opt, pos)
    w, h = save_shot(picture, path)
    out("shot %s %dx%d app" % (path, w, h))
    if why:
        note(why)


def cmd_shot(argv):
    pos, opt = parse(argv, flags=("app",), options=("wait", "out"))
    wait = number(opt, "wait", 12.0)
    state = load_state()
    if "app" in opt or (state.get("files") and not state.get("screen")):
        return own_screen(opt, pos)
    screen = need("screen")
    try:
        got = frame(screen)
    except Fail as e:
        # The phone is there and the broadcast is not: LiteBro's own screen, if this build can picture it
        if not (e.refused and state.get("files")):
            raise
        try:
            return own_screen(opt, pos, "note: the screen broadcast does not answer; this is LiteBro's own screen, pictured by the app.")
        except Fail:
            raise e
    if got is not None:
        deadline = time.monotonic() + wait
        while got[0] is None and time.monotonic() < deadline:
            time.sleep(0.3)  # the broadcast has only begun: iOS has given no frame yet
            got = frame(screen) or (None, 0)
        if got[0] is None:
            raise Fail(5, "no picture in %g s: the broadcast has only begun and iOS has given the phone no frame yet" % wait)
        path = shot_path(opt, pos)
        w, h = save_shot(got[0], path)
        return out("shot %s %dx%d live" % (path, w, h))
    picture, new, kept = observe(screen, wait=wait)
    if not picture:
        raise Fail(5, "no picture in %g s: the broadcast runs, but this build of LiteBro sends a picture only when the "
                      "screen changes while somebody watches. Do the next action with --shot, or have the screen touched." % wait)
    path = shot_path(opt, pos)
    w, h = save_shot(picture, path)
    out("shot %s %dx%d %s" % (path, w, h, "live" if new or not kept else "kept"))
    if kept and not new:
        note("note: this is the picture the phone kept from the last time somebody watched; the screen did not "
             "change while watching now. If it changed in between, the picture is older than the screen.")


def cmd_watch(argv):
    pos, opt = parse(argv, flags=("until-change",), options=("seconds",))
    seconds = number(opt, "seconds", 10.0)
    folder = pos[0] if pos else os.path.join(tempfile.gettempdir(), "iphone-watch")
    os.makedirs(folder, exist_ok=True)
    start = time.monotonic()
    count = [0]

    class Enough(Exception):
        pass

    first = ["now"]  # what the first picture is: the screen now, or (an older build) the one the phone kept

    def on_frame(picture, was_there):
        count[0] += 1
        path = os.path.join(folder, "frame-%03d.jpg" % count[0])
        w, h = save_shot(picture, path)
        out("%6.2f  %s  %dx%d%s" % (time.monotonic() - start, path, w, h, "  " + first[0] if was_there else ""))
        if "until-change" in opt and not was_there:
            raise Enough()

    try:
        screen = need("screen")
        if follow(screen, wait=seconds, settle=seconds, total=seconds, on_frame=on_frame) is None:
            first[0] = "kept"
            observe(screen, wait=seconds, settle=seconds, total=seconds, on_frame=on_frame)
    except Enough:
        return
    if "until-change" in opt:
        raise Fail(5, "the screen did not change in %g s" % seconds)
    if not count[0]:
        raise Fail(5, "no picture in %g s" % seconds)


# --- taps and text ---

TOUCH = ("system", "shot", "app", "mouse")
TOUCH_OPTIONS = ("ms", "out", "of", "via")


def target(opt):
    """Where touch requests go: the app (it reaches the HID system and its own windows) or the broadcast extension."""
    via = opt.get("via", "app")
    if via not in ("app", "screen"):
        raise Fail(1, "--via app or --via screen")
    return (need("files"), "_touch") if via == "app" else (need("screen"), "touch")


def post_touch(server, name, payload):
    for key in ("index", "identity"):
        v = payload.get(key)
        if isinstance(v, (int, float)) and not isinstance(v, bool) and not 0 <= v <= 0xFFFFFFFF:
            raise Fail(1, "%s must be 0..4294967295: an older build of LiteBro crashes on anything else" % key)
    status, _, data = server.request("POST", server.base + name, body=json.dumps(payload).encode("utf-8"),
                                     headers={"Content-Type": "application/json"})
    if status == 403:
        raise Fail(3, "the phone refused the touch (403): touch control is not switched on with the screen "
                      "permission, or the permission ran out")
    if status == 200:
        # An in-app finger is answered with what it met. The report instead means the phone could not read
        # the request (text cut inside a character?) and did nothing.
        try:
            met = json.loads(data.decode("utf-8"))
        except ValueError:
            met = None
        if not isinstance(met, dict) or "available" in met:
            raise Fail(1, "the phone did not understand the touch request and did nothing")
        if met.get("error"):
            raise Fail(1, "the phone could not make the touch: %s" % met["error"])
        return met
    check(status, "touch", ok=(204,))
    return None


def coordinate(text, side, opt):
    try:
        v = float(text)
    except ValueError:
        raise Fail(1, "not a coordinate: " + text)
    if 0 <= v <= 1:
        return v
    size = None
    if "of" in opt:
        try:
            w, h = opt["of"].lower().split("x")
            size = {"w": float(w), "h": float(h)}
        except ValueError:
            raise Fail(1, "--of takes WIDTHxHEIGHT")
    else:
        size = load_state().get("shot")
    if not size or not size.get(side):
        raise Fail(1, "pixels need a picture to be of: take a shot first, or add --of WIDTHxHEIGHT (or give 0..1)")
    return min(max(v / float(size[side]), 0.0), 1.0)


def no_such_number(name):
    """NaN and Infinity are no JSON: a value with one of them goes as the text it is."""
    raise ValueError(name)


def real_number(text):
    """A number of a value that is JSON; one too big to be a number makes the value text."""
    v = float(text)
    if v in (float("inf"), float("-inf")):
        raise ValueError(text)
    return v if any(c in text for c in ".eE") else int(text)


def pairs(items, into=None):
    """key=value items as a request: true, false and numbers as such, the rest as text."""
    m = {} if into is None else into
    for pair in items:
        key, eq, value = pair.partition("=")
        if not eq or not key:
            raise Fail(1, "not key=value: " + pair)
        try:
            # (as both helpers read it: exactly JSON, with no space around it and no number too big to be one)
            if value != value.strip():
                raise ValueError(value)
            v = json.loads(value, parse_constant=no_such_number, parse_float=real_number, parse_int=real_number)
        except ValueError:
            v = value
        m[key] = v
    return m


def finger_options(opt):
    # Inside LiteBro: its own event queue. System-wide: made the way TrollVNC makes it (--opt recipe=none: the way
    # LiteBro made it before); a build that does not know the recipe ignores the key.
    return pairs(opt.get("opt", []), {"recipe": "trollvnc"} if "system" in opt else {"inApp": True})


def acted_own(opt, action, sent, before=None):
    """--shot without the screen broadcast: LiteBro pictures its own screen before and after the action."""
    files = need("files")
    if before is None:
        before = app_shot(files)
    if before is None:
        raise Fail(1, NO_OWN)
    action()
    time.sleep(OWN_SETTLE)
    sent()
    try:
        after = app_shot(files)
    except Fail as e:
        out("shot none changed=no")
        return note("note: no picture came after the action: %s" % e)
    if after is None:
        out("shot none changed=no")
        return note("note: no picture came after the action.")
    path = shot_path(opt)
    w, h = save_shot(after, path)
    out("shot %s %dx%d changed=%s app" % (path, w, h, "yes" if after != before else "no"))
    if after == before:
        note("note: LiteBro's own screen did not change within %g s after the action." % OWN_SETTLE)


def acted(opt, action, label, more=None, own=True):
    """Runs the action; with --shot watches the screen around it and saves what it became.
    `more` gives what to add to the line once the action is done. `own`: LiteBro's own picture will do
    when the screen broadcast is not there (not after a button: it takes LiteBro off the screen)."""
    sent = lambda: out(label + " sent" + (more() if more else ""))
    if "shot" not in opt:
        action()
        return sent()
    state = load_state()
    can_own = own and bool(state.get("files"))
    if "app" in opt or (can_own and not state.get("screen")):
        return acted_own(opt, action, sent)
    screen = need("screen")
    try:
        frame(screen, NEVER)  # asked before anything is sent: is the broadcast there?
    except Fail as e:
        if not (e.refused and can_own):
            raise
        try:
            before = app_shot(need("files"))
        except Fail:
            before = None
        if before is None:
            raise e
        note("note: the screen broadcast does not answer: looking at LiteBro's own screen instead.")
        return acted_own(opt, action, sent, before)
    result = follow(screen, action=action)
    asked = result is not None
    if not asked:
        result = observe(screen, action=action)  # an older build: its pictures have to be watched for
    picture, new, kept = result
    sent()
    if not picture:
        out("shot none changed=no")
        return note("note: no picture came: the screen did not change after the action (or the broadcast only began).")
    path = shot_path(opt)
    w, h = save_shot(picture, path)
    out("shot %s %dx%d changed=%s" % (path, w, h, "yes" if new else "no"))
    if not new:
        note("note: the screen did not change within 2.5 s after the action; the picture is "
             + ("the screen as it is." if asked else "the one kept from before."))


# --- the virtual mouse and keyboard (VirtualHID.swift): devices the phone's kernel makes, real ones to iOS ---

NO_HID = ("this build of LiteBro has no virtual mouse and keyboard: update it on the phone (iphone install), "
          "then open access again")
ASSISTIVE_OFF = ("note: AssistiveTouch is off on the phone, and an iPhone has a pointer only with it: the mouse moved "
                 "nothing. Switch it on: iphone hid assistive on (or Settings, Accessibility, Touch, AssistiveTouch).")
KEYBOARD_STAYS = ("note: the virtual keyboard stays attached for %d s after its last key, and the on-screen keyboard "
                  "is hidden meanwhile (iphone hid off%s removes it now).")
# What opening the kernel's maker of devices said when no device was made
OPEN_CODES = {"0xe00002c1": ": not privileged, the right is not in this build's signature",
              "0xe00002e2": ": not permitted, the sandbox of this build does not let it",
              "0x0": ": opening is allowed, so the kernel turned down the device itself"}
SETTLE = 0.5      # s a device just made is given before it is used
HID_KINDS = ("mouse", "relative", "touch", "keyboard", "consumer")


def hid_raw(server, name, payload):
    """One request of a virtual device. Returns the answer and its text as the phone sent it."""
    status, _, data = server.request("POST", server.base + name, body=json.dumps(payload).encode("utf-8"),
                                     headers={"Content-Type": "application/json"})
    if status == 403:
        raise Fail(3, "the phone refused the touch (403): touch control is not switched on with the screen "
                      "permission, or the permission ran out")
    if status == 204:
        raise Fail(1, NO_HID)  # a build that does not know the request does nothing and says so
    check(status, "hid", ok=(200,))
    text = data.decode("utf-8", "replace")
    try:
        answer = json.loads(text)
    except ValueError:
        answer = None
    if not isinstance(answer, dict) or "available" in answer:
        raise Fail(1, "the phone did not understand the request and did nothing")
    return answer, text


def hid(server, name, payload):
    answer, _ = hid_raw(server, name, payload)
    if answer.get("error"):
        why = str(answer["error"])
        if answer.get("open"):
            why += " (opening the kernel's maker of devices gave %s%s)" % (answer["open"], OPEN_CODES.get(answer["open"], ""))
        raise Fail(1, "the phone could not do it: " + why)
    return answer


def hid_steps(server, name, steps):
    """Runs requests of virtual devices with the waits between them. A step that only brings a device to its
    place ("arrive") is sent again when the device turns out to be made by it: the first report of a new
    device can come before the system listens. Returns what the answers told, the last word of each."""
    told = {}
    for step in steps:
        if step[0] == "sleep":
            time.sleep(step[1])
            continue
        answer = hid(server, name, step[1])
        if step[0] == "arrive" and answer.get("made"):
            time.sleep(SETTLE)
            answer = hid(server, name, step[1])
        for key in ("assistiveTouch", "keptFor"):
            if key in answer:
                told[key] = answer[key]
    return told


def mouse_plan(opt):
    """How the virtual mouse is driven: the device that points, what says its button, and the options that
    go along in every request."""
    extra = pairs(opt.get("opt", []))
    device, click = extra.pop("device", "mouse"), extra.pop("click", None)
    if device not in ("mouse", "touch"):
        raise Fail(1, "--opt device=mouse (a mouse that names its place) or device=touch (a touch screen)")
    if click is None:
        # An event of the device is the way icli found to work; the broadcast extension cannot send events,
        # so there an ordinary mouse beside the first one holds the button
        click = "event" if opt.get("via", "app") == "app" else "relative"
    if click not in ("event", "report", "relative"):
        raise Fail(1, "--opt click=event, click=report or click=relative")
    return device, click, extra


def pointer_steps(plan, points, hold, pace):
    """A press at the first point, the way through the rest, a release at the last."""
    device, click, extra = plan

    def at(p, held):
        if device == "touch":
            return dict(extra, hid="touch", x=p[0], y=p[1], down=held)
        return dict(extra, hid="mouse", x=p[0], y=p[1], buttons=1 if held and click == "report" else 0)

    def button(held, p):
        if device == "touch" or click == "report":
            return at(p, held)
        return dict(extra, hid=click, buttons=1 if held else 0)

    steps = [("arrive", at(points[0], False))]
    if device == "mouse" and click == "relative":
        steps.append(("arrive", dict(extra, hid="relative")))
    steps += [("sleep", 0.08), ("hid", button(True, points[0]))]
    for p in points[1:]:
        steps += [("sleep", pace), ("hid", at(p, True))]
    steps += [("sleep", hold), ("hid", button(False, points[-1]))]
    return steps


def mouse_gesture(opt, points, hold, pace, label):
    server, name = target(opt)
    steps = pointer_steps(mouse_plan(opt), points, hold, pace)
    told = {}
    acted(opt, lambda: told.update(hid_steps(server, name, steps)), label + " mouse")
    if told.get("assistiveTouch") is False:
        note(ASSISTIVE_OFF)


def cmd_scroll(argv):
    pos, opt = parse(argv, flags=("shot", "app"), options=("out", "of", "via", "x", "y"))
    ways = {"up": (1, 0), "down": (-1, 0), "left": (0, -1), "right": (0, 1)}
    if not 1 <= len(pos) <= 2 or pos[0] not in ways or ("x" in opt) != ("y" in opt):
        raise Fail(1, "scroll up|down|left|right [notches] [--x X --y Y]")
    count = 3
    if len(pos) == 2:
        if not (pos[1].isascii() and pos[1].isdigit()):
            raise Fail(1, "not a number of notches: " + pos[1])
        short = pos[1].lstrip("0")  # (the number counts, not how long it is written)
        count = 1 if not short else 100 if len(short) > 9 else min(max(int(short), 1), 100)
    wheel, pan = ways[pos[0]]
    place = {"hid": "mouse"}
    if "x" in opt:
        place.update(x=coordinate(opt["x"], "w", opt), y=coordinate(opt["y"], "h", opt))
    server, name = target(opt)
    steps = [("arrive", place)]
    for _ in range(count):
        steps += [("sleep", 0.03), ("hid", {"hid": "mouse", "wheel": wheel, "pan": pan})]
    told = {}
    acted(opt, lambda: told.update(hid_steps(server, name, steps)), "scroll %s x%d" % (pos[0], count))
    if told.get("assistiveTouch") is False:
        note(ASSISTIVE_OFF)


# The keys of a US keyboard by name: usages of the Keyboard page
KEYS = {"enter": 0x28, "return": 0x28, "esc": 0x29, "escape": 0x29, "backspace": 0x2A, "tab": 0x2B, "space": 0x2C,
        "delete": 0x4C, "right": 0x4F, "left": 0x50, "down": 0x51, "up": 0x52,
        "home": 0x4A, "end": 0x4D, "pageup": 0x4B, "pagedown": 0x4E,
        "-": 0x2D, "=": 0x2E, "[": 0x2F, "]": 0x30, "\\": 0x31, ";": 0x33, "'": 0x34, "`": 0x35, ",": 0x36, ".": 0x37, "/": 0x38}
FUNCTION_KEYS = ["f%d" % n for n in range(1, 13)]
MODIFIERS = {"ctrl": 0x01, "control": 0x01, "shift": 0x02, "alt": 0x04, "option": 0x04, "cmd": 0x08, "command": 0x08}
# System keys: usages of the Consumer page (Menu is the Home button, Power the side one)
SYSTEM_KEYS = {"home": 0x40, "side": 0x30, "volup": 0xE9, "voldown": 0xEA, "mute": 0xE2}
LEAVES = ("%s takes LiteBro off the screen: files, taps and text stop answering until the person opens LiteBro "
          "again (from the computer only a click of the virtual mouse on its icon through the screen broadcast might "
          "bring it back, and that is untested). Add --yes to send it.")


def usage_number(text):
    """A whole number written in tens or as 0x..; 0 when it is neither."""
    if text.startswith("0x") and 3 <= len(text) <= 10 and all(c in "0123456789abcdef" for c in text[2:]):
        return int(text[2:], 16)
    if 1 <= len(text) <= 9 and all(c in "0123456789" for c in text):
        return int(text)
    return 0


def chord_of(text):
    """`cmd+shift+h` as the bits of the modifiers and the usage of the key (0: the modifiers alone)."""
    modifiers, usage = 0, 0
    for part in text.lower().split("+"):
        if part in MODIFIERS:
            modifiers |= MODIFIERS[part]
            continue
        if usage:
            raise Fail(1, "one key in a chord, the rest are cmd, ctrl, alt, shift: " + text)
        if part in KEYS:
            usage = KEYS[part]
        elif len(part) == 1 and "a" <= part <= "z":
            usage = ord(part) - ord("a") + 0x04
        elif len(part) == 1 and "1" <= part <= "9":
            usage = ord(part) - ord("1") + 0x1E
        elif part == "0":
            usage = 0x27
        elif part in FUNCTION_KEYS:
            usage = 0x3A + FUNCTION_KEYS.index(part)
        else:
            raise Fail(1, "no such key: %s (a letter, a digit, enter esc backspace tab space delete left right up down "
                          "home end pageup pagedown f1..f12, with cmd ctrl alt shift before it: cmd+h)" % (part or "+"))
    if not usage and not modifiers:
        raise Fail(1, "no key in: " + text)
    return modifiers, usage


def keyboard_note(told, opt):
    # (the app and the broadcast extension each hold their own devices)
    if "keptFor" in told:
        note(KEYBOARD_STAYS % (told["keptFor"], " --via screen" if opt.get("via") == "screen" else ""))


def cmd_tap(argv, hold=False):
    pos, opt = parse(argv, flags=TOUCH, options=TOUCH_OPTIONS, many=("opt",))
    if len(pos) != 2:
        raise Fail(1, "%s <x> <y>" % ("hold" if hold else "tap"))
    x, y = coordinate(pos[0], "w", opt), coordinate(pos[1], "h", opt)
    ms = number(opt, "ms", 800 if hold else 70)
    if "mouse" in opt:
        return mouse_gesture(opt, [(x, y)], ms / 1000.0, 0.0, "%s %.4f %.4f" % ("hold" if hold else "tap", x, y))
    server, name = target(opt)
    extra = finger_options(opt)

    met = []

    def action():
        met.append(post_touch(server, name, dict(extra, t="down", x=x, y=y)))
        time.sleep(ms / 1000.0)
        post_touch(server, name, dict(extra, t="up", x=x, y=y))

    def more():
        # A build that answers an in-app finger says what was under it
        m = met[0] if met else None
        if not m:
            return ""
        if m.get("window") is False or m.get("enqueue") is False:
            return ", but LiteBro had no window to take it"
        return ", under the finger: %s" % (m.get("hit") or "nothing")

    acted(opt, action, "%s %.4f %.4f%s" % ("hold" if hold else "tap", x, y, " system" if "system" in opt else ""), more)


def cmd_swipe(argv):
    pos, opt = parse(argv, flags=TOUCH, options=TOUCH_OPTIONS + ("steps",), many=("opt",))
    if len(pos) != 4:
        raise Fail(1, "swipe <x1> <y1> <x2> <y2>")
    x1, y1 = coordinate(pos[0], "w", opt), coordinate(pos[1], "h", opt)
    x2, y2 = coordinate(pos[2], "w", opt), coordinate(pos[3], "h", opt)
    ms, steps = number(opt, "ms", 300), max(1, number(opt, "steps", 12, int))
    if "mouse" in opt:
        points = [(x1, y1)]
        for i in range(1, steps + 1):
            k = i / float(steps)
            points.append((x2, y2) if i == steps else (x1 + (x2 - x1) * k, y1 + (y2 - y1) * k))
        return mouse_gesture(opt, points, 0.05, ms / 1000.0 / steps, "swipe %.4f %.4f %.4f %.4f" % (x1, y1, x2, y2))
    server, name = target(opt)
    extra = finger_options(opt)

    def action():
        post_touch(server, name, dict(extra, t="down", x=x1, y=y1))
        for i in range(1, steps + 1):
            time.sleep(ms / 1000.0 / steps)
            k = i / float(steps)
            last = i == steps  # the last step is the end point itself, not a rounding of it
            post_touch(server, name, dict(extra, t="move", x=x2 if last else x1 + (x2 - x1) * k,
                                          y=y2 if last else y1 + (y2 - y1) * k))
        post_touch(server, name, dict(extra, t="up", x=x2, y=y2))

    acted(opt, action, "swipe %.4f %.4f %.4f %.4f%s" % (x1, y1, x2, y2, " system" if "system" in opt else ""))


def cmd_type(argv):
    pos, opt = parse(argv, flags=("shot", "app", "enter", "hid"), options=("out", "file", "via"))
    if "file" in opt and not pos:
        try:
            with open(opt["file"], "r", encoding="utf-8-sig", newline="") as f:
                text = f.read()
        except OSError:
            raise Fail(1, "no such file here: " + opt["file"])
    elif pos and "file" not in opt:
        text = " ".join(pos)
    else:
        raise Fail(1, "type <text> [--enter], or type --file <text file>")
    if "hid" in opt:
        # A keyboard types what its keys give: the characters of a US keyboard go, the rest stay behind
        lines = text.replace("\r\n", "\n").replace("\r", "\n")
        keys = "".join(c for c in lines if c in "\n\t" or " " <= c <= "~")
        server, name = target(opt)
        steps = [("hid", {"hid": "keyboard", "text": keys[i:i + 80]}) for i in range(0, len(keys), 80)]
        if "enter" in opt:
            steps.append(("hid", {"hid": "keyboard", "usages": [KEYS["enter"]]}))
        if not steps:
            raise Fail(1, "nothing to type: a virtual keyboard has the keys of a US keyboard only (Latin letters, "
                          "digits, punctuation); for other text type without --hid, into a field of LiteBro")
        told = {}
        acted(opt, lambda: told.update(hid_steps(server, name, steps)),
              "type %d characters%s by the keyboard" % (len(keys), " and enter" if "enter" in opt else ""))
        if len(keys) != len(lines):
            note("note: the characters that have no key on a US keyboard were left out.")
        return keyboard_note(told, opt)
    if "via" in opt:
        raise Fail(1, "--via goes with --hid: text without it is put into LiteBro's own field by the app")
    server = need("files")

    def action():
        post_touch(server, "_touch", {"type": text})
        if "enter" in opt:
            if "shot" in opt:
                time.sleep(PACE)
            post_touch(server, "_touch", {"type": "\n"})

    acted(opt, action, "type %d characters%s" % (len(text), " and enter" if "enter" in opt else ""))


def cmd_key(argv):
    pos, opt = parse(argv, flags=("shot", "app", "hid", "yes"), options=("count", "out", "ms", "via"))
    keys = {"backspace": "\b", "enter": "\n"}
    if "hid" in opt:
        if len(pos) != 1:
            raise Fail(1, "key <chord> --hid [--count N]: cmd+h, cmd+space, enter, esc, tab, left, f5 ...")
        modifiers, usage = chord_of(pos[0])
        if (modifiers, usage) == (MODIFIERS["cmd"], 0x0B) and "yes" not in opt:
            raise Fail(1, LEAVES % "cmd+h is the Home screen: it")
        count = min(max(1, number(opt, "count", 1, int)), 100)
        payload = {"hid": "keyboard", "usages": [usage] if usage else [], "modifiers": modifiers}
        if "ms" in opt:
            payload["ms"] = number(opt, "ms", 60, int)
        server, name = target(opt)
        steps = []
        for i in range(count):
            steps += ([("sleep", PACE)] if i else []) + [("hid", payload)]
        told = {}
        # (cmd+h leaves LiteBro: its own picture would show nothing of it)
        acted(opt, lambda: told.update(hid_steps(server, name, steps)), "key %s x%d by the keyboard" % (pos[0].lower(), count),
              own=(modifiers, usage) != (MODIFIERS["cmd"], 0x0B))
        return keyboard_note(told, opt)
    if len(pos) != 1 or pos[0] not in keys or "ms" in opt or "via" in opt or "yes" in opt:
        raise Fail(1, "key backspace|enter [--count N], or key <chord> --hid for the keys of a keyboard")
    count = max(1, number(opt, "count", 1, int))
    server = need("files")

    def action():
        for i in range(count):
            if i and "shot" in opt:
                time.sleep(PACE)
            post_touch(server, "_touch", {"type": keys[pos[0]]})

    acted(opt, action, "key %s x%d" % (pos[0], count))


def cmd_button(argv):
    pos, opt = parse(argv, flags=("yes", "shot", "hid"), options=("via", "out"))
    if "hid" in opt:
        # A system key of a virtual device: by name, or the number of any usage of the Consumer page
        name_of = pos[0].lower() if len(pos) == 1 else ""
        usage = SYSTEM_KEYS.get(name_of)
        if usage is None:
            usage = usage_number(name_of)
            if not 1 <= usage <= 0x29C:
                raise Fail(1, "button home|side|volup|voldown|mute --hid, or the number of a Consumer usage (1..668)")
        if usage not in (SYSTEM_KEYS["volup"], SYSTEM_KEYS["voldown"], SYSTEM_KEYS["mute"]) and "yes" not in opt:
            raise Fail(1, LEAVES % ("button %s" % name_of))
        server, name = target(opt)
        told = {}
        acted(opt, lambda: told.update(hid_steps(server, name, [("hid", {"hid": "consumer", "usage": usage})])),
              "button %s by the keys" % name_of, own=False)
        return
    if len(pos) != 1 or pos[0] not in ("home", "side"):
        raise Fail(1, "button home|side --yes (with --hid also volup, voldown, mute)")
    if "yes" not in opt:
        raise Fail(1, LEAVES % ("button %s" % pos[0]))
    server, name = target(opt)
    acted(opt, lambda: post_touch(server, name, {"button": pos[0]}), "button %s" % pos[0], own=False)


def on_off(v):
    return "on" if v is True else "off" if v is False else "unknown"


def cmd_hid(argv):
    pos, opt = parse(argv, flags=("json",), options=("via",))
    server, name = target(opt)
    what = pos[0] if pos else "state"
    if what in ("state", "services") and len(pos) <= 1:
        answer, text = hid_raw(server, name, {"hid": what})
        if "json" in opt or what == "services":
            return out(text)
        if not answer.get("can"):
            return out("devices    this iOS has no way to make them")
        made = answer.get("devices") if isinstance(answer.get("devices"), dict) else {}
        names = []
        for kind in HID_KINDS:
            d = made.get(kind)
            if isinstance(d, dict):
                names.append("%s (%s)" % (kind, d.get("service") or "its service was not found"))
        out("devices    " + (", ".join(names) if names else "none made yet"))
        a = answer.get("assistiveTouch")
        return out("assistive  " + on_off(a) + (": an iPhone has a pointer only with AssistiveTouch on (iphone hid assistive on)"
                                                if a is False else ""))
    if what == "off" and len(pos) <= 2:
        answer = hid(server, name, {"hid": "off", "device": pos[1]} if len(pos) == 2 else {"hid": "off"})
        gone = answer.get("removed") or []
        return out("removed    " + (", ".join(str(g) for g in gone) if gone else "nothing"))
    if what == "assistive" and len(pos) == 2 and pos[1] in ("on", "off"):
        answer = hid(server, name, {"hid": "assistive", "on": pos[1] == "on"})
        now = answer.get("assistiveTouch")
        out("assistive  %s (was %s)" % (on_off(now), on_off(answer.get("was"))))
        if now is not (pos[1] == "on"):
            raise Fail(1, "the phone did not take the switch%s: the person switches it in Settings, Accessibility, "
                          "Touch, AssistiveTouch" % (" (the screen broadcast cannot reach it: ask without --via screen)"
                                                    if opt.get("via") == "screen" else ""))
        return
    raise Fail(1, "hid [state|services] [--json], hid off [device], hid assistive on|off (all with [--via app|screen])")


def cmd_touch(argv):
    pos, opt = parse(argv, options=("via",))
    server, name = target(opt)
    if not pos:
        status, _, data = server.request("GET", server.base + name)
        check(status, "touch")
        return out(data.decode("utf-8", "replace"))
    if pos[0].lstrip().startswith("{"):
        try:
            payload = json.loads(" ".join(pos))
        except ValueError:
            raise Fail(1, "not JSON: " + " ".join(pos))
    else:
        payload = pairs(pos)
    if isinstance(payload, dict) and isinstance(payload.get("hid"), str):
        # A request of a virtual device is answered with what was made and sent: shown as it came
        answer, text = hid_raw(server, name, payload)
        out(text)
        if answer.get("error"):
            raise Fail(1, "the phone answered with an error")
        return
    post_touch(server, name, payload)
    out("sent")


# --- the page LiteBro shows: test commands of the phone (Remote.swift), no fingers involved ---

def address(url):
    """An address as iOS reads it: no space and no letter outside ASCII, the scheme in small letters."""
    scheme, sep, rest = url.strip().partition("://")
    if not sep:
        scheme, rest = "https", url.strip()
    return scheme.lower() + "://" + urllib.parse.quote(rest, safe="-._~:/?#[]@!$&'()*+,;=%")


def remote(name, payload=None, timeout=None):
    """POST _remote/<name> with JSON in and out. Returns (status, answer)."""
    files = need("files")
    status, _, data = files.request("POST", files.base + "_remote/" + urllib.parse.quote(name, safe=""),
                                    body=json.dumps(payload or {}).encode("utf-8"),
                                    headers={"Content-Type": "application/json"}, timeout=timeout)
    try:
        answer = json.loads(data.decode("utf-8")) if data else {}
    except (ValueError, RecursionError):
        if status == 200:
            raise Fail(1, "the phone's answer to %s is not JSON this helper can read (%d bytes)" % (name, len(data)))
        answer = {}
    if not isinstance(answer, dict):
        answer = {"result": answer}
    if status == 403:
        raise Fail(3, "the phone refused (403): touch control is not switched on with the screen permission, or the "
                      "permission ran out")
    if status == 405:
        raise Fail(1, "this build of LiteBro has no page commands: update it on the phone (iphone install)")
    if status == 404 and answer.get("error"):
        raise Fail(1, "the phone does not know the command %s" % name)
    if status == 400:
        raise Fail(1, "the phone did not take the request: wrong or missing %s" % answer.get("error", "value"))
    if status not in (200, 409, 504):
        check(status, name, ok=())
    return status, answer


def show_page(state, as_json=False):
    if as_json:
        return out(json.dumps(state))
    if state.get("error"):
        raise Fail(1, "LiteBro has no browser to ask: %s" % state["error"])
    out("url      " + (state.get("url") or "(the tiles: no page)"))
    out("title    " + (state.get("title") or ""))
    out("loading  " + ("yes" if state.get("loading") else "no"))
    out("tabs     %s" % state.get("tabs", "?"))


def cmd_page(argv):
    _, opt = parse(argv, flags=("json",))
    show_page(remote("state")[1], "json" in opt)


def cmd_open(argv):
    pos, opt = parse(argv, flags=("new-tab", "json"), options=("wait",))
    if len(pos) != 1:
        raise Fail(1, "open <address> [--new-tab] [--wait 20]")
    wait = number(opt, "wait", 20.0)
    _, state = remote("open", {"url": address(pos[0]), "newTab": "new-tab" in opt})
    deadline = time.monotonic() + wait
    while state.get("loading") and time.monotonic() < deadline:
        time.sleep(0.5)
        state = remote("state")[1]
    show_page(state, "json" in opt)
    if state.get("loading"):
        note("note: the page is still loading after %g s" % wait)


def cmd_js(argv):
    pos, opt = parse(argv, flags=("json",), options=("file", "timeout"))
    if "file" in opt and not pos:
        try:
            with open(opt["file"], "r", encoding="utf-8-sig") as f:
                code = f.read()
        except OSError:
            raise Fail(1, "no such file here: " + opt["file"])
    elif pos and "file" not in opt:
        code = " ".join(pos)
    else:
        raise Fail(1, "js <code>, or js --file <file>: the body of an async function, its return comes back")
    seconds = number(opt, "timeout", 20.0)
    status, answer = remote("js", {"code": code, "timeout": seconds}, timeout=seconds + 5)
    if status == 409:
        raise Fail(1, "no page is open in the current tab (it shows the tiles): open an address first")
    if status == 504:
        raise Fail(1, "the page's code did not finish in %g s" % seconds)
    if "error" in answer:
        raise Fail(1, "the page's code failed: %s" % answer["error"])
    result = answer.get("result")
    out(result if isinstance(result, str) and "json" not in opt else json.dumps(result))


def cmd_click(argv):
    pos, opt = parse(argv, flags=("shot", "app"), options=("out", "of"))
    if len(pos) != 2:
        raise Fail(1, "click <x> <y>")
    x, y = coordinate(pos[0], "w", opt), coordinate(pos[1], "h", opt)
    met = []

    def more():
        m = met[0] if met else {}
        return ", under the point: %s, control: %s" % (m.get("hit") or "nothing", m.get("control") or "none")

    acted(opt, lambda: met.append(remote("click", {"x": x, "y": y})[1]), "click %.4f %.4f" % (x, y), more)
    if met and not met[0].get("control"):
        note("note: there is no button or switch of LiteBro at that point, so nothing was pressed. click does not "
             "press what a page draws: use js for a page (document.querySelector(...).click()).")


def cmd_remote(argv):
    pos, _ = parse(argv)
    if not pos:
        raise Fail(1, "remote <name> [json | key=value ...]")
    if pos[0] == "shot":
        raise Fail(1, "shot gives a picture, not JSON: iphone shot --app")
    if len(pos) > 1 and pos[1].lstrip().startswith("{"):
        try:
            payload = json.loads(" ".join(pos[1:]))
        except ValueError:
            raise Fail(1, "not JSON: " + " ".join(pos[1:]))
    else:
        payload = pairs(pos[1:])
    status, answer = remote(pos[0], payload)
    out(json.dumps(answer))
    return 0 if status == 200 else 1


# --- the app ---

def read_log(server, size=256 * 1024):
    for rel in LOGS:
        status, _, data = server.request("GET", server.path(rel), headers={"Range": "bytes=-%d" % size})
        if status in (200, 206):
            return rel, data.decode("utf-8", "replace")
        if status != 404:
            check(status, rel)
    raise Fail(4, "LiteBro's log is not there (%s)" % " or ".join(LOGS))


def cmd_log(argv):
    pos, opt = parse(argv, flags=("launch",), options=("tail",))
    _, text = read_log(need("files"))
    lines = text.splitlines()
    if "launch" in opt:
        starts = [i for i, l in enumerate(lines) if l.startswith("===== launch")]
        if starts:
            first = starts[-1]
            # A launch that says the one before did not finish is shown with it: that one is where it went wrong
            if len(starts) > 1 and any(l.startswith("!! the last launch did not finish") for l in lines[first:]):
                first = starts[-2]
            lines = lines[first:]
        return out("\n".join(lines))
    out("\n".join(lines[max(0, len(lines) - number(opt, "tail", 60, int)):]))


def app_line(server):
    """`LiteBro 1.9.0 build 45363f3, iOS 16.2.0, iPhone14,5` of the last launch in the log."""
    try:
        _, text = read_log(server, 64 * 1024)
    except Fail:
        return None
    found = None
    for l in text.splitlines():
        if l.startswith("LiteBro ") and " build " in l:
            found = l
    return found


def probe_files(server):
    """What the files address answers: scope, writable, taps."""
    status, _, data = server.request("PROPFIND", server.base, headers={"Depth": "1"})
    if status == 404:
        return {"ok": False, "why": "wrong address: the phone answers 404 (an old secret? access was opened again)"}
    if status != 207:
        return {"ok": False, "why": "not the files address: it answers %d to a folder listing" % status}
    whole = b"Media" in data and b"Library" in data
    status, _, _ = server.request("PROPPATCH", server.base)
    writable = status == 207
    status, _, data = server.request("GET", server.base + "_touch")
    taps = status == 200
    return {"ok": True, "whole": whole, "writable": writable, "taps": taps,
            "hid": data.decode("utf-8", "replace") if taps else ""}


def mouse_line(server, touch_report):
    """What `status` says of the virtual mouse and keyboard."""
    try:
        known = json.loads(touch_report).get("hid") is True
    except (ValueError, AttributeError):
        known = False
    if not known:
        return "not in this build of LiteBro (the virtual mouse and keyboard came later: iphone install)"
    try:
        answer, _ = hid_raw(server, "_touch", {"hid": "state"})
    except Fail as e:
        return "no answer (%s)" % e
    if not answer.get("can"):
        return "this iOS has no way to make a virtual mouse"
    a = answer.get("assistiveTouch")
    return "virtual mouse and keyboard, AssistiveTouch " + (
        "off (the mouse taps only with it on: iphone hid assistive on)" if a is False else on_off(a))


def probe_screen(server):
    status, _, data = server.request("GET", server.base)
    if status == 404:
        return {"ok": False, "why": "wrong address: the phone answers 404 (an old secret? the screen was allowed again)"}
    if status != 200 or b"stream" not in data:
        return {"ok": False, "why": "not the screen address"}
    return {"ok": True}


def kind_of(url):
    """Which of the two addresses this is, by asking it: 'files', 'screen' or the reason it is neither."""
    server = Server(url, timeout=5.0)
    try:
        status, r, data = server.request("OPTIONS", server.base)
    except Fail as e:
        # Nothing answers: the screen address is on 8081 and is silent until the broadcast runs
        return ("screen" if server.port == 8081 else "files"), str(e)
    finally:
        server.close()
    if r.getheader("DAV"):
        return "files", None
    if status == 200 and b"stream" in data:
        return "screen", None
    if status == 404:
        return ("screen" if server.port == 8081 else "files"), "wrong address: the phone answers 404 (an old secret?)"
    return None, "neither the files nor the screen address of LiteBro (it answers %d)" % status


def report(state, as_json=False):
    """The lines of `status`; returns the exit code."""
    info = {}
    code = 0
    lines = []
    if state.get("files"):
        server = Server(state["files"], timeout=5.0)
        try:
            p = probe_files(server)
        except Fail as e:
            p = {"ok": False, "why": str(e)}
            code = 2
        info["files"] = dict(p, url=server.url)
        if p["ok"]:
            lines.append("files   ok, %s, %s" % ("whole phone (/var/mobile)" if p["whole"] else "LiteBro folder only",
                                                 "writable" if p["writable"] else "read-only"))
            lines.append("taps    " + ("allowed" if p["taps"] else "off (touch control is not switched on, or the screen permission ran out)"))
            if p["taps"]:
                info["mouse"] = mouse_line(server, p["hid"])
                lines.append("mouse   " + info["mouse"])
            app = app_line(server)
            if app:
                info["app"] = app
                lines.append("app     " + app)
        else:
            lines.append("files   " + p["why"])
            code = code or 4
            if state.get("code"):
                lines.append("find    iphone connect (finds the phone again by the kept key: new IP, home or cloud)")
        server.close()
    else:
        lines.append("files   not set")
    if state.get("screen"):
        server = Server(state["screen"], timeout=5.0)
        try:
            p = probe_screen(server)
        except Fail as e:
            p = {"ok": False, "why": str(e)}
        info["screen"] = dict(p, url=server.url)
        lines.append("screen  " + ("ok, the broadcast runs" if p["ok"] else p["why"]))
        server.close()
    else:
        lines.append("screen  not set")
    if as_json:
        out(json.dumps(info))
    else:
        for l in lines:
            out(l)
    return code


# --- the key: one code from the phone instead of the addresses ---

KEY_PREFIX = "litebro-cloud:"
FILE_PORTS = [8080] + list(range(8082, 8090))
SCREEN_PORT = 8081


def parse_key(code):
    """(relay, key bytes) of litebro-cloud:<relay>/#<key>"""
    code = code.strip()
    if not code.startswith(KEY_PREFIX) or "#" not in code:
        raise Fail(1, "not a key of LiteBro: it looks like litebro-cloud:https://ppng.io/#<key>")
    relay, key = code[len(KEY_PREFIX):].rsplit("#", 1)
    try:
        raw = base64.urlsafe_b64decode(key + "=" * (-len(key) % 4))
    except ValueError:
        raw = b""
    if len(raw) != 32:
        raise Fail(1, "the key is cut or changed: copy it again on the phone")
    return relay.rstrip("/"), raw


def secret_of(key, label):
    """The secret of an address, as the phone makes it (ClaudeAccess.secret): 16 bytes of HMAC-SHA256, base64url."""
    mac = hmac.new(key, label.encode(), hashlib.sha256).digest()[:16]
    return base64.urlsafe_b64encode(mac).decode().rstrip("=")


def local_networks():
    """The private IPv4 addresses of this machine: the phone is looked for in their /24."""
    ips = set()
    for target in ("10.255.255.255", "172.31.255.255", "192.168.255.255"):
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect((target, 1))
            ips.add(s.getsockname()[0])
        except OSError:
            pass
        finally:
            s.close()
    try:
        ips.update(socket.gethostbyname_ex(socket.gethostname())[2])
    except OSError:
        pass

    def private(ip):
        a = [int(x) for x in ip.split(".")]
        return a[0] == 10 or (a[0] == 172 and 16 <= a[1] < 32) or (a[0] == 192 and a[1] == 168)
    return sorted(ip for ip in ips if ip.count(".") == 3 and private(ip))


def answers_as_files(host, port, token, timeout=1.5):
    server = Server("http://%s:%d/%s/" % (host, port, token), timeout=timeout)
    try:
        status, _, _ = server.request("GET", server.base)
        return status == 200
    except Fail:
        return False
    finally:
        server.close()


def find_phone(token, hint=None):
    """(host, port) of the phone's files in this network, or None. The last host first, then every /24 around."""
    # LITEBRO_IPHONE_SCAN: hosts to try instead of the networks around, host or host:port (for tests)
    listed = [h.strip() for h in (os.environ.get("LITEBRO_IPHONE_SCAN") or "").split(",") if h.strip()]
    for h in listed:
        if ":" in h:
            host, port = h.rsplit(":", 1)
            if answers_as_files(host, int(port), token):
                return host, int(port)
    listed = [h for h in listed if ":" not in h]
    if hint and not os.environ.get("LITEBRO_IPHONE_SCAN"):
        for port in FILE_PORTS:
            if answers_as_files(hint, port, token):
                return hint, port
    hosts = listed
    if not hosts and not os.environ.get("LITEBRO_IPHONE_SCAN"):
        mine = local_networks()
        for ip in mine:
            net = ip.rsplit(".", 1)[0]
            hosts += ["%s.%d" % (net, i) for i in range(1, 255) if "%s.%d" % (net, i) not in mine]
    for ports in ([8080], FILE_PORTS[1:]):
        open_ = []
        lock = threading.Lock()
        jobs = [(h, p) for h in hosts for p in ports]

        def work():
            while True:
                with lock:
                    if not jobs:
                        return
                    h, p = jobs.pop()
                s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                s.settimeout(0.6)
                try:
                    if s.connect_ex((h, p)) == 0:
                        with lock:
                            open_.append((h, p))
                except OSError:
                    pass
                finally:
                    s.close()
        threads = [threading.Thread(target=work, daemon=True) for _ in range(min(128, len(jobs)) or 1)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        for h, p in sorted(open_):
            if answers_as_files(h, p, token):
                return h, p
    return None


def through_cloud(code):
    """The cloud bridge (iphone-cloud.py) started with the key: (files port, screen port) at 127.0.0.1."""
    bridge = os.path.join(os.path.dirname(os.path.abspath(__file__)), "iphone-cloud.py")
    r = subprocess.run([sys.executable, bridge, "start", code], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                       timeout=120, env=dict(os.environ, LITEBRO_CLOUD=code))
    if r.returncode != 0:
        raise Fail(2, "not found in this network, and not through the cloud either: %s"
                   % (r.stderr.decode("utf-8", "replace").strip().replace("error: ", "") or "the bridge failed"))
    state_file = os.environ.get("LITEBRO_CLOUD_STATE") or os.path.join(os.path.expanduser("~"), ".litebro-cloud.json")
    with open(state_file, encoding="utf-8") as f:
        bridge_state = json.load(f)
    return int(bridge_state["files_port"]), int(bridge_state["screen_port"])


def connect_by_key(code, opt):
    global TIMEOUT
    relay, key = parse_key(code)
    files_token, screen_token = secret_of(key, "litebro files"), secret_of(key, "litebro screen")
    state = load_state()
    hint = None
    if state.get("files") and not state.get("cloud"):
        hint = urllib.parse.urlsplit(state["files"]).hostname
    found = None if "cloud" in opt else find_phone(files_token, hint)
    state = {"code": code}
    if found:
        host, port = found
        state.update(files="http://%s:%d/%s/" % (host, port, files_token),
                     screen="http://%s:%d/%s/" % (host, int(os.environ.get("LITEBRO_IPHONE_SCREEN_PORT") or SCREEN_PORT),
                                                  screen_token), cloud=False)
        out("found   %s in this network" % host)
    elif "lan" in opt:
        raise Fail(2, "the phone is not found in this network: on the phone LiteBro, menu \"...\", \"Access from PC\", "
                      "\"Full access for Claude\" (and LiteBro on the screen, the phone in the same Wi-Fi)")
    else:
        files_port, screen_port = through_cloud(code)
        state.update(files="http://127.0.0.1:%d/%s/" % (files_port, files_token),
                     screen="http://127.0.0.1:%d/%s/" % (screen_port, screen_token), cloud=True)
        if not os.environ.get("LITEBRO_IPHONE_TIMEOUT"):
            TIMEOUT = 40.0
        out("found   through the cloud (%s); each request takes about a second" % relay)
    save_state(state)
    code_ = report(state)
    out("saved   " + STATE)
    return code_


def cmd_connect(argv):
    pos, opt = parse(argv, options=("files", "screen"), flags=("lan", "cloud"))
    keys = [p for p in pos if p.strip().startswith(KEY_PREFIX)]
    if keys or (not pos and not ("files" in opt or "screen" in opt)):
        code = keys[0] if keys else (os.environ.get("LITEBRO_CLOUD") or load_state().get("code"))
        if not code:
            raise Fail(1, "connect <key>: the key the phone gives for Claude (litebro-cloud:...), or the addresses")
        return connect_by_key(code, opt)
    if len(pos) > 2 or not (pos or opt):
        raise Fail(1, "connect <address> [<address>], or connect --files <address> --screen <address>: "
                      "the addresses the phone shows")
    state = load_state()

    def full(url):
        return url if "://" in url else "http://" + url

    for kind in ("files", "screen"):
        if kind in opt:
            state[kind] = Server(full(opt[kind])).url
    for url in pos:
        kind, why = kind_of(full(url))
        if kind is None:
            raise Fail(1, "%s: %s" % (url, why))
        state[kind] = Server(full(url)).url
    if not any(urllib.parse.urlsplit(state.get(k) or "").hostname == "127.0.0.1" for k in ("files", "screen")):
        state.pop("cloud", None)
    state.pop("shot", None)
    save_state(state)
    code = report(state)
    out("saved   " + STATE)
    return code


def cmd_status(argv):
    _, opt = parse(argv, flags=("json",))
    state = load_state()
    if not state.get("files") and not state.get("screen"):
        raise Fail(1, "no address yet: iphone connect <address from the phone>")
    return report(state, "json" in opt)


def cmd_forget(argv):
    parse(argv)
    try:
        os.remove(STATE)
    except OSError:
        pass
    out("forgotten")


def cmd_wait(argv):
    pos, opt = parse(argv, options=("seconds",))
    kind = pos[0] if pos else "files"
    if kind not in ("files", "screen"):
        raise Fail(1, "wait [files|screen] [--seconds 120]")
    seconds = number(opt, "seconds", 120.0)
    deadline = time.monotonic() + seconds
    while True:
        server = need(kind)
        server.timeout = min(3.0, TIMEOUT)
        try:
            p = probe_files(server) if kind == "files" else probe_screen(server)
            if p["ok"]:
                return out("%s answers" % kind)
            why = p["why"]
        except Fail as e:
            why = str(e)
        finally:
            server.close()
        if time.monotonic() >= deadline:
            raise Fail(2, "%s did not answer in %g s: %s" % (kind, seconds, why))
        time.sleep(2)


def whole_phone(files):
    """Whether the build on the phone shares all of /var/mobile (LiteBro.tipa) and not LiteBro's folder alone."""
    names = [e["name"] for e in propfind(files, "")[1] if e["dir"]]
    return "Media" in names and "Containers" in names


def litebro_documents(files):
    """LiteBro's own folder in the Files app of the phone, as a path of the shared root."""
    if not whole_phone(files):
        return ""  # the build that shares only that folder: the root is it
    try:
        _, text = read_log(files, 64 * 1024)
    except Fail:
        text = ""
    home = None
    for l in text.splitlines():
        if l.startswith("data /var/mobile/"):
            home = l[len("data /var/mobile/"):].strip().strip("/")
    if not home:
        base = "Containers/Data/Application"
        for e in propfind(files, base)[1]:
            try:
                name = read_plist(files, join(base, e["name"]) + "/.com.apple.mobile_container_manager.metadata.plist").get("MCMMetadataIdentifier")
            except Fail:
                continue
            if name == "io.github.ronanime-arch.LiteBro":
                home = join(base, e["name"])
                break
    if not home:
        raise Fail(4, "LiteBro's own folder was not found on the phone")
    return home + "/Documents"


def github_token():
    for name in ("GH_TOKEN", "GITHUB_TOKEN"):
        if os.environ.get(name):
            return os.environ[name].strip()
    try:
        r = subprocess.run(["gh", "auth", "token"], capture_output=True, text=True, timeout=20)
        return r.stdout.strip() if r.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError):
        return ""


def own_build_url():
    """The signed address of LiteBro-PC-install.tipa of the draft release "ios": a draft is seen only with
    a token of someone who may write to the repository, and the token goes only to the API, never to the
    phone (the address it redirects to works for an hour without it)."""
    import urllib.error
    import urllib.request
    token = github_token()
    if not token:
        raise Fail(1, "the iOS build is not public (a draft release): give a GitHub token of the owner in GH_TOKEN "
                      "or sign in with gh (gh auth login), or pass a build file: iphone install <file.tipa>")
    api = (os.environ.get("LITEBRO_GITHUB_API") or "https://api.github.com").rstrip("/")
    head = {"Authorization": "token " + token, "User-Agent": "litebro-iphone", "X-GitHub-Api-Version": "2022-11-28"}

    class Stay(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *a, **k):
            return None

    opener = urllib.request.build_opener(Stay)
    try:
        with opener.open(urllib.request.Request(api + "/repos/%s/releases?per_page=100" % OWN_REPO,
                                                headers=dict(head, Accept="application/vnd.github+json")), timeout=30) as r:
            releases = json.loads(r.read().decode("utf-8"))
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise Fail(2, "GitHub did not give the releases: %s" % e)
    asset = None
    for rel in releases:
        if rel.get("tag_name") == "ios" and rel.get("draft"):
            asset = next((a for a in rel.get("assets") or [] if a.get("name") == OWN_FILE), None)
            break
    if not asset:
        raise Fail(4, "no %s in the draft release \"ios\" for this token: the token cannot see drafts (it must "
                      "belong to the owner, with access to the repository) or the iOS build has not run yet" % OWN_FILE)
    try:
        r = opener.open(urllib.request.Request(asset["url"], headers=dict(head, Accept="application/octet-stream")), timeout=30)
        r.close()
        raise Fail(2, "GitHub gave the file itself instead of its address")
    except urllib.error.HTTPError as e:
        where = e.headers.get("Location") if e.code in (301, 302, 303, 307, 308) else None
        if not where:
            raise Fail(2, "GitHub did not give the address of the build (%d)" % e.code)
        return where
    except (urllib.error.URLError, OSError) as e:
        raise Fail(2, "GitHub did not give the address of the build: %s" % e)


def cmd_install(argv):
    pos, opt = parse(argv, flags=("latest", "whole-phone"))
    if len(pos) > 1:
        raise Fail(1, "install (the build of the draft release ios), or install <file.tipa> (a file for TrollStore, opened by hand)")
    files = need("files")
    if not pos and "whole-phone" not in opt and not whole_phone(files):
        raise Fail(1, "this phone has the build that shares only LiteBro's folder (LiteBro-Browser.tipa), and install puts "
                      "the released LiteBro.tipa over it: the whole-phone build, which is not in Settings and cannot be the "
                      "default browser. Ask the person first, then add --whole-phone. To stay on the Browser build, pass "
                      "its file: iphone install LiteBro-Browser.tipa")
    if not pos:
        # The phone installs by itself only LiteBro's own build, by a signed address of its file on GitHub
        url = own_build_url()
        status, _, _ = files.request("POST", files.base + "_install", body=json.dumps({"url": url}).encode("utf-8"),
                                     headers={"Content-Type": "application/json"})
        if status == 403:
            raise Fail(3, "the phone refused the install (403): it needs touch control switched on with the screen permission")
        if status == 409:
            raise Fail(3, "the phone did not start the install (409): its command would open the system Magnifier, not "
                          "TrollStore. Switch on URL Scheme in TrollStore's settings on the phone, then try again")
        check(status, "install", ok=(202,))
        out("asked the phone to install " + OWN_FILE + " of the draft release ios")
        return out("TrollStore opens on the phone and installs it (the person confirms there if it asks). LiteBro closes: "
                   "the person opens it again and opens access again, then connect with the new addresses.")
    source = pos[0]
    if not os.path.isfile(source):
        raise Fail(1, "no such file here: " + source)
    # Any other build goes to the phone as a file; the person opens it with TrollStore
    name = os.path.basename(os.path.abspath(source))
    rel = join(litebro_documents(files), name)
    size = upload(files, source, rel)
    out("uploaded %s (%d bytes)" % (rel, size))
    out("The phone installs by itself only the build of the draft release ios (iphone install). For this file the person opens the "
        "Files app on the phone, On My iPhone, LiteBro, %s, Share, TrollStore, Install." % name)


COMMANDS = {
    "connect": cmd_connect, "status": cmd_status, "forget": cmd_forget, "wait": cmd_wait,
    "ls": cmd_ls, "tree": cmd_tree, "find": cmd_find, "du": cmd_du, "cat": cmd_cat, "plist": cmd_plist, "apps": cmd_apps,
    "get": cmd_get, "put": cmd_put, "mkdir": cmd_mkdir, "rm": cmd_rm,
    "mv": lambda a: move(a, "MOVE", "mv"), "cp": lambda a: move(a, "COPY", "cp"),
    "shot": cmd_shot, "watch": cmd_watch,
    "page": cmd_page, "open": cmd_open, "js": cmd_js, "click": cmd_click, "remote": cmd_remote,
    "tap": cmd_tap, "hold": lambda a: cmd_tap(a, hold=True), "swipe": cmd_swipe, "type": cmd_type, "key": cmd_key,
    "button": cmd_button, "touch": cmd_touch, "scroll": cmd_scroll, "hid": cmd_hid,
    "log": cmd_log, "install": cmd_install,
}


def main(argv):
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    if not argv or argv[0] in ("help", "--help", "-h"):
        out(HELP)
        return 0
    global TIMEOUT
    if not os.environ.get("LITEBRO_IPHONE_TIMEOUT") and load_state().get("cloud"):
        TIMEOUT = 40.0  # through the cloud every request goes to the relay and back twice
    command = COMMANDS.get(argv[0])
    if not command:
        note("iphone: unknown command %s (see: iphone help)" % argv[0])
        return 1
    try:
        return command(argv[1:]) or 0
    except Fail as e:
        note("iphone: " + str(e))
        return e.code
    except KeyboardInterrupt:
        return 130
    except OSError as e:
        note("iphone: %s" % e)
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
