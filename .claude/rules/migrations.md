---
description: Models and migrations in a multi-tenant (schema per tenant) database
globs:
  - 'bluebottle/**/models.py'
  - 'bluebottle/**/models/**/*.py'
  - 'bluebottle/**/migrations/**'
paths:
  - 'bluebottle/**/models.py'
  - 'bluebottle/**/models/**/*.py'
  - 'bluebottle/**/migrations/**'
alwaysApply: false
---

# Models and migrations

Bluebottle uses `django-tenant-schemas`: shared apps migrate in the `public` schema, tenant apps once per tenant schema (`SHARED_APPS` / `TENANT_APPS` in `bluebottle/settings/base.py`). Production has many tenants with very different data; a migration has to work on all of them.

## Schema migrations

- Every model change gets a migration in the same change, generated with `python manage.py makemigrations <app> --settings=bluebottle.settings.local`. Give it a descriptive name (`--name add_team_capacity`) when Django's default would be `auto_…`.
- Never edit or delete a migration that is already on `master`; add a new one. Only migrations created on your own unmerged branch may be changed or squashed.
- Check for conflicts with `master` (two migrations with the same parent). Rebase or merge `master` and regenerate, or add a merge migration.
- Adding a non-nullable column to a table with data needs a default or a nullable field plus a data migration. Think about large tables (contributions, members, activities) and avoid long locks.
- Apply locally with `python manage.py migrate_schemas --settings=bluebottle.settings.local`; afterwards `makemigrations --check --dry-run` must report no changes.

## Data migrations

- Use `RunPython` with `apps.get_model(...)`; never import models, state machines, triggers or serializers from app code: they change over time and would break old migrations. Triggers and effects do not run in migrations.
- Always pass a reverse function (`migrations.RunPython.noop` when nothing needs undoing).
- They run once per tenant schema. Code that depends on the tenant uses `connection.tenant`; do not assume one tenant's data or settings.
- Keep them idempotent and fast; batch large updates with `update()` instead of saving objects one by one where that keeps the behaviour the same.
- Test the logic with a migration test when it is non-trivial, or extract it into a function you can test.

## Models

- Put a field on the model of the app that owns it; do not reach into another app's tables.
- Translatable model content uses `django-parler` the way neighbouring models do; user-facing `verbose_name`s and choices are translatable (`i18n.md`).
- Polymorphic models (`django-polymorphic`, e.g. activities and contributors) are queried through their base manager the way existing code does; mind the subclass when adding fields.
- When a model change affects the API, admin, Elasticsearch documents or exports, update those in the same change.
