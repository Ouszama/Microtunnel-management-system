# Backend

Python with FastAPI and PostgreSQL. No program code yet; it arrives in stages after audit.

- `app/core/`: sign-in, permissions, audit trail, settings, database
- `app/engine/`: estimate engine, programme, quantities, settlement
- `app/modules/`: projects, progress, equipment, manpower, purchasing
- `app/plugins/`: the connection points, each with a simple default
- `app/data/sample/`: invented sample standard and rates
- `migrations/`: database structure
- `tests/`: tests on sample data only
