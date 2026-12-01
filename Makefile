# 统一入口：test-<域>、lint、up、migrate、seed
# 状态：骨架占位，待实现。

.DEFAULT_GOAL := help

.PHONY: help lint test-platform test-knowledge test-rag test-quality test-integration up down migrate seed

help:
	@echo "lint / test-<域> / up / down / migrate / seed"

lint:
	@echo "TODO: ruff + import-linter"

test-platform:
	@echo "TODO: pytest src/pyknora/platform"

test-knowledge:
	@echo "TODO: pytest src/pyknora/knowledge"

test-rag:
	@echo "TODO: pytest src/pyknora/rag"

test-quality:
	@echo "TODO: pytest src/pyknora/quality"

test-integration:
	@echo "TODO: pytest integration-tests"

up:
	@echo "TODO: docker compose -f docker/docker-compose.yml up -d"

down:
	@echo "TODO: docker compose -f docker/docker-compose.yml down"

migrate:
	@echo "TODO: alembic upgrade head"

seed:
	@echo "TODO: 写入双租户种子"
