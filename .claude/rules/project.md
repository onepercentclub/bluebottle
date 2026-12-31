---
description: Bluebottle project map — apps, legacy code, do-not-touch list, change discipline
alwaysApply: true
---

# Bluebottle project

How to work and verify: `agent-workflow.md`. Remote safety: `production-safety.md`. Both always on.

## Repo map

| Path                                   | What                                                                                   |
| -------------------------------------- | -------------------------------------------------------------------------------------- |
| `bluebottle/<app>/`                    | Django apps: `models`, `serializers`, `views`, `urls`, `admin`, `states`/`triggers`/`effects`, `messages`, `tests/` |
| `bluebottle/activities`, `time_based`, `deeds`, `collect`, `funding*`, `grant_management`, `initiatives`, `members`, `segments`, … | Active domain apps |
| `bluebottle/fsm/`                      | State machine, trigger and effect framework (see `state-machines.md`)                  |
| `bluebottle/clients/`                  | Tenants (`Client`), tenant-aware properties and DB backend                             |
| `bluebottle/settings/`                 | `base.py`, `testing.py`, `runner.py`; `local.py` is personal and gitignored            |
| `bluebottle/test/`                     | Test base classes (`utils.py`), shared factories (`factory_models/`), test runner      |
| `locale/`                              | Translation catalogs, managed through Crowdin (see `i18n.md`)                          |
| `scripts/`                             | One-off maintenance scripts                                                            |

The platform is multi-tenant: shared apps live in the `public` schema, tenant apps in one schema per tenant (`SHARED_APPS` / `TENANT_APPS` in `bluebottle/settings/base.py`). Code that runs outside a request (Celery tasks, management commands, scripts, migrations) must select the tenant itself.

## Legacy apps

These apps are unmaintained and excluded from coverage (`.coveragerc`): `payments`, `payments_*`, `orders`, `donations`, `fundraisers`, `bb_projects`, `bb_payouts`, `bb_metrics`, `projects`, `assignments`, `events`, `tasks`, `votes`, `rewards`, `suggestions`, `surveys`, `contentplugins`, `wallposts`. Do not build on them or extend them. Change them only when the task requires it, and say so.

## Do not touch

Unless the user explicitly asks:

- Migrations that are already on `master`: add a new migration instead (`migrations.md`)
- Translation catalogs in `locale/<lang>/` other than through the extract and Crowdin flow (`i18n.md`)
- `bluebottle/settings/local.py`, `secrets.py` and any other gitignored config
- `testdata.sql`, `test_links.json`, `test_pages.json` and other fixtures shared with CI
- CI workflows in `.github/`, `Dockerfile`, `docker-compose.yml`
- Pinned versions in `setup.py`: no new dependencies or upgrades unless asked

## Change discipline

- Follow the pattern of the file and app you are editing; consistency beats preference
- Minimal, focused diffs: no drive-by refactors, renames or reformatting of code you are not otherwise changing
- Look for an existing helper, mixin, permission, effect or factory before adding one
- Put code in the app that owns the models it reads and writes; do not copy a rule from another app, call it
- Keep the API backward compatible unless told otherwise: Marlin and other clients consume it (`api.md`)
- Separate required fixes from optional improvements when you report
- No comments for what the code already says; comment only non-obvious reasons
