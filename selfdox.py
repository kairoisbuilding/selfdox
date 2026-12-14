#!/usr/bin/env python3
"""selfdox: check that a git repo does not give away who you are, before you push it.

    python3 selfdox.py                 scan this repo: every commit, every file, old versions too
    python3 selfdox.py path/to/folder  scan another repo, or a plain folder
    python3 selfdox.py --hook          scan automatically before every git push of this repo
    python3 selfdox.py --add "words"   also look for these (your street, your school, your old handle)
    python3 selfdox.py --allow "name"  this one is public, stop reporting it
    python3 selfdox.py --who           show what it is looking for on this computer

Nothing leaves your computer. Everything it finds is printed masked, so a screenshot is safe to share.
"""
import argparse
import fnmatch
import io
import os
import re
import socket
import struct
import subprocess
import sys
import zipfile
import zlib
from pathlib import Path

CONFIG = Path(os.environ.get("SELFDOX_HOME", Path.home() / ".config" / "selfdox"))
MAX_BYTES = 64 * 1024 * 1024
# Account names that say nothing about the person behind them.
GENERIC = set("""root admin administrator user users username you me yourname your-name your_name name home dev developer
test tester guest shared public default ubuntu debian ec2-user vagrant docker runner runneradmin travis circleci node
app apps www www-data git builder build ci apple mac macbook pc computer localhost desktop laptop server example
foo bar someone somebody whoever xxx""".split())
# The people who live in documentation. Skipped when they show up in a file, unless one of them is you.
EXAMPLES = GENERIC | set("alice bob carol john jane jdoe johndoe john.doe janedoe jane.doe joe".split())
MAILBOXES = r"(?:gmail|googlemail|outlook|hotmail|live|msn|yahoo|ymail|icloud|me|mac|proton|protonmail|pm|aol|gmx|web|mail|yandex|qq|163|126|orange|free|laposte|libero|wp|seznam)"
MAIL_HOST = re.compile(rb"@" + MAILBOXES.encode() + rb"\.[a-z]{2,3}(?:\.[a-z]{2})?\b", re.I)
MAIL_USER = re.compile(rb"[A-Za-z0-9._%+-]{2,64}$")
HOME_PATH = re.compile(rb"(?<![A-Za-z0-9._/-])(?:/Users/|/home/|[A-Za-z]:\\{1,2}Users\\{1,2})([A-Za-z0-9][A-Za-z0-9._ -]{0,40}?)(?=[/\\\"'`\s:;,)\]<>\x00]|\Z)")
LOCI = re.compile(rb"loci\0{4}..[^\0]{0,200}\0.(.{8})", re.S)  # the 3GPP way to store a place in an MP4
COORDS = re.compile(rb"[+-]\d{2}\.\d{2,8}[+-]\d{3}\.\d{2,8}")


def personal_mails(data):
    """Yield (start, address). Starting from the @ keeps this quick on huge minified files."""
    for host in MAIL_HOST.finditer(data):
        user = MAIL_USER.search(data[max(0, host.start() - 64):host.start()])
        if user:
            yield host.start() - len(user.group()), (user.group() + host.group()).decode("utf-8", "replace")


def mask(text):
    """kairos -> k····s. Enough to recognise, not enough to leak in a screenshot."""
    text = " ".join(str(text).split())
    if "@" in text:
        user, _, host = text.partition("@")
        return mask(user) + "@" + host
    return " ".join(w if len(w) < 2 else w[0] + "·" * max(1, len(w) - 2) + (w[-1] if len(w) > 2 else "") for w in text.split(" "))


