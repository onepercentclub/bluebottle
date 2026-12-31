# Bluebottle — agent instructions

Backend of the GoodUp platform: a multi-tenant Django app that serves the JSON:API used by the Marlin frontend, plus the Django admin used by platform managers.

**Stack:** Python 3, Django 5.2, Django REST framework with `djangorestframework-jsonapi`, `django-tenant-schemas` (one PostgreSQL schema per tenant), `django-polymorphic`, `django-parler`, Celery, Elasticsearch 7 (`django-elasticsearch-dsl`), PostGIS.

**Start here:** [`.claude/rules/agent-workflow.md`](.claude/rules/agent-workflow.md) (how to work, verify, done), [`.claude/rules/project.md`](.claude/rules/project.md) (repo map, do-not-touch, change discipline) and [`.claude/rules/production-safety.md`](.claude/rules/production-safety.md) (never touch remote environments). Path-scoped rules load on their own for matching files.

## Where things live

| Location                              | Purpose                                                                     |
| ------------------------------------- | --------------------------------------------------------------------------- |
| [`.claude/rules/`](.claude/rules/)    | Rules: always-on and path-scoped. The single source for every agent         |
| `.cursor/rules/*.mdc`                 | Relative symlinks to `.claude/rules/*.md` for Cursor. Edit the source, never the link |
| [`CLAUDE.md`](CLAUDE.md)              | Claude Code entry point; imports this file                                  |

## Rules

| Rule                  | Loads                                             | Covers                                                  |
| --------------------- | ------------------------------------------------- | ------------------------------------------------------- |
| `project`             | Always                                            | Repo map, legacy apps, do-not-touch, change discipline  |
| `agent-workflow`      | Always                                            | How to work, verification, cleanup, definition of done  |
| `production-safety`   | Always                                            | Hard ban on production, staging and other remote hosts  |
| `testing`             | `bluebottle/**/*.py`, `scripts/**/*.py`           | Test base classes, factories, running tests             |
| `state-machines`      | `states`, `triggers`, `effects`, `periodic_tasks`, `messages`, `fsm/` | Status changes through the FSM, triggers and effects |
| `api`                 | `serializers`, `views`, `urls`, `permissions`, `filters` | JSON:API contract, permissions, Marlin as consumer      |
| `migrations`          | `models`, `migrations/**`                        | Schema and data migrations in a multi-tenant database   |
| `i18n`                | Python, templates, `locale/**`                    | `gettext`, Crowdin flow, translation files              |

## Common commands

Run from the repo root inside the virtualenv (`source env/bin/activate`; a worktree can use the main checkout's `env`).

```bash
pip install -e .[test,dev]                                         # dependencies, incl. flake8
python manage.py runserver --settings=bluebottle.settings.local    # dev server, tenants at http://<tenant>.localhost:8000
flake8 <changed files>                                             # lint, as CI runs it (flake8 .)
BLUEBOTTLE_SKIP_ES_TEST_SETUP=1 python manage.py test <dotted.test.path> --keepdb --exclude-tag=elasticsearch --settings=bluebottle.settings.runner
python manage.py test <dotted.test.path> --keepdb --tag=elasticsearch --settings=bluebottle.settings.runner   # needs local Elasticsearch
python manage.py makemigrations <app> --settings=bluebottle.settings.local
python manage.py migrate_schemas --settings=bluebottle.settings.local
```

## Keeping these files in sync

- `AGENTS.md`, `CLAUDE.md` and `.claude/rules/` describe one policy. When you add, rename or delete a rule, update the table above and add or remove its `.cursor/rules/<name>.mdc` symlink in the same change.
- Rule frontmatter serves both tools: Cursor reads `description` / `globs` / `alwaysApply`, Claude Code reads `paths`. Keep `globs` and `paths` the same. A rule without `paths` loads every session, so keep always-on rules short.

## Learned facts

Add facts here that every future session needs. Put domain facts in the matching path-scoped rule. Propose the entry; do not rewrite this file unprompted.
