---
name: release-check
description: Use when a Market Council code change is about to be pushed, merged, called live or undone, or when a new file is added to ops/engine.
---

# Release check

Work in a worktree branch, with a failing test first. Then, in order:

1. Run `python tests/test_numbers.py` and `python tests/test_money.py`. Both end in OK. A new engine file is also in
   every copy list and save list in `.github/workflows` (questions, watch, engine); the tests check this.
2. Public repository: `git diff main` contains no record, holding, balance, name of a secret's value or screenshot.
3. Changes to actions, cards, sizes, fees, stops, the split or a guard: run the old and the new code on a private copy of
   the records outside both repositories and compare the answers. Then a fresh reviewer tries to break the change. Fix
   the real findings, each with a test. This step is required even when the owner is in a hurry.
4. Screens: open them at 375 px wide, with no script errors and no sideways scroll.
5. Push the branch. When its Tests job passes, merge with `--no-ff` and push main.
6. Proof before saying "live": Tests, Publish the app and every job the change started have succeeded; the published
   files match the commit; the new `release-...` tag exists; the new records show the change and `state/consistency.json`
   says `"ok": true`. Name anything not checked.

Undo: GitHub > Actions > Rollback > Run workflow. An empty box goes back one release; a `release-...` tag picks one. It
keeps history and does not restore workflow files: revert those with a normal commit and steps 5 and 6.
