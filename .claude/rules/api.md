---
description: API — JSON:API contract, permissions, backward compatibility with Marlin
globs:
  - 'bluebottle/**/serializers.py'
  - 'bluebottle/**/serializers/**/*.py'
  - 'bluebottle/**/views.py'
  - 'bluebottle/**/views/**/*.py'
  - 'bluebottle/**/urls.py'
  - 'bluebottle/**/urls/**/*.py'
  - 'bluebottle/**/permissions.py'
  - 'bluebottle/**/filters.py'
paths:
  - 'bluebottle/**/serializers.py'
  - 'bluebottle/**/serializers/**/*.py'
  - 'bluebottle/**/views.py'
  - 'bluebottle/**/views/**/*.py'
  - 'bluebottle/**/urls.py'
  - 'bluebottle/**/urls/**/*.py'
  - 'bluebottle/**/permissions.py'
  - 'bluebottle/**/filters.py'
alwaysApply: false
---

# API

The API is consumed by Marlin (the React frontend, sibling repo `marlin`), by the Django admin's front-end widgets and by external integrations. Most active endpoints are JSON:API (`djangorestframework-jsonapi`, dasherized field names); some older endpoints are plain DRF. Match the style of the endpoint you change.

## Contract

- Keep responses backward compatible unless told otherwise: do not rename, remove or change the type or nullability of attributes, relationships, resource types or URLs that clients use. Add instead.
- Before changing a resource, find its consumers in Marlin: Zod definitions in `marlin/src/core/json-api/definitions/` and usages of the resource type. Name any change Marlin needs in your report; a change that needs both repos is done in both.
- Resource types and field names follow the neighbours (kebab-case plural types, dasherized fields). Related resources go in `included` through the serializer's included serializers, not as ad-hoc nested data.
- Validation errors come from serializer validation in the JSON:API error format; do not build error responses by hand in views.
- Status changes go through transitions (`state-machines.md`), exposed through the existing transition endpoints and serializers.

## Permissions

- Every view sets explicit `permission_classes`. Reuse the classes in `bluebottle/utils/permissions.py` and the app's `permissions.py` (`ResourcePermission`, `ResourceOwnerPermission`, `IsOwner`, `IsActivityManager`, …) before writing a new one.
- Check object-level access, not only authentication: an authenticated user must not read or change another user's private data.
- Respect platform settings that close the platform or hide data (closed sites, segment and office restrictions).
- Querysets in list views filter to what the user may see; do not rely on the frontend to hide data.

## Performance

- Avoid N+1 queries: use `select_related` / `prefetch_related` for relationships and included resources in list views.
- Paginate lists the way neighbouring views do.

## Tests

Use `APITestCase` (`testing.md`): cover anonymous, owner, other user and staff; the attributes and relationships clients rely on; included resources; validation errors.
