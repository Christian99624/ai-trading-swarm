.PHONY: up down logs test test-unit infra migrate env lint

env:           ## create .env from the example with a random risk-token secret
	@test -f .env || python3 scripts/make_env.py

up: env        ## build and start the whole stack (http://localhost:3000)
	docker compose up -d --build

down:
	docker compose down

logs:
	docker compose logs -f --tail=100 market-data risk execution agents gateway

infra:         ## only Postgres + Redis, for local development / tests
	docker compose up -d postgres redis

migrate:
	uv run alembic upgrade head

test-unit:
	uv run pytest packages/core/tests -q
	cd apps/terminal && npx vitest run

test: infra    ## unit + integration (needs Postgres/Redis)
	docker compose exec -T postgres psql -U swarm -tc "SELECT 1 FROM pg_database WHERE datname='swarm_test'" | grep -q 1 || docker compose exec -T postgres psql -U swarm -c "CREATE DATABASE swarm_test"
	DATABASE_URL=postgresql+asyncpg://swarm:swarm@localhost:5432/swarm_test uv run alembic upgrade head
	uv run pytest -q
	cd apps/terminal && npx vitest run

lint:
	uv run ruff check packages services tests
	cd apps/terminal && npx tsc --noEmit
