"""python3 -m unittest    Everything here uses a made-up person, Ada Testwell."""
import contextlib
import io
import os
import struct
import subprocess
import sys
import tempfile
import unittest
import zipfile
import zlib
from pathlib import Path

os.environ["SELFDOX_HOME"] = tempfile.mkdtemp()
import selfdox as sd

ADA = [("your full name", "Ada Testwell"), ("your login name", "adatest"), ("your git email", "ada.t@example.org"), ("your word", "Rue Fictive")]
HERE = Path(__file__).resolve().parent


def who(*allow):
    return sd.Identity(ADA, allow)


def photo(lat=True, artist=None):
    """A minimal JPEG with an EXIF block: GPS position and/or artist."""
    entries, extra, base = [], b"", 8 + 2 + 12 * ((artist is not None) + lat) + 4
    if artist:
        raw = artist.encode() + b"\0"
        entries.append(struct.pack("<HHII", 0x013B, 2, len(raw), base))
        extra += raw
    if lat:
        gps = base + len(extra)
        entries.append(struct.pack("<HHII", 0x8825, 4, 1, gps))
        at = gps + 2 + 24 + 4
        extra += struct.pack("<H", 2) + struct.pack("<HHII", 2, 5, 3, at) + struct.pack("<HHII", 4, 5, 3, at + 24) + b"\0" * 4
        extra += struct.pack("<6I", 48, 1, 51, 1, 30, 1) + struct.pack("<6I", 2, 1, 17, 1, 40, 1)
    tiff = b"II*\0" + struct.pack("<I", 8) + struct.pack("<H", len(entries)) + b"".join(entries) + b"\0" * 4 + extra
    body = b"Exif\0\0" + tiff
    return b"\xff\xd8\xff\xe1" + struct.pack(">H", len(body) + 2) + body + b"\xff\xd9"


class Repo:
    def __init__(self, name="Kairos", email="1+k@users.noreply.github.com", zone="+0000"):
        self.dir = tempfile.mkdtemp()
        self.env = dict(os.environ, GIT_AUTHOR_NAME=name, GIT_COMMITTER_NAME=name, GIT_AUTHOR_EMAIL=email, GIT_COMMITTER_EMAIL=email,
                        GIT_AUTHOR_DATE=f"2026-01-02T03:04:05{zone}", GIT_COMMITTER_DATE=f"2026-01-02T03:04:05{zone}",
                        GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_SYSTEM=os.devnull)
        self.git("init", "-q", "-b", "main")

    def git(self, *args, check=True):
        p = subprocess.run(["git", *args], cwd=self.dir, env=self.env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        if check and p.returncode:
            raise AssertionError(p.stdout.decode())
        return p

    def commit(self, files, message="work"):
        for name, data in files.items():
            path = Path(self.dir, name)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data if isinstance(data, bytes) else data.encode())
        self.git("add", "-A")
        self.git("commit", "-qm", message)

    def scan(self, *allow, revs=None):
        report, _, _ = sd.scan(self.dir, who(*allow), revs)
        return report


class Words(unittest.TestCase):
    def find(self, text, *allow):
        r = sd.Report()
        me = who(*allow)
        sd.scan_bytes(r, me, me.pattern(), "f", text if isinstance(text, bytes) else text.encode())
        return r

    def test_every_way_to_write_a_name(self):
        for text in ("by Ada Testwell.", "ada.testwell", "ada_testwell", "AdaTestwell", "ADA-TESTWELL", "-Users-adatest-code", "/Users/adatest/x", "rue fictive"):
            self.assertEqual(len(self.find(text).leaks), 1, text)

    def test_not_inside_other_words(self):
        for text in ("adatestify", "Canada Testwells", "xadatest"):
            self.assertFalse(self.find(text).leaks, text)

    def test_line_number(self):
        self.assertIn("f:3", [k[0] for k in self.find("a\nb\nadatest").leaks])

    def test_allow(self):
        self.assertFalse(self.find("adatest", "adatest").leaks)

    def test_other_home_folders(self):
        self.assertEqual(len(self.find("open /Users/grace/notes.txt").maybes), 1)
        self.assertEqual(len(self.find(r"C:\Users\Grace H\x").maybes), 1)
        self.assertEqual(len(self.find("it was in `/Users/grace`").maybes), 1)
        self.assertEqual(len(self.find("/home/grace").maybes), 1)
        for text in ("/home/ubuntu/app", "/Users/you/x", "https://shop.example/home/garden/x", "/Users/{id}/posts", "/home/alice/x"):
            self.assertFalse(self.find(text).maybes, text)

    def test_mail(self):
        self.assertEqual(len(self.find("write to grace.h@gmail.com").maybes), 1)
        self.assertFalse(self.find("git@github.com user@example.com you@gmail.com").maybes)

    def test_utf16(self):
        self.assertEqual(len(self.find(b"\0\1" + "Ada Testwell".encode("utf-16-le")).leaks), 1)

    def test_output_is_masked(self):
        out = io.StringIO()
        sd.show(self.find("Ada Testwell, ada.t@example.org, rue fictive"), 0, 1, out=out)
        for secret in ("Testwell", "ada.t@", "fictive"):
            self.assertNotIn(secret.lower(), out.getvalue().lower())