def run(args, cwd=None, data=None):
    try:
        p = subprocess.run(args, cwd=cwd, input=data, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    except OSError:
        return b""
    return p.stdout if p.returncode == 0 else b""


def text_of(args, cwd=None):
    return run(args, cwd).decode("utf-8", "replace").strip()


def read_list(name):
    try:
        lines = (CONFIG / name).read_text("utf-8").splitlines()
    except OSError:
        return []
    return [line.strip() for line in lines if line.strip() and not line.startswith("#")]


def add_to_list(name, value):
    value = " ".join(value.split())
    if len(value) < 3:
        sys.exit("selfdox: that is too short to search for, give me at least 3 letters")
    have = read_list(name)
    if value.lower() not in (h.lower() for h in have):
        CONFIG.mkdir(parents=True, exist_ok=True)
        path = CONFIG / name
        with open(path, "a", encoding="utf-8") as f:
            f.write(value + "\n")
        os.chmod(path, 0o600)


class Identity:
    """What would give you away: (kind, words) pairs, plus what you said is fine."""

    def __init__(self, words=(), allow=()):
        self.allow = {a.lower() for a in allow}
        self.words = []
        for kind, word in words:
            self.learn(kind, word)

    def learn(self, kind, word):
        word = " ".join((word or "").split())
        if len(word) < 3 or word.lower() in GENERIC or self.is_allowed(word):
            return
        if word.lower() not in (w.lower() for _, w in self.words):
            self.words.append((kind, word))

    def is_allowed(self, word):
        return word.strip().lower() in self.allow

    def mentioned_in(self, data):
        """A quick no for most files, before the careful search."""
        low = data.lower()
        return any(re.split(r"[\s_]+", word)[0].lower().encode("utf-8") in low for _, word in self.words)

    def pattern(self):
        """One regex for everything. 'Ada Lovelace' also finds ada.lovelace, ada_lovelace and AdaLovelace."""
        parts = []
        for i, (_, word) in enumerate(self.words):
            body = r"[\s._-]{0,2}".join(re.escape(p) for p in re.split(r"[\s_]+", word) if p)
            parts.append(rf"(?P<w{i}>{body})")
        if not parts:
            return None
        # Two-letter-longer words like "adapter" must not match the login "ada".
        return re.compile((r"(?<![A-Za-z0-9])(?:" + "|".join(parts) + r")(?![A-Za-z0-9])").encode("utf-8"), re.I)

    def kind_of(self, match):
        return self.words[int(match.lastgroup[1:])][0]

    @classmethod
    def of_this_computer(cls, repo=None):
        me = cls(allow=read_list("allow"))
        # A name or email set for this repo only is the one you chose to show here.
        if repo:
            for key in ("user.name", "user.email"):
                chosen = text_of(["git", "config", "--local", key], repo)
                if chosen:
                    me.allow.add(chosen.lower())
        for word in read_list("words"):
            me.learn("your word", word)
        try:
            import pwd
            account = pwd.getpwuid(os.getuid())
            login, full = account.pw_name, account.pw_gecos.split(",")[0]
        except (ImportError, KeyError):
            login, full = os.environ.get("USERNAME", ""), ""
        me.learn("your full name", full if " " in full.strip() else "")
        me.learn("your login name", login if len(login) > 3 else "")
        me.learn("your git name", text_of(["git", "config", "--global", "user.name"]))
        email = text_of(["git", "config", "--global", "user.email"])
        if "noreply" not in email:
            me.learn("your git email", email)
        names = {socket.gethostname().split(".")[0]}
        if sys.platform == "darwin":
            names |= {text_of(["scutil", "--get", k]) for k in ("ComputerName", "LocalHostName")}
        for name in names:
            # "MacBook-Pro" says nothing, "Adas-MacBook-Pro" does.
            rest = re.sub(r"(?i)(^|[\s_-])(macbook|mac|air|pro|mini|imac|studio|book|laptop|desktop|pc|computer|\d+)(?=$|[\s_-])", " ", name)
            if len(re.sub(r"[^A-Za-z]", "", rest)) >= 4:
                me.learn("your computer's name", name.replace("’", "'"))
        return me


# --- what hides inside files -------------------------------------------------------------------------------------------

def exif_blocks(data):
    """The TIFF block of a JPEG, HEIC, PNG or WebP."""
    # A HEIC file names its "Exif" item in an index first, so only take the ones where the block really starts.
    for m in re.finditer(rb"Exif\0\0(?=II\*\0|MM\0\*)", data):
        yield data[m.end():m.end() + 262144]
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        i = data.find(b"eXIf")
        if i > 0:
            yield data[i + 4:i + 4 + 262144]
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        i = data.find(b"EXIF")
        if i > 0 and data[i + 8:i + 14] != b"Exif\0\0":
            yield data[i + 8:i + 8 + 262144]


def read_exif(tiff):
    """{tag name: value} for the few tags that point at a person or a place."""
    if tiff[:2] not in (b"II", b"MM"):
        return {}
    end = "<" if tiff[:2] == b"II" else ">"
    names = {0x013B: "artist", 0x8298: "copyright", 0x013C: "computer", 0xA430: "owner", 0xA431: "camera serial number", 0xA435: "lens serial number"}
    found, todo, seen = {}, [(struct.unpack(end + "I", tiff[4:8])[0], False)], set()
    while todo:
        at, gps = todo.pop()
        if at in seen or at + 2 > len(tiff):
            continue
        seen.add(at)
        for k in range(struct.unpack(end + "H", tiff[at:at + 2])[0]):
            entry = tiff[at + 2 + 12 * k:at + 14 + 12 * k]
            if len(entry) < 12:
                break
            tag, kind, count, value = struct.unpack(end + "HHII", entry)
            if tag in (0x8769, 0x8825):
                todo.append((value, tag == 0x8825))
            elif gps and tag in (2, 4) and count == 3 and value + 24 <= len(tiff):
                n = struct.unpack(end + "6I", tiff[value:value + 24])
                degrees = sum(n[2 * j] / (n[2 * j + 1] or 1) / 60 ** j for j in range(3))
                if degrees:
                    found["gps"] = True
            elif not gps and tag in names and kind == 2:
                raw = entry[8:8 + count] if count <= 4 else tiff[value:value + count]
                raw = raw.split(b"\0")[0].decode("utf-8", "replace").strip()
                if raw:
                    found[names[tag]] = raw
    return found


def hidden_in(path, data):
    """Yield (sure, what, value) for metadata a text search would miss."""
    head = data[:12]
    if head[:3] == b"\xff\xd8\xff" or head[:4] in (b"\x89PNG", b"RIFF") or head[4:8] == b"ftyp":
        for block in exif_blocks(data):
            try:
                tags = read_exif(block)
            except (struct.error, IndexError):
                continue
            if tags.pop("gps", None):
                yield True, "photo says where it was taken", "GPS position inside"
            for name, value in tags.items():
                yield False, f"photo names its {name}", value
    if head[4:8] == b"ftyp" and (((b"\xa9xyz" in data or b"location.ISO6709" in data) and COORDS.search(data))
                                 or any(m.group(1).strip(b"\0") for m in LOCI.finditer(data))):
        yield True, "video says where it was filmed", "GPS position inside"
    if head[:5] == b"%PDF-":
        texts = [data] + list(inflate_all(data))
        for t in texts:
            m = re.search(rb"/Author\s*(\((?:\\.|[^\\)]){1,200}\)|<[0-9A-Fa-f\s]{2,400}>)", t)
            if m:
                name = pdf_string(m.group(1))
                if name:
                    yield False, "PDF names its author", name
                break
    if head[:4] == b"PK\x03\x04" and path.lower().endswith((".docx", ".xlsx", ".pptx", ".odt", ".ods", ".odp")):
        try:
            z = zipfile.ZipFile(io.BytesIO(data))
            meta = next(n for n in z.namelist() if n in ("docProps/core.xml", "meta.xml"))
            xml = z.read(meta).decode("utf-8", "replace")
        except (zipfile.BadZipFile, StopIteration, RuntimeError, zlib.error):
            return
        people = re.findall(r"<(?:dc:creator|cp:lastModifiedBy|meta:initial-creator)[^>]*>([^<]{2,})<", xml)
        for name in dict.fromkeys(p.strip() for p in people):
            yield False, "document names its author", name


def inflate_all(pdf):
    for m in list(re.finditer(rb"stream\r?\n", pdf))[:400]:
        try:
            yield zlib.decompressobj().decompress(pdf[m.end():], 1 << 20)
        except zlib.error:
            continue


def pdf_string(raw):
    if raw[:1] == b"<":
        try:
            raw = bytes.fromhex(re.sub(rb"\s", b"", raw[1:-1]).decode("ascii"))
        except ValueError:
            return ""
    else:
        raw = re.sub(rb"\\([()\\])", rb"\1", raw[1:-1])
    return (raw[2:].decode("utf-16-be", "replace") if raw[:2] == b"\xfe\xff" else raw.decode("latin-1")).strip("\0 ")


# --- the scan ---------------------------------------------------------------------------------------------------------

class Report:
    def __init__(self):
        self.leaks, self.maybes = {}, {}

    def add(self, sure, where, what, shown):
        key = (where, what, shown)
        box = self.leaks if sure else self.maybes
        box[key] = box.get(key, 0) + 1


def line_of(data, at):
    return data.count(b"\n", 0, at) + 1


def scan_bytes(report, me, rx, where, data, note=""):
    """Look in one file. `note` says if it only exists in an old commit."""
    binary = b"\0" in data[:8192]
    spot = lambda at: where + ("" if binary else f":{line_of(data, at)}") + note
    taken = []
    if rx and me.mentioned_in(data):
        for m in rx.finditer(data):
            taken.append(m.span())
            report.add(True, spot(m.start()), me.kind_of(m), mask(m.group().decode("utf-8", "replace")))
    if rx and binary and not taken:  # Windows programs and Office files keep text as UTF-16
        squeezed = data.replace(b"\0", b"")
        if me.mentioned_in(squeezed):
            for m in rx.finditer(squeezed):
                report.add(True, where + note, me.kind_of(m), mask(m.group().decode("utf-8", "replace")))
    inside = lambda a, b: any(a < y and b > x for x, y in taken)
    for m in HOME_PATH.finditer(data) if b"Users" in data or b"/home/" in data else ():
        name = m.group(1).decode("utf-8", "replace").strip()
        if len(name) > 1 and name.lower() not in EXAMPLES and not me.is_allowed(name) and not inside(*m.span(1)):
            report.add(False, spot(m.start()), "a home folder with a name in it", mask(name))
    for at, mail in personal_mails(data):
        if not me.is_allowed(mail) and not inside(at, at + len(mail)) and mail.partition("@")[0].lower() not in EXAMPLES:
            report.add(False, spot(at), "a personal email address", mask(mail))
    for sure, what, value in hidden_in(where, data):
        if not me.is_allowed(value):
            you = bool(rx and rx.search(value.encode("utf-8")))
            report.add(sure or you, where + note, what, value if sure else mask(value))


def scan_names(report, me, rx, where, text, what=""):
    if rx:
        for m in rx.finditer(text.encode("utf-8")):
            report.add(True, where, me.kind_of(m) + what, mask(m.group().decode("utf-8", "replace")))


def scan_commits(report, me, rx, repo, revs):
    out = run(["git", "log", "--format=%h%x1f%an%x1f%ae%x1f%cn%x1f%ce%x1f%ai%x1f%B%x1e", *revs], repo)
    zones, count = {}, 0
    for record in out.decode("utf-8", "replace").split("\x1e"):
        part = record.strip("\n").split("\x1f")
        if len(part) < 7:
            continue
        count += 1
        short, an, ae, cn, ce, date, message = part[:7]
        zones[date[-5:]] = zones.get(date[-5:], 0) + 1
        for name, mail in {(an, ae), (cn, ce)}:
            # All commits by one person are one finding, not hundreds.
            scan_names(report, me, rx, "commit author", name)
            if rx and rx.search(mail.encode("utf-8")):
                scan_names(report, me, rx, "commit author", mail)
            elif any(personal_mails(mail.encode("utf-8"))) and not me.is_allowed(mail):
                report.add(False, "commit author", "a personal email address", mask(mail))
        scan_names(report, me, rx, f"commit {short}", message, ", in the message")
    for zone, n in zones.items():
        if zone not in ("+0000", "-0000"):
            report.maybes[("commit dates", "your time zone", f"UTC{zone[:3]}:{zone[3:]}")] = n
    return count


def blobs(repo, revs):
    """Yield (path, bytes, in_head) for every version of every file in these commits."""
    current = set()
    for row in run(["git", "ls-tree", "-r", "-z", "HEAD"], repo).split(b"\0"):
        if b"\t" in row:
            current.add(row.split(b"\t")[0].split()[-1].decode())
    paths = {}
    for row in run(["git", "-c", "core.quotepath=off", "rev-list", "--objects", *revs], repo).decode("utf-8", "replace").splitlines():
        sha, _, path = row.partition(" ")
        if path:
            paths.setdefault(sha, path)
    if not paths:
        return
    p = subprocess.Popen(["git", "cat-file", "--batch"], cwd=repo, stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    try:
        for sha, path in paths.items():
            p.stdin.write(sha.encode() + b"\n")
            p.stdin.flush()
            header = p.stdout.readline().split()
            if len(header) < 3:
                continue
            size, body, left = int(header[2]), [], int(header[2])
            while left:
                chunk = p.stdout.read(min(left, 1 << 20))
                if not chunk:
                    return
                left -= len(chunk)
                if size <= MAX_BYTES:
                    body.append(chunk)
            p.stdout.read(1)
            if header[1] == b"blob" and size <= MAX_BYTES:
                yield path, b"".join(body), sha in current
            elif header[1] == b"tag":  # a signed or annotated tag carries a name and an email too
                yield f"tag {path}", b"".join(body), True
    finally:
        p.stdin.close()
        p.stdout.close()
        p.wait()


def ignored(path, globs):
    return any(fnmatch.fnmatch(path, g) or fnmatch.fnmatch(path, g.rstrip("/") + "/*") for g in globs)


def scan(folder, me, revs=None, extra_ignore=()):
    """Scan a repo (all commits, or just `revs`) or a plain folder. Returns (report, commits, files)."""
    report, rx = Report(), me.pattern()
    top = text_of(["git", "rev-parse", "--show-toplevel"], folder)
    globs = list(extra_ignore)
    try:
        lines = (Path(top or folder) / ".selfdoxignore").read_text("utf-8").splitlines()
        globs += [g.strip() for g in lines if g.strip() and not g.startswith("#")]
    except OSError:
        pass
    commits, files, names = 0, 0, set()

    def look(path, data, note=""):
        if ignored(path, globs):
            return 0
        if path not in names:
            names.add(path)
            scan_names(report, me, rx, path + note, path, ", in the file name")
        scan_bytes(report, me, rx, path, data, note)
        return 1

    if top:
        wanted = revs or ["--all"]
        commits = scan_commits(report, me, rx, top, wanted)
        for path, data, now in blobs(top, wanted):
            files += look(path, data, "" if now else "  (old version)")
        if not revs:  # and what you changed but did not commit yet
            listed = run(["git", "ls-files", "-z", "--modified", "--others", "--exclude-standard"], top)
            for raw in filter(None, listed.split(b"\0")):
                path = raw.decode("utf-8", "replace")
                full = Path(top) / path
                if full.is_file() and not full.is_symlink() and full.stat().st_size <= MAX_BYTES:
                    files += look(path, full.read_bytes(), "  (not committed)")
    else:
        for root, dirs, entries in os.walk(folder):
            dirs[:] = sorted(d for d in dirs if d not in (".git", "node_modules", ".venv", "__pycache__"))
            for name in sorted(entries):
                full = Path(root) / name
                if full.is_file() and not full.is_symlink() and full.stat().st_size <= MAX_BYTES:
                    files += look(str(full.relative_to(folder)), full.read_bytes())
    return report, commits, files


# --- talking to you ---------------------------------------------------------------------------------------------------

def show(report, commits, files, strict=False, out=sys.stdout):
    color = out.isatty() and not os.environ.get("NO_COLOR")
    paint = lambda code, s: f"\033[{code}m{s}\033[0m" if color else s
    say = lambda s="": print(s, file=out)

    def table(box):
        rows = sorted(box.items(), key=lambda kv: kv[0])
        wide = min(44, max(len(k[0]) for k, _ in rows))
        for (where, what, shown), n in rows[:60]:
            say(f"  {where.ljust(wide)}  {what}: {shown}" + (f"  x{n}" if n > 1 else ""))
        if len(rows) > 60:
            say(f"  … and {len(rows) - 60} more")

    if report.leaks:
        say(paint("1;31", "This gives you away"))
        table(report.leaks)
        say()
    if report.maybes:
        say(paint("1;33", "Worth a look"))
        table(report.maybes)
        say()
    places = " ".join(k[0] for k in report.leaks) + " " + " ".join(k[0] for k in report.maybes)
    if "commit author" in places:
        say("Commits: set a public name for this repo with  git config user.name / user.email  (GitHub gives you a noreply address).")
    if "commit dates" in places:
        say("Dates: commit with  TZ=UTC git commit  to keep your time zone to yourself.")
    if "(old version)" in places:
        say("Old versions: deleting the line is not enough, anyone can open the old commit. Rewrite history, or start a fresh repo.")
    if any("where it was" in k[1] for k in report.leaks):
        say("Photos and videos: export a copy without location, then replace the file.")
    scanned = f"{commits} commits, {files} file versions" if commits else f"{files} files"
    if report.leaks:
        say(paint("1;31", f"Not safe to push. {len(report.leaks)} to fix") + f"  ({scanned})")
    elif report.maybes:
        say(f"Nothing that is surely you. {len(report.maybes)} to look at  ({scanned})")
    else:
        say(paint("1;32", "Clean.") + f" Nothing here points to you  ({scanned})")
    return 1 if report.leaks or (strict and report.maybes) else 0


HOOK_MARK = "# selfdox pre-push"


def install_hook(folder):
    top = text_of(["git", "rev-parse", "--show-toplevel"], folder)
    if not top:
        sys.exit("selfdox: this is not a git repo")
    hooks = Path(top, text_of(["git", "rev-parse", "--git-path", "hooks"], top))
    path = hooks / "pre-push"
    if path.exists() and HOOK_MARK not in path.read_text("utf-8", "replace"):
        sys.exit(f"selfdox: you already have a pre-push hook, I left it alone. Add this line to it:\n  python3 '{Path(__file__).resolve()}' --pre-push \"$1\"")
    hooks.mkdir(parents=True, exist_ok=True)
    script = str(Path(__file__).resolve()).replace("'", "'\\''")
    path.write_text(f"#!/bin/sh\n{HOOK_MARK}\nexec python3 '{script}' --pre-push \"$1\"\n", "utf-8")
    path.chmod(0o755)
    print("Done. Every git push of this repo is checked first. To push anyway:  git push --no-verify")


def pre_push(me, folder, remote):
    """git tells a pre-push hook what is about to be pushed on stdin: local ref, local sha, remote ref, remote sha."""
    wanted = []
    for line in sys.stdin.read().splitlines():
        part = line.split()
        if len(part) == 4 and set(part[1]) != {"0"}:
            wanted.append(part[1])
    if not wanted:
        return 0
    # What the other side already has is out there anyway. A first push has nothing, so everything is checked.
    wanted += ["--not", f"--remotes={remote}"]
    return show(*scan(folder, me, wanted), out=sys.stderr)


def main(argv=None):
    ap = argparse.ArgumentParser(prog="selfdox", formatter_class=argparse.RawDescriptionHelpFormatter, description=__doc__)
    ap.add_argument("folder", nargs="?", default=".")
    ap.add_argument("--hook", action="store_true", help="check before every git push of this repo")
    ap.add_argument("--add", metavar="WORDS", help="also look for these words, from now on")
    ap.add_argument("--allow", metavar="WORDS", help="these words are public, stop reporting them")
    ap.add_argument("--ignore", metavar="GLOB", action="append", default=[], help="skip these files (or list them in .selfdoxignore)")
    ap.add_argument("--strict", action="store_true", help="fail on the 'worth a look' list too")
    ap.add_argument("--who", action="store_true", help="show what it looks for on this computer")
    ap.add_argument("--pre-push", metavar="REMOTE", help=argparse.SUPPRESS)
    a = ap.parse_args(argv)
    if a.add:
        add_to_list("words", a.add)
        print(f"Added. I now also look for {mask(a.add)}")
        return 0
    if a.allow:
        add_to_list("allow", a.allow)
        print(f"OK, {a.allow} is public")
        return 0
    folder = Path(a.folder).expanduser().resolve()
    if not folder.is_dir():
        sys.exit(f"selfdox: there is no folder {a.folder}")
    if a.hook:
        install_hook(folder)
        return 0
    me = Identity.of_this_computer(folder)
    if a.who:
        print("I look for:" if me.words else "I know nothing about you yet. Add words with --add")
        for kind, word in me.words:
            print(f"  {kind}: {mask(word)}")
        return 0
    if a.pre_push is not None:
        return pre_push(me, folder, a.pre_push)
    return show(*scan(folder, me, extra_ignore=a.ignore), strict=a.strict)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(130)
