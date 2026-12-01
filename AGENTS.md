# Agent Instructions

## Git

- After completing and verifying each requested change, commit the task's changes and push the current branch to its configured remote before reporting completion.
- Leave unrelated local changes out of the commit. If the commit or push fails, report the blocker.
- Publish a GitHub Release only when the user explicitly requests a release.

## Echo scoring templates

- Before committing a program update, run `scripts/update_xwuid_echo_templates.py` and include any generated changes to `wuwa_score/templates.json`. The script reads all characters, variants and conditions from XW-UID.
