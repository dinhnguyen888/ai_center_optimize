import json
from pathlib import Path
from urllib.parse import urlsplit

from ceca_center.models.schemas import ServiceError


def mcp_server(settings, name):
    try:
        if settings.mcp_servers.stat().st_size > 65536:
            raise ValueError()
        value = json.loads(settings.mcp_servers.read_text())["servers"][name]
        if name == "odoo":
            address = urlsplit(value["url"])
            if value["transport"] != "odoo_bridge" or address.scheme not in (
                "http",
                "https",
            ):
                raise ValueError()
            if (
                not address.hostname
                or address.username
                or address.password
                or address.query
                or address.fragment
            ):
                raise ValueError()
            if not Path(value["key_file"]).is_absolute() or not isinstance(
                value["tools"], list
            ):
                raise ValueError()
            if len(value["tools"]) > 100 or any(
                not isinstance(tool, str) or not 0 < len(tool) <= 80
                for tool in value["tools"]
            ):
                raise ValueError()
        elif name == "ai_service":
            if value != {
                "transport": "stdio",
                "module": "ceca_center.services.adapters.mcp_server",
            }:
                raise ValueError()
        else:
            raise ValueError()
        return value
    except (OSError, ValueError, KeyError, TypeError):
        raise ServiceError(503, "mcp_configuration_invalid") from None
