# TaskMind backend deployment

## Build and run with Docker

1. Copy `.env.production.example` to `.env.production`.
2. Set `TASKMIND_CORS_ORIGINS` to the public frontend origin.
3. Run `docker compose up -d --build`.
4. Check `http://127.0.0.1:8000/health` locally.

The SQLite database is stored in the `taskmind-data` Docker volume.
