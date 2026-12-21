# Testing

- Backend: `cd backend && .venv/bin/pytest -q` — needs PostgreSQL (tests create `algotrade_test` and run the real Alembic migration). Dev DB: `docker run -d --name algotrade-dev-pg -e POSTGRES_USER=algo -e POSTGRES_PASSWORD=devpass -e POSTGRES_DB=algotrade -p 127.0.0.1:55432:5432 postgres:16-alpine`.
- Frontend: `cd frontend && npm test` (Vitest + React Testing Library); `npm run build` type-checks.
- Planned: Playwright end-to-end for login/manual-approval flows; unit tests for risk engine, candle aggregation, reconciliation (timeout → order-book check, never blind retry).
- Never run tests against a real broker. Mock adapter only.