class Files(unittest.TestCase):
    def kinds(self, name, data):
        r = sd.Report()
        sd.scan_bytes(r, sd.Identity(), None, name, data)
        return [k[1] for k in r.leaks], [k[1:] for k in r.maybes]

    def test_photo(self):
        self.assertEqual(self.kinds("a.jpg", photo())[0], ["photo says where it was taken"])
        self.assertEqual(self.kinds("a.jpg", photo(lat=False, artist="Grace H"))[1], [("photo names its artist", "G···e H")])
        self.assertEqual(self.kinds("a.jpg", b"\xff\xd8\xff\xe0 nothing here"), ([], []))

    def test_broken_photo_does_not_crash(self):
        good = photo(artist="Grace H")
        for cut in range(4, len(good), 3):
            self.kinds("a.jpg", good[:cut])

    def test_video(self):
        head = b"\0\0\0\x18ftypqt  "
        self.assertEqual(self.kinds("a.mov", head + b"\xa9xyz\0\x12\x15\xc7+48.8577+002.2950/")[0], ["video says where it was filmed"])
        self.assertEqual(self.kinds("a.mov", head + b"no place")[0], [])
        loci = b"\0\0\0\x23loci\0\0\0\0\0\0Home\0\0" + struct.pack(">II", 0x24B85, 0x30DB92) + b"\0" * 4 + b"earth\0\0"
        self.assertEqual(self.kinds("a.mp4", head + loci)[0], ["video says where it was filmed"])
        self.assertEqual(self.kinds("a.mp4", head + loci.replace(struct.pack(">II", 0x24B85, 0x30DB92), b"\0" * 8))[0], [])

    def test_heic_names_exif_twice(self):
        tiff = photo()[6 + 6:]
        data = b"\0\0\0\x18ftypheic" + b"infe\0\0Exif\0\0\0\0\x1airef" + b"\0\0\0\x06Exif\0\0" + tiff
        self.assertEqual(self.kinds("a.heic", data)[0], ["photo says where it was taken"])

    def test_pdf(self):
        self.assertEqual(self.kinds("a.pdf", b"%PDF-1.4\n<< /Author (Grace H) >>")[1], [("PDF names its author", "G···e H")])
        packed = zlib.compress(b"<< /Author <FEFF0047007200610063006500200048> >>")
        self.assertEqual(self.kinds("a.pdf", b"%PDF-1.5\nstream\n" + packed + b"\nendstream")[1], [("PDF names its author", "G···e H")])

    def test_office(self):
        box = io.BytesIO()
        with zipfile.ZipFile(box, "w") as z:
            z.writestr("docProps/core.xml", "<x><dc:creator>Grace H</dc:creator><cp:lastModifiedBy>Grace H</cp:lastModifiedBy></x>")
        self.assertEqual(self.kinds("a.docx", box.getvalue())[1], [("document names its author", "G···e H")])

    def test_author_that_is_you_is_a_leak(self):
        packed = b"%PDF-1.5\nstream\n" + zlib.compress(b"<< /Author (Ada Testwell) >>") + b"\nendstream"
        for me, leaks, maybes in ((who(), 1, 0), (who("Ada Testwell"), 0, 0), (sd.Identity(), 0, 1)):
            r = sd.Report()
            sd.scan_bytes(r, me, me.pattern(), "a.pdf", packed)
            self.assertEqual((len(r.leaks), len(r.maybes)), (leaks, maybes))


