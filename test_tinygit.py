"""Most of these ask the real git whether it agrees with what tiny-git wrote."""
import contextlib
import io
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

import tinygit

ME = ["--name", "Test Person", "--email", "test@example.com"]


class Case(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir, old = Path(tmp.name).resolve(), os.getcwd()
        os.chdir(self.dir)
        self.addCleanup(os.chdir, old)
        self.tiny("init")

    def tiny(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            tinygit.main(list(args))
        return out.getvalue()

    def fails(self, *args):
        with self.assertRaises(SystemExit) as e:
            self.tiny(*args)
        return str(e.exception)

    def git(self, *args):
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")} | {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
        r = subprocess.run(["git", *args], capture_output=True, text=True, encoding="utf-8", env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout.strip()

    def put(self, path, text):
        p = self.dir / path
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(text.encode())

    def save(self, message="save"):
        self.tiny("add", ".")
        return self.tiny("commit", "-m", message, *ME)


class WithRealGit(Case):
    def test_git_finds_nothing_wrong(self):
        # "a.txt", the folder "a" and "a-b" are here because folders are sorted in a surprising way.
        for path in ("a.txt", "a/one.txt", "a/deep/er/two.txt", "a-b", "a0", "नेपाल.txt", "x" * 90):
            self.put(path, path)
        self.save("First")
        self.assertEqual(self.git("fsck", "--strict"), "")
        self.assertEqual(self.git("status", "--porcelain"), "")
        self.assertEqual(self.git("log", "--format=%s|%an|%ae"), "First|Test Person|test@example.com")
        self.assertEqual(self.git("show", "HEAD:a/deep/er/two.txt"), "a/deep/er/two.txt")

    def test_same_tree_as_git(self):
        for i in range(60):
            self.put(f"{'abc'[i % 3]}{'/' * (i % 2)}{i}.txt", str(i))
        self.tiny("add", ".")
        ours = tinygit.find_repo().write_tree(tinygit.find_repo().read_index())
        (self.dir / ".git" / "index").unlink()
        self.git("add", ".")
        self.assertEqual(self.git("write-tree"), ours)

    def test_reads_what_git_wrote(self):
        self.put("one.txt", "1")
        self.put("in/two.txt", "2")
        self.git("add", ".")
        self.git("-c", "user.name=G", "-c", "user.email=g@example.com", "commit", "-qm", "By git")
        self.assertIn("By git", self.tiny("log"))
        self.assertIn("nothing has changed", self.tiny("status"))
        self.put("one.txt", "changed")
        self.save("By tiny-git")
        self.assertEqual(self.git("log", "--format=%s"), "By tiny-git\nBy git")
        self.assertEqual(self.git("fsck", "--strict"), "")

    def test_branches(self):
        self.put("same.txt", "same")
        self.put("only/main.txt", "main")
        self.save()
        self.tiny("branch", "idea")
        self.tiny("switch", "idea")
        (self.dir / "only/main.txt").unlink()
        self.put("idea.txt", "idea")
        self.save("Idea")
        self.assertFalse((self.dir / "only").exists() and any((self.dir / "only").iterdir()))
        self.tiny("switch", "main")
        self.assertEqual((self.dir / "only/main.txt").read_text(), "main")
        self.assertFalse((self.dir / "idea.txt").exists())
        self.assertEqual(self.git("status", "--porcelain"), "")
        self.assertEqual(self.git("branch", "--format=%(refname:short)"), "idea\nmain")


class OnItsOwn(Case):
    def test_known_object_name(self):
        # Every empty file in every Git repository in the world has this name.
        self.assertEqual(tinygit.find_repo().write("blob", b""), "e69de29bb2d1d6434b8b29ae775ad8c2e48c5391")

    def test_status(self):
        self.put("a.txt", "1")
        self.assertIn("not in Git yet:\n  a.txt", self.tiny("status"))
        self.tiny("add", "a.txt")
        self.assertIn("ready to commit:\n  new     a.txt", self.tiny("status"))
        self.put("a.txt", "2")
        self.assertIn("changed, not added:\n  changed a.txt", self.tiny("status"))
        self.save()
        (self.dir / "a.txt").unlink()
        self.assertIn("deleted a.txt", self.tiny("status"))

    def test_nothing_is_lost_when_switching(self):
        self.put("a.txt", "1")
        self.save()
        self.tiny("branch", "other")
        self.put("b.txt", "committed on main")
        self.save()
        self.tiny("switch", "other")
        self.put("b.txt", "never added")
        self.assertIn("would be overwritten", self.fails("switch", "main"))
        (self.dir / "b.txt").unlink()
        self.put("a.txt", "changed")
        self.assertIn("commit your changes first", self.fails("switch", "main"))
        self.assertEqual((self.dir / "a.txt").read_text(), "changed")

    def test_refuses(self):
        self.assertIn("already a repository", self.fails("init"))
        self.assertIn("nothing to commit", self.fails("commit", "-m", "x", *ME))
        self.assertIn("there is no nope", self.fails("add", "nope"))
        self.assertIn("outside", self.fails("add", ".."))
        self.assertIn("outside", self.fails("add", ".git/HEAD"))
        self.assertIn("letters", self.fails("branch", "../../evil"))
        self.assertIn("there is no", self.fails("show", "zzzz"))

    def test_show(self):
        self.put("a.txt", "hello\n")
        self.save()
        repo = tinygit.find_repo()
        tree = repo.commit_info(repo.head())["tree"]
        self.assertEqual(self.tiny("show", tree[:8]), "100644 ce013625030ba8dba906f756967f9e9ca394464a a.txt\n")


if __name__ == "__main__":
    unittest.main()
