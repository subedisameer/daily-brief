---
name: release
description: Check Daily Brief and publish a new version of the Windows installers.
argument-hint: "[version, e.g. 1.1.0]"
disable-model-invocation: true
---

# Release Daily Brief $ARGUMENTS

Pushing a `v*` tag publishes installers to the public, so check first. Stop at the first failure and report it.

1. Be on `main`, with no uncommitted changes, up to date with `origin/main`. If no version was given, look at
   `git ls-remote --tags origin` and suggest the next one.
2. Run `python -m ruff check .` and `python -m pytest`.
3. Start `python app.py --no-window --port 8799 --data <temporary folder>`. Check that `http://127.0.0.1:8799/api/brief`
   returns stories, and report `feeds_ok` out of `feeds_total` with the names in `health`. Then stop the app.
4. Ask the user to send `/brief` to the bot and confirm that the reply looks right.
5. Show the version and the commits since the last tag. **Ask for a clear yes before tagging.**
6. After the yes: `git tag v<version>` and `git push origin v<version>`.
7. Watch the "Release Windows installers" workflow and confirm that both `.exe` files are on the release page.
