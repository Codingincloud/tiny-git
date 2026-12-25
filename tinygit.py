"""A small Git that real Git can read.

    python tinygit.py init
    python tinygit.py add notes.txt
    python tinygit.py commit -m "First notes"

It writes the same files into .git that Git does: objects, the index, and branches.
"""
import argparse
import hashlib
import os
import re
import stat
import struct
import sys
import time
import zlib
from pathlib import Path


class Problem(Exception):
    """Something the user should be told about, without a traceback."""


def find_repo(start="."):
    here = Path(start).resolve()
    for folder in (here, *here.parents):
        if (folder / ".git").is_dir():
            return Repo(folder)
    raise Problem("not inside a repository (run init first)")


class Repo:
    def __init__(self, root):
        self.root, self.git = Path(root), Path(root) / ".git"

    # ---------- objects: everything is stored under the SHA-1 of its content ----------

    def write(self, kind, body):
        data = f"{kind} {len(body)}".encode() + b"\0" + body
        name = hashlib.sha1(data).hexdigest()
        path = self.git / "objects" / name[:2] / name[2:]
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            part = path.with_suffix(".part")          # so a crash can't leave half an object behind
            part.write_bytes(zlib.compress(data))
            part.replace(path)
        return name

    def read(self, name):
        path = self.git / "objects" / name[:2] / name[2:]
        if not path.is_file():
            raise Problem(f"object {name[:10]} is not here (tiny-git can't read packed objects)")
        head, _, body = zlib.decompress(path.read_bytes()).partition(b"\0")
        kind, size = head.decode().split()
        if int(size) != len(body):
            raise Problem(f"object {name[:10]} is damaged")
        return kind, body

    def full_name(self, short):
        """Turn a branch name or the first few letters of an object into the whole name."""
        if short == "HEAD":
            return self.head() or self.missing(short)
        ref = self.git / "refs" / "heads" / short
        if ref.is_file():
            return ref.read_text().strip()
        if not re.fullmatch(r"[0-9a-f]{4,40}", short):
            self.missing(short)
        found = [short[:2] + p.name for p in (self.git / "objects" / short[:2]).glob(short[2:] + "*") if len(p.name) == 38]
        if len(found) > 1:
            raise Problem(f"{short} could be {len(found)} different objects, type more of it")
        return found[0] if found else self.missing(short)

    def missing(self, name):
        raise Problem(f"there is no {name!r} here")

    # ---------- trees: one object for each folder ----------

    def write_tree(self, files):
        """files is {"docs/a.txt": (mode, object name)}."""
        here, folders = [], {}
        for path, (mode, name) in files.items():
            first, slash, rest = path.partition("/")
            if slash:
                folders.setdefault(first, {})[rest] = (mode, name)
            else:
                here.append((first, mode, name))
        here += [(folder, 0o40000, self.write_tree(inside)) for folder, inside in folders.items()]
        # Git sorts a folder as if its name ended with a slash. Get this wrong and "git fsck" complains.
        here.sort(key=lambda e: (e[0] + "/" if e[1] == 0o40000 else e[0]).encode())
        return self.write("tree", b"".join(f"{mode:o} {n}".encode() + b"\0" + bytes.fromhex(sha) for n, mode, sha in here))

    def read_tree(self, name, before=""):
        body, at, files = self.read(name)[1], 0, {}
        while at < len(body):
            end = body.index(b"\0", at)
            mode, file = body[at:end].decode().split(" ", 1)
            sha, at = body[end + 1:end + 21].hex(), end + 21
            if int(mode, 8) == 0o40000:
                files.update(self.read_tree(sha, before + file + "/"))
            else:
                files[before + file] = (int(mode, 8), sha)
        return files

    # ---------- the index: what the next commit will contain ----------

    def read_index(self):
        path = self.git / "index"
        if not path.exists():
            return {}
        data = path.read_bytes()
        magic, version, count = struct.unpack_from("!4sII", data)
        if magic != b"DIRC" or version != 2 or hashlib.sha1(data[:-20]).digest() != data[-20:]:
            raise Problem("can't read the index (tiny-git only knows version 2)")
        at, files = 12, {}
        for _ in range(count):
            mode, sha = struct.unpack_from("!I12x20s", data, at + 24)
            end = data.index(b"\0", at + 62)
            files[data[at + 62:end].decode()] = (mode, sha.hex())
            at += (end - at) // 8 * 8 + 8      # each entry is filled up with zeros to a multiple of 8
        return files

    def write_index(self, files):
        out = struct.pack("!4sII", b"DIRC", 2, len(files))
        for path, (mode, name) in sorted(files.items(), key=lambda f: f[0].encode()):
            raw = path.encode()
            # The times and size are only there so Git can skip unchanged files. Zeros make it look at the content.
            entry = struct.pack("!10I20sH", 0, 0, 0, 0, 0, 0, mode, 0, 0, 0, bytes.fromhex(name), min(len(raw), 0xFFF)) + raw
            out += entry + b"\0" * (8 - len(entry) % 8)
        part = self.git / "index.part"
        part.write_bytes(out + hashlib.sha1(out).digest())
        part.replace(self.git / "index")

    # ---------- branches ----------

    def branch(self):
        text = (self.git / "HEAD").read_text().strip()
        if not text.startswith("ref: refs/heads/"):
            raise Problem("HEAD is not on a branch")
        return text[16:]

    def head(self):
        ref = self.git / "refs" / "heads" / self.branch()
        return ref.read_text().strip() if ref.is_file() else None

    def set_branch(self, branch, commit):
        ref = self.git / "refs" / "heads" / branch
        ref.parent.mkdir(parents=True, exist_ok=True)
        ref.write_text(commit + "\n", newline="\n")

    def commit_info(self, name):
        kind, body = self.read(name)
        if kind != "commit":
            raise Problem(f"{name[:10]} is a {kind}, not a commit")
        head, _, message = body.decode("utf-8", "replace").partition("\n\n")
        info = {"parent": [], "message": message.strip()}
        for line in head.split("\n"):
            key, _, value = line.partition(" ")
            if key == "parent":
                info["parent"].append(value)
            elif key in ("tree", "author"):
                info[key] = value
        return info

    def head_files(self):
        head = self.head()
        return self.read_tree(self.commit_info(head)["tree"]) if head else {}

    # ---------- the folder ----------

    def files_on_disk(self):
        for folder, names, files in os.walk(self.root):
            if ".git" in names:
                names.remove(".git")
            for file in files:
                path = Path(folder) / file
                if not path.is_symlink():
                    yield path.relative_to(self.root).as_posix()

    def mode_of(self, path, known=0o100644):
        if os.name == "nt":
            return known                     # Windows has no "executable" bit, so keep what was there
        return 0o100755 if path.stat().st_mode & stat.S_IXUSR else 0o100644

    def store(self, path, known=0o100644):
        file = self.root / path
        return self.mode_of(file, known), self.write("blob", file.read_bytes())

    def changes(self):
        """Return three lists: ready to commit, changed since add, and files Git doesn't know."""
        head, index = self.head_files(), self.read_index()
        ready = [("new" if p not in head else "deleted" if p not in index else "changed", p)
                 for p in sorted(head.keys() | index.keys()) if head.get(p) != index.get(p)]
        changed, unknown, seen = [], [], set()
        for path in self.files_on_disk():
            seen.add(path)
            if path not in index:
                unknown.append(path)
                continue
            data = (self.root / path).read_bytes()
            sha = hashlib.sha1(f"blob {len(data)}".encode() + b"\0" + data).hexdigest()
            if (self.mode_of(self.root / path, index[path][0]), sha) != index[path]:
                changed.append(("changed", path))
        changed += [("deleted", p) for p in index.keys() - seen]
        return ready, sorted(changed, key=lambda c: c[1]), sorted(unknown)


