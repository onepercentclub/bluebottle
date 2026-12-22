---
description: Testing — Django test runner, Bluebottle test base classes, factories, mocking
globs:
  - 'bluebottle/**/*.py'
  - 'scripts/**/*.py'
paths:
  - 'bluebottle/**/*.py'
  - 'scripts/**/*.py'
alwaysApply: false
---

# Testing

Applies to all active backend code, not only test files. Running tests and the verification gate: `agent-workflow.md`.

## General

- Use the existing framework: Django's test runner with `bluebottle.test.test_runner.MultiTenantRunner`, `factory_boy`, `mock` / `unittest.mock`, `httmock`. Do not add a new test library.
- Test behaviour, not implementation. Add tests for new behaviour; update tests when you change behaviour on purpose.
- When fixing a bug, first write a test that fails on the unchanged code, then fix it.
- Deterministic and minimal: no real time dependence without freezing or explicit dates, no order dependence between tests, no network.
- Name tests after what they assert (`test_join_full_activity_fails`).
- Do not rewrite or delete existing tests unless the behaviour they assert changed on purpose.
- Never hit production, staging or any real remote API from tests; mock third-party clients (`production-safety.md`).

## Where tests go

- Tests live in `bluebottle/<app>/tests/test_<subject>.py`, next to the app they test (`test_api.py`, `test_triggers.py`, `test_admin.py`, …). Follow the split the app already has.
- Factories for an app live in `bluebottle/<app>/tests/factories.py`; shared ones in `bluebottle/test/factory_models/`. Reuse and extend an existing factory before creating objects by hand; add a factory next to the others when one is missing.

## Base classes (`bluebottle/test/utils.py`)

Pick the base class that matches what you test; they run inside the `test` tenant:

| Base class                | For                                                                              |
| ------------------------- | -------------------------------------------------------------------------------- |
| `BluebottleTestCase`      | Models, utils and other plain tests                                              |
| `APITestCase`             | JSON:API endpoints: `perform_get` / `perform_create` / `perform_update`, `assertStatus`, `assertAttribute`, `assertRelationship`, `assertIncluded`, `assertPermission`, `assertTransition` |
| `StateMachineTestCase`    | Which transitions a user may run (`assertTransition`, `assertNoTransition`)      |
| `TriggerTestCase`         | Effects of a change (`assertTransitionEffect`, `assertEffect`, `assertNotificationEffect`) |
| `NotificationTestCase`    | Mail messages: recipients, subject, body, action link                            |
| `BluebottleAdminTestCase` | Django admin pages (WebTest)                                                     |

## What to cover

- API changes: permissions for anonymous, owner, other user and staff; validation errors; included resources.
- State machine changes: allowed and forbidden transitions, triggered effects and notifications (`state-machines.md`).
- Tenant-dependent behaviour: the relevant platform settings both on and off.
- Edge cases and error paths, not only the happy path.

## Elasticsearch

Tests that need Elasticsearch get `@tag('elasticsearch')`. Keep other tests free of Elasticsearch so they run with `BLUEBOTTLE_SKIP_ES_TEST_SETUP=1 --exclude-tag=elasticsearch`, as CI's main job does.
