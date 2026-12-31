---
description: Status changes go through bluebottle.fsm state machines, triggers, effects and messages
globs:
  - 'bluebottle/**/states.py'
  - 'bluebottle/**/triggers.py'
  - 'bluebottle/**/effects.py'
  - 'bluebottle/**/periodic_tasks.py'
  - 'bluebottle/**/messages.py'
  - 'bluebottle/**/messages/**/*.py'
  - 'bluebottle/fsm/**'
paths:
  - 'bluebottle/**/states.py'
  - 'bluebottle/**/triggers.py'
  - 'bluebottle/**/effects.py'
  - 'bluebottle/**/periodic_tasks.py'
  - 'bluebottle/**/messages.py'
  - 'bluebottle/**/messages/**/*.py'
  - 'bluebottle/fsm/**'
alwaysApply: false
---

# State machines, triggers and effects

Bluebottle models with a lifecycle (activities, contributors, contributions, payouts, …) use the in-house framework in `bluebottle/fsm/`:

- `states.py` — a `ModelStateMachine` registered with `@register(Model)`: `State`s, `Transition`s with sources, target, `conditions` and `permission`.
- `triggers.py` — `TransitionTrigger` / `ModelChangedTrigger` registered per model; they list the effects of a transition or field change.
- `effects.py` — `Effect`s, plus `TransitionEffect` / `RelatedTransitionEffect` to move this or related objects.
- `messages.py` / `messages/` — notification classes sent through `NotificationEffect`.
- `periodic_tasks.py` — `ModelPeriodicTask`s that run effects on a schedule (Celery beat).

## Rules

- Change a status only through a transition. Do not assign `status` directly in views, serializers, admin actions, tasks or scripts.
- Side effects of a change (other transitions, notifications, contributions, follow-ups) belong in triggers and effects, not in `save()`, signals, serializers or views.
- Before adding a state, transition, trigger or effect, look for one that already does it, including in parent state machines (`ActivityStateMachine`, `ContributorStateMachine`) and the shared `activities` triggers. Extend or reuse; do not copy.
- Guard with `conditions` on the transition, not with checks scattered over callers. Set `automatic=False` (with a `name`) only for transitions a user may start; set `permission` to restrict who.
- A new notification is a message class next to the existing ones, wired through `NotificationEffect`, with translatable subject and body (`i18n.md`).
- Effects and messages must be idempotent where the trigger can fire more than once.

## Tests

- `StateMachineTestCase` for which users may run which transitions.
- `TriggerTestCase` for effects: `assertTransitionEffect`, `assertEffect`, `assertNotificationEffect` and their negatives.
- `NotificationTestCase` for message recipients, subject, body and action link.
- A behaviour change across several objects also gets an API or scenario test (`test_scenarios.py` where the app has one).
