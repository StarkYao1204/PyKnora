# 常用命令。PowerShell 版本见 scripts/*.ps1。
.DEFAULT_GOAL := help

.PHONY: help lint format test test-module migrate seed up down

help:
	@echo "make lint              ruff format --check + ruff check + import-linter"
	@echo "make format            ruff check --fix + ruff format（提交前跑一次）"
	@echo "make test              全部测试"
	@echo "make test-module M=identity    单个模块的测试"
	@echo "make migrate           alembic upgrade head 并检查迁移单头"
	@echo "make seed              双租户种子（内存模式演示）"
	@echo "make up / make down    docker compose 启停"

lint:
	uv run ruff format --check .
	uv run ruff check .
	uv run lint-imports

format:
	uv run ruff check --fix .
	uv run ruff format .

test:
	uv run pytest -q

test-module:
	uv run pytest src/pyknora/modules/$(M) -q

migrate:
	uv run alembic upgrade head
	uv run alembic heads

seed:
	uv run python -m pyknora.devtools.seeds.tenants --mode memory

up:
	docker compose -f docker/docker-compose.yml up -d

down:
	docker compose -f docker/docker-compose.yml down
