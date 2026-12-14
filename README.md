# selfdox

**Check that a git repo doesn't give away who you are, before you push it.**

You can have a careful nickname and still publish your real name. It sits in the commit author, in `/Users/yourname/` inside some log file, in the GPS position of a photo, in a line you deleted three commits ago. Secret scanners look for API keys. This looks for *you*.

```
$ python3 selfdox.py

This gives you away
  commit author                   your full name: A·a T······l  x9
  docs/desk.jpg                   photo says where it was taken: GPS position inside
  docs/report.docx                document names its author: A·a T······l
  scripts/build.sh:12             your login name: a·····t
  src/config.py:3  (old version)  your git email: a···t@example.org

Worth a look
  commit dates  your time zone: UTC+05:30  x9

Not safe to push. 5 to fix  (9 commits, 12 file versions)
```

One file, Python 3.9 or newer, nothing to install. Nothing leaves your computer. What it finds is printed masked, so you can share a screenshot.

## Use it

```sh
curl -O https://raw.githubusercontent.com/kairoisbuilding/selfdox/main/selfdox.py
python3 selfdox.py                 # this repo: every commit, every file, old versions too
python3 selfdox.py ~/some/folder   # any folder, before you turn it into a repo
python3 selfdox.py --hook          # check by itself before every git push of this repo
```

It already knows some things about you: your full name and login on this computer, your global git name and email, and your computer's name if it has a name in it. Tell it the rest:

```sh
python3 selfdox.py --add "my old handle"
python3 selfdox.py --add "Name of my street"
python3 selfdox.py --allow "nickname"   # this one is public, stop reporting it
python3 selfdox.py --who                # what it looks for, masked
```

Your words stay in `~/.config/selfdox`, readable only by you, never in the repo. A name or email you set with plain `git config` inside a repo counts as the one you chose to show there.

## What it looks at

| Where | What |
| --- | --- |
| Commits and tags | author and committer name and email, messages, your time zone |
| Text, in every version of every file | your words, written any way (`Ada Testwell`, `ada.testwell`, `AdaTestwell`), personal email addresses, home folders like `/Users/alice` |
| File names | your words |
| Photos (JPEG, HEIC, PNG, WebP) | GPS position, artist, owner, camera serial number |
| Videos (MP4, MOV) | GPS position |
| PDF, Word, Excel, PowerPoint, OpenDocument | author |

**This gives you away** means it matched something about you, or a place. The command fails, so it works as a hook and in scripts. **Worth a look** might be someone else's email or a path from a tutorial. Use `--strict` to fail on those too.

Skip files with `--ignore "tests/*"` or a `.selfdoxignore` file, one pattern per line.

## When it finds something

- **It's in a commit you haven't pushed:** fix it, then `git commit --amend` or `git rebase`.
- **It's already public:** deleting the line doesn't remove the old version. Rewrite the history with [git filter-repo](https://github.com/newren/git-filter-repo), or start a fresh repo. Copies and forks may still have it.
- **Commit author:** `git config user.name` and `git config user.email` inside the repo. GitHub gives you a `noreply` address under Settings, Emails.
- **Time zone:** `TZ=UTC git commit`.

## What it can't see

Faces, street signs or text *inside* a picture. Your writing style. Files in Git LFS, submodules, zip archives and files over 64 MB. Words you never told it about. Clean means "I found nothing", not "nobody can find you".

## Tests

```sh
python3 -m unittest
```

They use a made-up person and real `git push`es into a temporary repo.

MIT