class History(unittest.TestCase):
    def test_clean(self):
        r = Repo()
        r.commit({"a.txt": "hello"})
        report = r.scan()
        self.assertFalse(report.leaks or report.maybes)

    def test_deleted_line_is_still_found(self):
        r = Repo()
        r.commit({"a.txt": "path=/Users/adatest/x"})
        r.commit({"a.txt": "path=~/x"})
        self.assertEqual([k[0] for k in r.scan().leaks], ["a.txt:1  (old version)"])

    def test_not_committed_yet(self):
        r = Repo()
        r.commit({"a.txt": "hello"})
        Path(r.dir, "b.txt").write_text("adatest")
        self.assertEqual([k[0] for k in r.scan().leaks], ["b.txt:1  (not committed)"])

    def test_author_zone_message_and_file_name(self):
        r = Repo("Ada Testwell", "ada.t@example.org", "+0530")
        r.commit({"notes-adatest.txt": "x"}, "fix for Rue Fictive")
        report = r.scan()
        where = " ".join(k[0] + " " + k[1] for k in report.leaks)
        for part in ("commit author your full name", "commit author your git email", "in the message", "in the file name"):
            self.assertIn(part, where)
        self.assertIn(("commit dates", "your time zone", "UTC+05:30"), report.maybes)

    def test_tag_author(self):
        r = Repo()
        r.commit({"a.txt": "x"})
        r.env.update(GIT_COMMITTER_NAME="Ada Testwell")
        r.git("tag", "-a", "v1", "-m", "first")
        self.assertIn("tag v1", " ".join(k[0] for k in r.scan().leaks))

    def test_ignore_file(self):
        r = Repo()
        r.commit({".selfdoxignore": "fixtures/\n", "fixtures/a.txt": "adatest", "b.txt": "x"})
        self.assertFalse(r.scan().leaks)

    def test_names_with_spaces_and_accents(self):
        r = Repo()
        r.commit({"mon été à moi.txt": "adatest"})
        self.assertEqual([k[0] for k in r.scan().leaks], ["mon été à moi.txt:1"])


class Hook(unittest.TestCase):
    """The real thing: git push into a bare repo."""

    def setUp(self):
        self.remote = tempfile.mkdtemp()
        subprocess.run(["git", "init", "-q", "--bare", self.remote], check=True)
        self.home = tempfile.mkdtemp()
        Path(self.home, "words").write_text("Rue Fictive\n")
        self.repo = Repo()
        self.repo.env["SELFDOX_HOME"] = self.home
        self.repo.git("remote", "add", "origin", self.remote)
        subprocess.run([sys.executable, str(HERE / "selfdox.py"), "--hook", self.repo.dir], check=True, stdout=subprocess.DEVNULL, env=self.repo.env)

    def push(self, *args):
        return self.repo.git("push", "-q", "origin", *(args or ("main",)), check=False)

    def test_blocks_a_leak_and_lets_clean_work_through(self):
        self.repo.commit({"a.txt": "hello"})
        p = self.push()
        self.assertEqual(p.returncode, 0, p.stdout.decode())
        self.repo.commit({"a.txt": "I live in Rue Fictive"})
        p = self.push()
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("Not safe to push", p.stdout.decode())
        self.repo.commit({"a.txt": "hello again"})  # fixed on top: the old commit still goes out
        self.assertNotEqual(self.push().returncode, 0)
        self.repo.git("reset", "-q", "--hard", "origin/main")
        self.repo.commit({"a.txt": "hello again"})
        self.assertEqual(self.push().returncode, 0)

    def test_new_branch_is_not_blocked_by_what_is_already_public(self):
        self.repo.commit({"a.txt": "Rue Fictive"})
        self.repo.git("push", "-q", "--no-verify", "origin", "main")
        self.repo.git("checkout", "-qb", "next")
        self.repo.commit({"b.txt": "fine"})
        p = self.push("next")
        self.assertEqual(p.returncode, 0, p.stdout.decode())

    def test_deleting_a_branch(self):
        self.repo.commit({"a.txt": "x"})
        self.push("main", "main:old")
        self.assertEqual(self.push(":old").returncode, 0)

    def test_leaves_your_own_hook_alone(self):
        other = Repo()
        hook = Path(other.dir, ".git/hooks/pre-push")
        hook.parent.mkdir(exist_ok=True)
        hook.write_text("#!/bin/sh\nexit 0\n")
        p = subprocess.run([sys.executable, str(HERE / "selfdox.py"), "--hook", other.dir], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.assertNotEqual(p.returncode, 0)
        self.assertEqual(hook.read_text(), "#!/bin/sh\nexit 0\n")


class Lists(unittest.TestCase):
    def test_add_and_allow_stay_out_of_the_repo(self):
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(sd.main(["--add", "Rue  Fictive"]), 0)
            self.assertEqual(sd.main(["--add", "rue fictive"]), 0)
        self.assertEqual(sd.read_list("words"), ["Rue Fictive"])
        self.assertEqual((sd.CONFIG / "words").stat().st_mode & 0o777, 0o600)
        with self.assertRaises(SystemExit):
            sd.main(["--add", "x"])


if __name__ == "__main__":
    unittest.main()
