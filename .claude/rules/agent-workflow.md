---
description: Agent workflow — how to work, verification, cleanup, definition of done
alwaysApply: true
---

# Agent workflow

Project map and change discipline: `project.md`. Commands: `AGENTS.md`.

## How to work

- For multi-step work, write a todo list first. When the request leaves the goal or acceptance criteria open, restate them before you start.
- Read the code you change and its tests before editing. Trace a behaviour through model → state machine/triggers → serializer → view before deciding where a fix goes.
- Run commands yourself; ask only when the environment blocks you.
- Stay in scope. Widen only for the same bug or pattern close by.
- After the same failure three times, stop and report the output with options.
- Never delete or skip tests, weaken assertions, or force-push to get checks green. Report lint or test failures in code you did not touch instead of fixing them.
- Use a subagent only when it pays off: independent tracks in parallel, a broad search where you only need the conclusion, or a review that should not be anchored on your own reasoning. You own integration and the final check; verify subagent output against the code.

## Verification

Do not claim a change is done until these ran on the changed code and passed. Never report success from an earlier run or from "should pass". If a check fails, fix it and re-run that check.

```bash
flake8 <changed .py files>
BLUEBOTTLE_SKIP_ES_TEST_SETUP=1 python manage.py test <dotted.path.of.affected.tests> --keepdb --exclude-tag=elasticsearch --settings=bluebottle.settings.runner
```

- Run the test modules of the apps you changed, plus tests of apps that import the changed code. When you change shared code (`fsm`, `activities`, `members`, `clients`, `utils`, `test/`), widen to every app that uses it.
- Changed Elasticsearch documents or search views: also run the affected `@tag('elasticsearch')` tests with `--tag=elasticsearch` (needs local Elasticsearch).
- Changed models: run `python manage.py makemigrations --check --dry-run --settings=bluebottle.settings.local` and expect no changes.
- The full suite takes long; run it only when the user asks or the change touches shared code widely. CI runs it on every pull request.
- If the database or Elasticsearch needed for a check is not available, say which check you could not run. Do not claim it passed.

## Cleanup after edits

Before calling the work done:

1. Remove imports, functions, files, factories and settings your change left unused.
2. Review your own diff: lead with a verdict, then blocking issues, then gaps (missing tests, migrations, translations, admin). Fix blocking issues first.

## Definition of done

1. flake8 is clean and the affected tests pass, or you said exactly what you could not run.
2. New or changed behaviour has tests (`testing.md`).
3. Model changes have a migration (`migrations.md`); user-facing strings are translatable (`i18n.md`).
4. API changes are backward compatible, or the break is agreed and named (`api.md`).
5. If you learned something the next session needs, propose an entry for **Learned facts** in `AGENTS.md` or the matching path-scoped rule.
