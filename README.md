# Leynor

> *We believe artificial labour should complement human creativity, never replace human taste, voice, or judgement.* — [MANIFESTO.md](MANIFESTO.md)

A private Django 5.2 modular monolith structured as a three-layer marketing and creative system:

1. **Intelligence** (`apps/intelligence`, `apps/brands`) — observed `Evidence`, market awareness/positioning (`StrategyBrief`), and testable `Hypothesis`.
2. **Creation** (`apps/creation`, `apps/instagram` paused) — `Deliverable` + **Carousel Studio** (Instagram & LinkedIn) with AI strategy drafting (`pydantic-ai`), brand font uploads, and live `takumi-js` WASM preview.
3. **Distribution** (`apps/distribution`) — org/brand-scoped `ChannelAccount`, uniform `ChannelAdapter`s, filterable **Calendar**, and `MetricSnapshot` hooks back into Intelligence.

---

## Stack

### Backend

| Package | Purpose |
|---|---|
| **Django 5.2 LTS + Granian** | Core framework + ASGI server |
| **PostgreSQL 18 (ParadeDB)** | Database, BM25/vector search (`django-paradedb`), cache, sessions, task queue (no Redis) |
| **django-modern-rest (DMR)** | Typed API controllers + `msgspec` |
| **django-allauth + `apps/orgs`** | Auth (local, OIDC/SSO, MFA) + ANSI INCITS 359-2004 RBAC |
| **django-q2** | Background tasks + schedules (Postgres ORM broker) |
| **pydantic-ai** | Structured AI drafting (`apps/text`) + admin-managed providers (`apps/ai`) |
| **django-storages + `apps/runs`** | Media (`STORAGE_BACKEND`: local/S3/Azure/GCS) + private S3 artifact bucket (SeaweedFS in dev/CI) |
| **django-auditlog + imagekit + anymail** | Change history, avatar thumbs, Resend/SMTP email |

### Frontend & Tooling

| Area | Choice |
|---|---|
| **Templates & UI** | `django-cotton` (`<c-card>`, `<c-btn>`, `<c-form>`) + Tailwind CSS v4 + Basecoat CSS |
| **Interactivity** | `htmx 4` (boosted app shell + partial filters) → `Stimulus 3` → `Svelte 5` islands + `GSAP 3` |
| **Carousel Rendering** | `takumi-js` (WASM) + `fflate` (client-side PNG/ZIP export) |
| **Tooling** | `uv`, `pnpm` (Node 24), `Vite`, `ruff`, `pytest`, `just` / `Makefile`, Docker |

---

## Quick Start

- **Prerequisite:** Docker & Docker Compose ([OrbStack](https://orbstack.dev/) recommended on macOS)

```bash
git clone <repository-url>
cd leynor
cp .env.example .env   # optional: every key has a dev default

just dev               # db, s3 (SeaweedFS), Django, Vite, qcluster + ClickStack
just logs              # follow logs
just dev-createsuperuser   # admin@example.com / admin
```

Lighter variants:
- `just dev-slim` — db + app only (no OTEL/ClickStack)
- `just dev-no-debug` — `DEBUG=False`, OTEL off

Ports: Django `8000`, Vite HMR `5173`, ClickStack `8080` / `4317` / `4318`. PostgreSQL stays internal (`just dev-psql`).

---

## Project Structure

```
leynor/
├── apps/
│   ├── core/          # BaseModel (UUID v7 + timestamps), storage, retry helpers
│   ├── users/         # User (email login, UUID PK, avatar)
│   ├── orgs/          # Organizations, memberships, RBAC (INCITS 359), invitations
│   ├── projects/      # Project workspace
│   ├── brands/        # Brand, Audience, BrandFont (max 3/brand)
│   ├── campaigns/     # Campaign hub + Unit/RouteGate bases
│   ├── intelligence/  # Layer 1: Evidence, StrategyBrief, Hypothesis
│   ├── creation/      # Layer 2: Deliverable, Carousel, AI drafting, Studio payload
│   ├── distribution/  # Layer 3: ChannelAccount, ChannelAdapter, Publication, Calendar
│   ├── instagram/     # Legacy Reel 6-step route (paused)
│   ├── text/ image/ video/  # Stateless media engines (no ORM imports)
│   ├── runs/          # Private S3 artifact store
│   ├── ai/            # Encrypted Providers, Models, Job Assignments
│   ├── api/           # DMR v1 controllers + schemas
│   ├── dashboard/     # App shell nav, dashboard, activity feed
│   └── pages/         # Public/marketing pages
├── config/            # settings (base/dev/production/test), urls, asgi, otel
├── frontend/src/      # css/ (Tailwind + Basecoat), js/controllers/, js/carousel/, js/svelte/
├── templates/         # base.html, base_app.html, cotton/, per-app templates
└── dev/               # Docker dev environment
```

---

## Common Commands

```bash
just dev / dev-slim / dev-no-debug / stop / logs / bash / shell / dev-clean
just makemigrations / migrate
just lint / lint-fix / format / precommit / test
```

`make <target>` mirrors the same commands (except `precommit`).

---

## Production Checklist

1. Set `ENVIRONMENT=production` and `DJANGO_SETTINGS_MODULE=config.settings.production`.
2. Configure reverse proxy TLS, then enable SSL/HSTS settings in `config/settings/production.py`.
3. Build static assets (`just vite-build && just collectstatic`).
4. Set `ALLOWED_HOSTS` (keep `localhost` for `/healthz/`), `SECRET_KEY`, `APP_SECRETS_KEY`, `CSRF_TRUSTED_ORIGINS`, `POSTGRES_PASSWORD`, `DEFAULT_FROM_EMAIL`, and `RESEND_API_KEY` (or `EMAIL_URL`).
5. Configure media (`AWS_*` or `STORAGE_BACKEND`) and private artifact bucket (`APP_ARTIFACT_*`).
6. Optional: `SENTRY_DSN`, `OTEL_ENABLED=true`.

### Known Caveats

- **Python 3.14:** Images carry no C compiler; add `build-essential` if adding a source-built dependency.
- **Postgres does it all:** Cache, sessions, and `django-q2` broker live in Postgres — no Redis.
- **DMR 0.x:** Pre-1.0 API framework; pinned in `pyproject.toml`.

---

## Documentation & License

- [MANIFESTO.md](MANIFESTO.md) — Core belief
- [PRODUCT.md](PRODUCT.md) — Product scope and constraints
- [CONTEXT.md](CONTEXT.md) — Domain language
- [AGENTS.md](AGENTS.md) — Architecture, RBAC, frontend formula, and dev conventions
- [CHANGELOG.md](CHANGELOG.md) — Release history
- [LICENSE](LICENSE) — Apache 2.0
