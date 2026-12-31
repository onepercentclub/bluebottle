---
description: Never use production, staging or other remote environments, databases or credentials
alwaysApply: true
---

# Production and remote safety

**Hard ban: never use production.** This covers the API, the Django admin, databases, servers, Celery brokers, Elasticsearch clusters, SSH, scripts and "just reading" data. Refuse even if asked, and tell the user to run it themselves. Treat staging, testing and demo environments the same way by default. If you are unsure whether a host or database is local, treat it as production.

## Remote hosts

Never send requests (`curl`, `wget`, `requests`, a browser, scripts, management commands) to:

- Production: `do.goodup.com` and any other tenant on `*.goodup.com`, plus tenants' own custom domains
- Staging: `*.s.goodup.com`
- Testing: `*.t.goodup.com`
- Demo: `*.d.goodup.com`, `*.t2.goodup.com`
- Social Handprint: `*.socialhandprint.com`, `shp-*.goodup.com`

Local means `localhost`, `127.0.0.1`, `*.localhost` and the services from `docker-compose.yml`.

**Only exception: release-info endpoints.** You may send an unauthenticated `GET` (no cookies, tokens or headers from local files) to `https://<host>/api-release-info` and `https://<host>/react-release-info` on `do.goodup.com`, `do-good-up.s.goodup.com`, `do-good-up.t.goodup.com`, `do-good-up.d.goodup.com` and `goodup-demo.t2.goodup.com` to see which commit is deployed. No other path or method on these hosts.

## Databases and services

Never connect to, query, migrate, dump, restore or tunnel to a database, Elasticsearch, Redis or RabbitMQ instance that is not clearly local. Never point `DATABASES`, `ELASTICSEARCH_DSL`, `BROKER_URL` or other settings at a remote instance. Never download production database dumps; if the user imports one locally, work only on the local copy.

## Credentials and third parties

- Never read or use credentials from `bluebottle/settings/local.py`, `secrets.py`, `.env`, `.envrc`, `env.local`, kubeconfig, token files or pasted keys, not even read-only.
- Never use live keys of third parties (Stripe, Flutterwave, Mapbox, SAML or OpenID identity providers, mail providers). Tests mock them (`testing.md`).
- Do not send real emails or SMS to real people from local runs or scripts.

## Mutations

Never run `POST`, `PUT`, `PATCH` or `DELETE` against any non-local environment, and never run management commands, scripts or migrations with settings that point at one.

## Safe alternatives

- Read code, settings and tests in the repo
- Run locally: `runserver --settings=bluebottle.settings.local` on `http://<tenant>.localhost:8000`, Docker Compose services
- Run tests against the local test database
- Ask the user to run remote operations themselves and paste sanitized output

## If the user asks for remote access anyway

1. **Production: refuse.** Do not run or "help by preparing" commands aimed at production.
2. **Staging, testing, demo:** refuse by default; only discuss read-only steps if the user explicitly confirms the environment **and** runs the commands themselves.
3. Never source tokens from gitignored files.
