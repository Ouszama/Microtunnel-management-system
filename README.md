# Microtunnelling Management System

An open-source platform for planning, estimating and running microtunnelling and pipe jacking projects.

**Status: early stage.** The repository holds the structure, the rules and the documentation outline. Program code arrives in stages, starting with the calculation engine. Each file is audited before it is published.

## What it will cover

- Project management for microtunnelling and pipe jacking works
- Engineering calculations, including settlement and jacking forces
- Drives, shafts and manholes: programme and sequence
- Daily progress against plan
- Equipment and manpower management
- A generic cost estimation framework: quantities, rates, durations and mark-ups that each user sets for themself
- A documented API

## What it does not contain

No real prices, hire rates, salaries, margins, client or supplier data. Every figure shipped here is an invented sample. Each company supplies its own rates and rules through the plug-in points described in [docs/architecture.md](docs/architecture.md).

## Layout

| Folder | Purpose |
| --- | --- |
| `backend/app/core/` | Sign-in, permissions, audit trail, settings, database |
| `backend/app/engine/` | Estimate engine, programme, quantities, settlement |
| `backend/app/modules/` | Projects, progress, equipment, manpower, purchasing |
| `backend/app/plugins/` | The connection points, each with a simple default |
| `backend/app/data/sample/` | Invented sample standard and rates |
| `backend/migrations/` | Database structure |
| `backend/tests/` | Tests on sample data only |
| `frontend/` | Screens, styles and word lists |
| `docs/` | Architecture, API, calculation methods |

## Technology

Python with FastAPI, PostgreSQL, and a plain JavaScript frontend. English first; the screens are prepared for other languages, including right-to-left.

## Contributing

Engineers, contractors and developers are welcome. Read [CONTRIBUTING.md](CONTRIBUTING.md) and the [code of conduct](CODE_OF_CONDUCT.md) first. Report security problems privately as described in [SECURITY.md](SECURITY.md).

## Licence

Apache License 2.0. See [LICENSE](LICENSE) and [NOTICE](NOTICE).