# ---------- the commands ----------

def init(args):
    git = Path(args.folder) / ".git"
    if git.exists():
        raise Problem("there is already a repository here")
    (git / "objects").mkdir(parents=True)
    (git / "refs" / "heads").mkdir(parents=True)
    (git / "HEAD").write_text("ref: refs/heads/main\n", newline="\n")
    (git / "config").write_text("[core]\n\trepositoryformatversion = 0\n\tbare = false\n\tautocrlf = false\n", newline="\n")
    print(f"made an empty repository in {git.resolve()}")


def add(args):
    repo = find_repo()
    index, disk = repo.read_index(), None
    for given in args.paths:
        full = Path(given).resolve()
        if full != repo.root and repo.root not in full.parents or repo.git in (full, *full.parents):
            raise Problem(f"{given} is outside the repository")
        path = "" if full == repo.root else full.relative_to(repo.root).as_posix()
        inside = lambda p: not path or p == path or p.startswith(path + "/")
        disk = disk if disk is not None else list(repo.files_on_disk())
        found, gone = [p for p in disk if inside(p)], [p for p in index if inside(p) and not (repo.root / p).exists()]
        if not found and not gone and path:
            raise Problem(f"there is no {given}")
        for p in gone:
            del index[p]
        for p in found:
            index[p] = repo.store(p, index.get(p, (0o100644,))[0])
    repo.write_index(index)


def commit(args):
    repo = find_repo()
    ready, _, _ = repo.changes()
    if not ready:
        raise Problem("nothing to commit (use add first)")
    name = args.name or os.environ.get("GIT_AUTHOR_NAME")
    email = args.email or os.environ.get("GIT_AUTHOR_EMAIL")
    if not name or not email:
        raise Problem("who are you? Give --name and --email, or set GIT_AUTHOR_NAME and GIT_AUTHOR_EMAIL")
    if re.search(r"[<>\n]", name + email) or not args.message.strip():
        raise Problem("a name can't contain < or >, and the message can't be empty")
    now = int(time.time())
    off = time.localtime(now).tm_gmtoff // 60
    who = f"{name} <{email}> {now} {'-' if off < 0 else '+'}{abs(off) // 60:02}{abs(off) % 60:02}"
    parent = repo.head()
    lines = [f"tree {repo.write_tree(repo.read_index())}", *([f"parent {parent}"] if parent else []), f"author {who}", f"committer {who}"]
    new = repo.write("commit", ("\n".join(lines) + "\n\n" + args.message.strip() + "\n").encode())
    repo.set_branch(repo.branch(), new)
    print(f"{new[:7]} on {repo.branch()}: {args.message.strip().splitlines()[0]} ({len(ready)} file{'s' * (len(ready) > 1)})")


