from unittest.mock import patch

import pytest

from onmyoji_daemon.mcp.mini_apps.service import MiniAppsMcpError, MiniAppsMcpService
from onmyoji_daemon.mcp.mini_apps.tools import MiniAppsToolRegistry
from onmyoji_daemon.rpc import RpcError


def test_named_mini_apps_tools_replace_generic_invocation(tmp_path):
    registry = MiniAppsToolRegistry(tmp_path)
    names = {item["name"] for item in registry.definitions()}
    generic_invocation = ".".join(("mini_apps", "invoke"))
    assert generic_invocation not in names
    assert {"mini_apps.status", "mini_apps.create", "mini_apps.publish", "mini_apps.oauth_start"} <= names
    assert not any(name.startswith("mini_apps.tunnel_") for name in names)


def test_mutations_require_confirmation_and_delegate_the_named_action(tmp_path):
    registry = MiniAppsToolRegistry(tmp_path)
    with pytest.raises(MiniAppsMcpError, match="confirm=true"):
        registry.call("mini_apps.publish", {"id": "app-1"})
    with patch("onmyoji_daemon.mcp.mini_apps.tools.MiniAppsMcpService") as service:
        service.return_value.invoke.return_value = {"published": True}
        assert registry.call("mini_apps.publish", {"id": "app-1", "confirm": True}) == {"published": True}
        service.return_value.invoke.assert_called_once_with("publish", {"id": "app-1", "confirm": True})


def test_catalog_tools_have_explicit_arguments_and_delegate_rpc(tmp_path):
    registry = MiniAppsToolRegistry(tmp_path)
    schemas = {item["name"]: item["input_schema"] for item in registry.definitions()}
    assert {"slug", "title", "root_path", "confirm"} == set(schemas["mini_apps.catalog_create"]["required"])
    assert {"slug", "enabled", "confirm"} == set(schemas["mini_apps.catalog_set_external"]["required"])
    assert schemas["mini_apps.catalog_set_external"]["additionalProperties"] is False
    assert "mini_apps.catalog_rollback" not in schemas
    assert schemas["mini_apps.catalog_publish"]["properties"]["expected_revision"]["type"] == "integer"
    assert schemas["mini_apps.catalog_check_backend"]["required"] == []
    assert {"slug", "target_path", "confirm"} == set(schemas["mini_apps.catalog_copy_source"]["required"])
    assert {"slug", "target_path", "confirm"} == set(schemas["mini_apps.catalog_copy_data"]["required"])
    assert {"slug", "source_path", "expected_revision", "confirm"} == set(schemas["mini_apps.catalog_restore_data"]["required"])

    arguments = {"slug": "dashboard", "enabled": True, "confirm": True}
    with patch("onmyoji_daemon.mcp.mini_apps.tools.MiniAppsMcpService") as service:
        registry.call("mini_apps.catalog_set_external", arguments)
        service.return_value.invoke.assert_called_once_with("catalog.set-external", arguments)
    with pytest.raises(MiniAppsMcpError, match="confirm=true"):
        registry.call("mini_apps.catalog_set_external", {"slug": "dashboard", "enabled": True})


def test_catalog_publish_rpc_has_time_for_copy_and_preserves_domain_errors(tmp_path):
    with patch("onmyoji_daemon.mcp.mini_apps.service.call") as rpc:
        service = MiniAppsMcpService(tmp_path, rpc=rpc, endpoint_reader=lambda _root: ("127.0.0.1", 1, "token"))
        args = {"slug": "dashboard", "confirm": True}
        service.invoke("catalog.publish", args)
        rpc.assert_called_once_with("127.0.0.1", 1, "token", "mini-apps.catalog.publish", args, timeout=120)
        rpc.side_effect = RpcError("A publicação excedeu o limite de bytes.", "release_too_large")
        with pytest.raises(MiniAppsMcpError, match="limite de bytes") as error:
            service.invoke("catalog.publish", args)
        assert error.value.code == "release_too_large"
