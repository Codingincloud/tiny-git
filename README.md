# tiny-git

A small Git in one Python file. It writes the same files that Git does, so you can make a commit with it and then open the
folder with the real Git.

```
$ python tinygit.py add notes.txt
$ python tinygit.py commit -m "First notes"
dbbb7d4 on main: First notes (1 file)
$ python tinygit.py status
on main

changed, not added:
  changed notes.txt

not in Git yet:
  ideas/a.txt
$ python tinygit.py add .
$ python tinygit.py commit -m "More notes"
25bd4eb on main: More notes (2 files)
$ python tinygit.py log
25bd4eb  25 Dec 2026, 10:49  Sita Rai
         More notes
dbbb7d4  25 Dec 2026, 10:49  Sita Rai
         First notes
$ git log --oneline        # the real Git
25bd4eb More notes
dbbb7d4 First notes
$ git fsck --strict
```

(`git fsck` checks the whole repository. It prints nothing when it finds nothing wrong.)

## Run it

You need Python 3.10 or newer. In an empty folder:

```bash
python tinygit.py init
python tinygit.py add .
python tinygit.py commit -m "First" --name "Your Name" --email you@example.com
```

It has `init`, `add`, `status`, `commit`, `log`, `show`, `branch` and `switch`.

Please try it on a new folder and not on work you care about. It is for learning how Git works.

## How it works

Git keeps every file, folder and commit as an "object", named after the SHA-1 of what is inside. A commit points at a
folder object and at the commit before it, and a branch is a small text file with the name of one commit in it.
Between your files and the next commit is the index, a binary file that lists what `add` has collected.

Some details that `git fsck` or `git status` complain about if they are wrong:

- In a folder object, a folder is sorted as if its name ended with `/`. So `a.txt` comes before the folder `a`.
- Each entry in the index is filled up with 1 to 8 zero bytes. Never 0, because the name has to end with one.
- The author line stores the time in seconds and the time zone next to it: `1766600000 +0545`.

## Tests

```bash
python -m unittest
```

Most tests ask the installed Git if it agrees: it has to accept the repository, find no changes, and make exactly the
same tree object from the same 60 files. They also go the other way, with a commit made by Git and read by tiny-git.

## What it can't do

No merge, no diff and nothing over the network. It can't read packed objects, so it doesn't work on a repository you
cloned, or on one where `git gc` has run. It ignores `.gitignore` files and symbolic links.
