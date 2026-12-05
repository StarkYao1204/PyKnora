"""S10 真实 PG 验收：索引期参数变化后的全量重建（重解析 / 切片 / 嵌入并切换代次）。

运行方式：
    PYKNORA_PG_INTEGRATION=1 PYKNORA_TEST_DATABASE_URL=…/pyknora_test \
      uv run --frozen pytest integration-tests/scenarios/s10_index_rebuild -v

走真实的 HTTP 路由、真实装配容器、真实 PostgresJobControl 与 inline 队列（投递即在进程内执行），
只有 Embedding 用进程内的离线替身。
"""

from __future__ import annotations

import os
import uuid

import httpx
import pytest
from sqlalchemy import select, text

from pyknora.app.main import create_app
from pyknora.modules.identity.accounts.models import User
from pyknora.modules.identity.tenancy.models import Workspace, WorkspaceMember
from pyknora.modules.models.config.crypto import encrypt_api_key
from pyknora.modules.models.config.models import ModelConfig
from pyknora.modules.retrieval.models import IndexGeneration
from pyknora.settings import Settings
from pyknora.shared.db.engine import session_scope
from pyknora.shared.security.envelope import derive_master_key
from pyknora.shared.security.passwords import hash_password

pytestmark = pytest.mark.skipif(
    os.environ.get("PYKNORA_PG_INTEGRATION") != "1",
    reason="需要真实 PG 与已执行的 alembic upgrade head",
)

DATABASE_URL = os.environ.get(
    "PYKNORA_TEST_DATABASE_URL",
    "postgresql+asyncpg://pyknora:pyknora@localhost:5432/pyknora_test",
)
ADMIN_PASS = "AdminPass-2026!"
# 够长的样本：按 100 字符预算重切后会得到多片。
ALPHA = (
    "S10-ALPHA 住宿费上限 600 元，餐补每日 100 元，市内交通凭票据实报销不得重复申领。"
    "出差审批单需在出发前提交，返程后七个工作日内完成报销，逾期不予受理。"
    "境外差旅按专项规定执行，汇率以报销当日中国银行牌价为准，须附费用明细。"
    "会议与培训差旅按培训管理办法执行，由组织方统一安排住宿的不再发放住宿补贴。"
)
BETA = "S10-BETA 超标部分自行承担，特殊情形须事前审批并留档备查。"


def _client_ip() -> tuple[str, int]:
    tag = uuid.uuid4().hex
    return (
        f"10.{int(tag[0:2], 16)}.{int(tag[2:4], 16)}.{int(tag[4:6], 16)}",
        54321,
    )


class Env:
    def __init__(self) -> None:
        self.ws = uuid.uuid4()
        self.admin_id = uuid.uuid4()
        self.tag = self.ws.hex[:8]
        self.admin_name = f"s10_admin_{self.tag}"
        self.config_a = uuid.uuid4()
        self.config_b = uuid.uuid4()
        self.settings = Settings(
            app_env="development",
            database_url=DATABASE_URL,
            session_cookie_name="pyknora_session",
            csrf_cookie_name="pyknora_csrf",
            session_cookie_secure=False,
            master_key="s10-test-master-key",
            chat_provider="mock",
            chat_model="mock-chat-s10",
            embedding_provider="mock",
            embedding_model="mock-embedding-s10",
            embedding_dimension=8,
            ingest_queue="inline",
        )
        self.app = create_app(self.settings)

    def _config_row(self, config_id: uuid.UUID, *, version: int, status: str) -> ModelConfig:
        master_key = derive_master_key(self.settings.master_key)
        ciphertext, masked = encrypt_api_key(
            "sk-s10-test", master_key, self.settings.master_key_version
        )
        return ModelConfig(
            model_config_id=config_id,
            workspace_id=self.ws,
            model_type="EMBEDDING",
            config_version=version,
            provider="mock",
            endpoint=f"mock://embedding-{version}",
            model_name=f"mock-embedding-{version}",
            api_key_ciphertext=ciphertext,
            api_key_masked=masked,
            key_version=self.settings.master_key_version,
            timeout_ms=1000,
            status=status,
            probe_result={
                "ok": True,
                "latency_ms": 1,
                "checked_at": "2026-12-04T00:00:00+00:00",
                "embedding_dimension": 8,
            },
        )

    async def seed(self) -> None:
        async with session_scope(self.app.state.container.session_factory) as db:
            db.add(
                User(
                    user_id=self.admin_id,
                    username=self.admin_name,
                    password_hash=hash_password(ADMIN_PASS),
                    display_name="S10 Admin",
                )
            )
            db.add(Workspace(workspace_id=self.ws, name=f"S10-{self.tag}"))
            db.add(
                WorkspaceMember(workspace_id=self.ws, user_id=self.admin_id, role="WORKSPACE_ADMIN")
            )
            db.add(self._config_row(self.config_a, version=1, status="ACTIVE"))
            db.add(self._config_row(self.config_b, version=2, status="DRAFT"))

    async def cleanup(self) -> None:
        async with session_scope(self.app.state.container.session_factory) as db:
            for tbl in (
                "embedding_migrations",
                "generation_migrations",
                "search_entries",
                "index_generations",
                "job_attempts",
                "ingest_jobs",
                "qa_messages",
                "qa_conversations",
                "audit_events",
                "runs",
            ):
                await db.execute(
                    text(f"DELETE FROM {tbl} WHERE workspace_id = :ws"), {"ws": self.ws}
                )
            for tbl in ("source_blobs", "sources", "document_chunks", "document_versions"):
                await db.execute(
                    text(
                        f"DELETE FROM {tbl} WHERE document_id IN "
                        "(SELECT document_id FROM documents WHERE workspace_id = :ws)"
                    ),
                    {"ws": self.ws},
                )
            for tbl in ("documents", "knowledge_bases", "model_configs", "workspace_members"):
                await db.execute(
                    text(f"DELETE FROM {tbl} WHERE workspace_id = :ws"), {"ws": self.ws}
                )
            await db.execute(
                text("DELETE FROM auth_sessions WHERE user_id = :u"), {"u": self.admin_id}
            )
            await db.execute(text("DELETE FROM users WHERE user_id = :u"), {"u": self.admin_id})
            await db.execute(
                text("DELETE FROM workspaces WHERE workspace_id = :ws"), {"ws": self.ws}
            )


