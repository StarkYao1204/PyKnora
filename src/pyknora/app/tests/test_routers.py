"""路由自动发现的护栏测试：模块提供 router/routers 就会被挂载。"""

from __future__ import annotations

from fastapi.routing import APIRoute

from pyknora.app.routers import _module_names, collect_routers


def _paths() -> set[str]:
    paths: set[str] = set()
    for router in collect_routers():
        for route in router.routes:
            assert isinstance(route, APIRoute)
            paths.add(route.path)
    return paths


def test_module_names_are_sorted_and_complete() -> None:
    names = _module_names()
    assert names == sorted(names)
    assert "identity" in names
    assert "models" in names
    assert "retrieval" in names
    assert "runtime" in names


def test_all_started_modules_are_mounted() -> None:
    paths = _paths()
    # health
    assert "/health/live" in paths
    # identity：accounts + tenancy
    assert "/auth/login" in paths
    assert "/workspaces" in paths
    assert "/workspaces/{workspace_id}/members" in paths
    assert "/workspaces/{workspace_id}/registrations" in paths
    assert "/auth/register" in paths
    assert "/auth/register-admin" in paths
    # 库级授权已下线。
    assert "/workspaces/{workspace_id}/knowledge-bases/{kb_id}/grants" not in paths
    # models：config
    assert "/workspaces/{workspace_id}/model-configs" in paths
    # runtime
    assert "/workspaces/{workspace_id}/runs/{run_id}" in paths
    assert "/workspaces/{workspace_id}/audit-events" in paths


def test_module_without_api_is_ignored() -> None:
    """未开工的模块（无 api.py）不会导致挂载失败。"""
    routers = collect_routers()
    assert all(r is not None for r in routers)
