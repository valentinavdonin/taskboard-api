# taskboard-api

Backend REST API for projects and tasks built with **FastAPI**, **SQLAlchemy 2.0**, and **Pydantic v2**.
Works out of the box with SQLite locally and PostgreSQL 16 via Docker Compose. Pairs with [`devpulse-ui`](https://github.com/valentinavdonin/devpulse-ui).

[![CI](https://github.com/valentinavdonin/taskboard-api/actions/workflows/ci.yml/badge.svg)](https://github.com/valentinavdonin/taskboard-api/actions/workflows/ci.yml)

## Endpoints

| Method | Path | Description |
| :--- | :--- | :--- |
| `GET` | `/healthz` | Liveness check + version |
| `GET` | `/readyz` | Database readiness probe |
| `GET` | `/api/v1/projects` | List projects |
| `POST` | `/api/v1/projects` | Create project (`409` on duplicate name) |
| `DELETE` | `/api/v1/projects/{id}` | Delete project (cascades tasks) |
| `GET` | `/api/v1/tasks` | Filter by `project_id`, `status`, `priority`, search `q`, paginate `limit`/`offset` |
| `POST` | `/api/v1/tasks` | Create task |
| `GET` | `/api/v1/tasks/{id}` | Get task by ID |
| `PATCH` | `/api/v1/tasks/{id}` | Partial update |
| `DELETE` | `/api/v1/tasks/{id}` | Delete task |
| `GET` | `/api/v1/summary` | Status/priority breakdown and completion % |

Interactive OpenAPI docs: `http://localhost:8000/docs`.

## Run Locally

```bash
python -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/uvicorn app.main:app --reload
```

Or with PostgreSQL 16 via Docker Compose:

```bash
docker compose up --build
```

## Test

```bash
pytest -v
```

## License

MIT — see [LICENSE](LICENSE).