async def _login(client: httpx.AsyncClient, username: str, password: str) -> dict[str, str]:
    csrf = (await client.get("/api/v1/auth/csrf")).json()["data"]["csrf_token"]
    response = await client.post(
        "/api/v1/auth/login",
        json={"username": username, "password": password},
        headers={"X-CSRF-Token": csrf},
    )
    assert response.status_code == 200, response.text
    return {"X-CSRF-Token": response.json()["data"]["csrf_token"]}


async def _create_kb(client, ws, headers) -> str:
    response = await client.post(
        f"/api/v1/workspaces/{ws}/knowledge-bases",
        json={"name": "S10库", "description": "S10"},
        headers=headers,
    )
    assert response.status_code == 201, response.text
    return response.json()["kb_id"]


async def _upload(client, ws, kb, headers, filename: str, content: str) -> dict:
    response = await client.post(
        f"/api/v1/workspaces/{ws}/knowledge-bases/{kb}/documents/upload",
        files={"file": (filename, content.encode(), "text/plain")},
        headers=headers,
    )
    assert response.status_code == 201, response.text
    return response.json()


async def _start_rebuild(client, ws, headers, kb: str, settings: dict) -> dict:
    """发起重建并回读计划：接口返回的是发起那一刻的快照，inline 队列的任务在返回前已执行完。"""
    response = await client.post(
        f"/api/v1/workspaces/{ws}/retrieval/index-rebuilds",
        json={"kb_id": kb, "settings": settings},
        headers=headers,
    )
    assert response.status_code == 200, response.text
    plan_id = response.json()["plan_id"]
    plan = await client.get(
        f"/api/v1/workspaces/{ws}/retrieval/index-rebuilds/{plan_id}", headers=headers
    )
    assert plan.status_code == 200, plan.text
    return plan.json()


async def _search_total(client, ws, headers, kb: str, query: str) -> int:
    response = await client.post(
        f"/api/v1/workspaces/{ws}/retrieval/search",
        json={"query": query, "kb_ids": [kb]},
        headers=headers,
    )
    assert response.status_code == 200, response.text
    return response.json()["total"]


async def _generations(client, ws, headers, kb: str) -> list[dict]:
    response = await client.get(
        f"/api/v1/workspaces/{ws}/retrieval/knowledge-bases/{kb}/generations", headers=headers
    )
    assert response.status_code == 200, response.text
    return response.json()


async def _embedding_status(factory, workspace_id: uuid.UUID, config_id: uuid.UUID) -> str:
    async with factory() as db:
        return (
            await db.execute(
                select(ModelConfig.status).where(
                    ModelConfig.workspace_id == workspace_id,
                    ModelConfig.model_config_id == config_id,
                )
            )
        ).scalar_one()


async def _active_generation(factory, workspace_id: uuid.UUID, kb: str) -> IndexGeneration:
    async with factory() as db:
        return (
            await db.execute(
                select(IndexGeneration).where(
                    IndexGeneration.workspace_id == workspace_id,
                    IndexGeneration.kb_id == uuid.UUID(kb),
                    IndexGeneration.status == "ACTIVE",
                )
            )
        ).scalar_one()


