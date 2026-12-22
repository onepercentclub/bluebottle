@AGENTS.md

## Claude Code

- Rules live in `.claude/rules/`; always-on rules load every session, path-scoped rules (with `paths`) load when you work on matching files.
- `.cursor/rules/<name>.mdc` are relative symlinks to `../../.claude/rules/<name>.md`. Claude Code skips rule links whose target is not a `.md` file, so links always point from `.cursor` to `.claude`.
- Use whichever browser tool is available to check the Django admin or the API on `http://<tenant>.localhost:8000`.