def log(args):
    repo = find_repo()
    name = repo.full_name(args.start)
    while name:
        info = repo.commit_info(name)
        who, seconds, zone = info["author"].rsplit(" ", 2)
        minutes = int(zone[0] + "1") * (int(zone[1:3]) * 60 + int(zone[3:]))
        when = time.strftime("%d %b %Y, %H:%M", time.gmtime(int(seconds) + minutes * 60))
        print(f"{name[:7]}  {when}  {who.split(' <')[0]}\n         {info['message'].splitlines()[0]}")
        name = info["parent"][0] if info["parent"] else None      # after a merge, follow the first parent


def status(args):
    repo = find_repo()
    print(f"on {repo.branch()}")
    ready, changed, unknown = repo.changes()
    for title, items in (("ready to commit", ready), ("changed, not added", changed), ("not in Git yet", [("", p) for p in unknown])):
        if items:
            print(f"\n{title}:")
            for what, path in items:
                print(f"  {what:8}{path}" if what else f"  {path}")
    if not (ready or changed or unknown):
        print("nothing has changed")


def show(args):
    repo = find_repo()
    kind, body = repo.read(repo.full_name(args.object))
    if kind != "tree":
        sys.stdout.flush()
        sys.stdout.buffer.write(body)
        return
    at = 0
    while at < len(body):
        end = body.index(b"\0", at)
        mode, file = body[at:end].decode().split(" ", 1)
        print(f"{mode:>6} {body[end + 1:end + 21].hex()} {file}")
        at = end + 21


def branch(args):
    repo = find_repo()
    if not args.name:
        for ref in sorted(p for p in (repo.git / "refs" / "heads").rglob("*") if p.is_file()):
            name = ref.relative_to(repo.git / "refs" / "heads").as_posix()
            print(("* " if name == repo.branch() else "  ") + name)
        return
    if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_-]*", args.name):
        raise Problem("a branch name can have letters, numbers, - and _")
    if (repo.git / "refs" / "heads" / args.name).exists():
        raise Problem(f"there is already a branch {args.name}")
    repo.set_branch(args.name, repo.head() or repo.missing("commit"))


def switch(args):
    repo = find_repo()
    ref = repo.git / "refs" / "heads" / args.name
    if not ref.is_file():
        repo.missing(args.name)
    ready, changed, unknown = repo.changes()
    if ready or changed:
        raise Problem("commit your changes first, or they would be lost")
    old, new = repo.read_index(), repo.read_tree(repo.commit_info(ref.read_text().strip())["tree"])
    clash = [p for p in unknown if p in new]
    if clash:
        raise Problem(f"{clash[0]} is not in Git and would be overwritten")
    for path in old.keys() - new.keys():
        (repo.root / path).unlink()
        for folder in (repo.root / path).parents:
            if folder == repo.root or any(folder.iterdir()):
                break
            folder.rmdir()
    for path, (mode, name) in new.items():
        if old.get(path) != (mode, name):
            file = repo.root / path
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_bytes(repo.read(name)[1])
            if os.name != "nt":
                file.chmod(mode & 0o777)
    repo.write_index(new)
    (repo.git / "HEAD").write_text(f"ref: refs/heads/{args.name}\n", newline="\n")
    print(f"now on {args.name}")


def main(argv=None):
    p = argparse.ArgumentParser(description="A small Git that real Git can read.")
    sub = p.add_subparsers(dest="command", required=True)
    for run, text, *options in (
        (init, "make a repository", (["folder"], {"nargs": "?", "default": "."})),
        (add, "choose what goes into the next commit", (["paths"], {"nargs": "+"})),
        (status, "what has changed"),
        (commit, "save it", (["-m", "--message"], {"required": True}), (["--name"], {}), (["--email"], {})),
        (log, "the commits so far", (["start"], {"nargs": "?", "default": "HEAD"})),
        (show, "print any object", (["object"], {})),
        (branch, "list branches, or make one", (["name"], {"nargs": "?"})),
        (switch, "go to another branch", (["name"], {})),
    ):
        c = sub.add_parser(run.__name__, help=text)
        c.set_defaults(run=run)
        for names, settings in options:
            c.add_argument(*names, **settings)
    args = p.parse_args(argv)
    try:
        args.run(args)
    except Problem as e:
        sys.exit(f"tinygit: {e}")


if __name__ == "__main__":
    main()