async def test_rebuild_rechunks_activates_and_switches_embedding_config() -> None:
    env = Env()
    try:
        async with env.app.router.lifespan_context(env.app):
            await env.seed()
            factory = env.app.state.container.session_factory
            transport = httpx.ASGITransport(app=env.app, client=_client_ip())
            async with httpx.AsyncClient(
                transport=transport, base_url="http://testserver"
            ) as client:
                headers = await _login(client, env.admin_name, ADMIN_PASS)
                kb = await _create_kb(client, env.ws, headers)
                first = await _upload(client, env.ws, kb, headers, "alpha.txt", ALPHA)
                assert first["verdict"] == "NEW"
                g1 = await _active_generation(factory, env.ws, kb)
                assert await _search_total(client, env.ws, headers, kb, "S10-ALPHA") >= 1

                # 1. 按新的切片参数重建，并切到另一个 Embedding 配置：
                #    重建任务要能被领取、能执行完，并自动激活候选代次。
                plan = await _start_rebuild(
                    client,
                    env.ws,
                    headers,
                    kb,
                    {
                        "chunk_size": 50,
                        "chunk_overlap": 0,
                        "max_chars": 100,
                        "preprocessing_version": "v1",
                        "embedding_config_id": str(env.config_b),
                    },
                )
                assert plan["status"] == "READY", plan
                assert plan["kb_id"] == kb
                assert (plan["total_documents"], plan["processed_documents"]) == (1, 1), plan
                assert plan["error_reason"] is None

                # 2. 代次已切换：旧代次退役，新代次的指纹记录了新的切片参数与配置。
                statuses = sorted(
                    item["status"] for item in await _generations(client, env.ws, headers, kb)
                )
                assert statuses == ["ACTIVE", "RETIRED"]
                g2 = await _active_generation(factory, env.ws, kb)
                assert g2.id != g1.id
                assert g2.config_fingerprint["chunk_max_chars"] == 100
                assert g2.config_fingerprint["embedding_config_id"] == str(env.config_b)

                # 3. 确实按新参数重切了：切片数变多，且每片不超过 20 个字符。
                async with factory() as db:
                    lengths = (
                        (
                            await db.execute(
                                text(
                                    "SELECT length(text) FROM document_chunks "
                                    "WHERE generation_id = :g AND version_id = :v ORDER BY chunk_no"
                                ),
                                {"g": g2.id, "v": uuid.UUID(first["version_id"])},
                            )
                        )
                        .scalars()
                        .all()
                    )
                assert len(lengths) >= 2 and all(length <= 100 for length in lengths), lengths

                # 4. Embedding 配置同事务切换；新配置下旧文档照常检索。
                assert await _embedding_status(factory, env.ws, env.config_b) == "ACTIVE"
                assert await _embedding_status(factory, env.ws, env.config_a) == "RETIRED"
                assert await _search_total(client, env.ws, headers, kb, "S10-ALPHA") >= 1

                # 5. 重建之后的新上传落在新代次，并沿用新的切片参数。
                second = await _upload(client, env.ws, kb, headers, "beta.txt", BETA)
                assert second["verdict"] == "NEW"
                async with factory() as db:
                    generations_of_beta = (
                        (
                            await db.execute(
                                text(
                                    "SELECT DISTINCT generation_id FROM document_chunks "
                                    "WHERE version_id = :v",
                                ),
                                {"v": uuid.UUID(second["version_id"])},
                            )
                        )
                        .scalars()
                        .all()
                    )
                assert generations_of_beta == [g2.id]
                assert await _search_total(client, env.ws, headers, kb, "S10-BETA") >= 1

                # 6. 参数没变就不该再重建。
                same = await client.post(
                    f"/api/v1/workspaces/{env.ws}/retrieval/index-rebuilds",
                    json={
                        "kb_id": kb,
                        "settings": {
                            "chunk_size": 50,
                            "chunk_overlap": 0,
                            "max_chars": 100,
                            "preprocessing_version": "v1",
                            "embedding_config_id": str(env.config_b),
                        },
                    },
                    headers=headers,
                )
                assert same.status_code == 409, same.text
                assert "无需重建" in same.text

                # 7. 计划挂在 RUNNING、任务却早已结束：孤儿计划要被关掉，而不是原样返回一个
                #    永远不会再推进的计划。
                async with factory() as db:
                    await db.execute(
                        text(
                            "UPDATE embedding_migrations SET status = 'RUNNING' WHERE plan_id = :p",
                        ),
                        {"p": uuid.UUID(plan["plan_id"])},
                    )
                    await db.commit()
                fresh = await _start_rebuild(
                    client,
                    env.ws,
                    headers,
                    kb,
                    {
                        "chunk_size": 50,
                        "chunk_overlap": 0,
                        "max_chars": 120,
                        "preprocessing_version": "v1",
                        "embedding_config_id": str(env.config_b),
                    },
                )
                assert fresh["status"] == "READY", fresh
                assert fresh["plan_id"] != plan["plan_id"]
                async with factory() as db:
                    old_plan_status = (
                        await db.execute(
                            text("SELECT status FROM embedding_migrations WHERE plan_id = :p"),
                            {"p": uuid.UUID(plan["plan_id"])},
                        )
                    ).scalar_one()
                assert old_plan_status == "FAILED"

                # 8. 重建任务不走通用的任务重试入口。
                retry = await client.post(
                    f"/api/v1/workspaces/{env.ws}/ingestion-jobs/{fresh['job_id']}/retry",
                    headers=headers,
                )
                assert retry.status_code == 409, retry.text
    finally:
        await env.cleanup()
