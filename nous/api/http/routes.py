from __future__ import annotations

from nous.api.http.routers import (
    register_admin_routes,
    register_agent_settings_routes,
    register_alias_routes,
    register_chat_routes,
    register_dev_files_routes,
    register_dev_routes,
    register_events_ingest_routes,
    register_events_routes,
    register_image_gen_routes,
    register_inbox_routes,
    register_item_routes,
    register_kanban_routes,
    register_mcp_server_routes,
    register_memory_routes,
    register_metrics_routes,
    register_orchestrator_routes,
    register_persona_routes,
    register_persona_settings_routes,
    register_pi_extension_routes,
    register_project_context_routes,
    register_search_routes,
    register_session_events_routes,
    register_skills_routes,
    register_tts_routes,
    register_wiki_routes,
)


def register_http_routes(mcp) -> None:
    """Register HTTP routes on the FastMCP server."""
    register_persona_routes(mcp)
    register_agent_settings_routes(mcp)
    register_persona_settings_routes(mcp)
    register_mcp_server_routes(mcp)
    register_memory_routes(mcp)
    register_alias_routes(mcp)
    register_search_routes(mcp)
    register_item_routes(mcp)
    register_admin_routes(mcp)
    register_chat_routes(mcp)
    register_skills_routes(mcp)
    register_pi_extension_routes(mcp)
    register_tts_routes(mcp)
    register_events_routes(mcp)
    register_events_ingest_routes(mcp)
    register_session_events_routes(mcp)
    register_image_gen_routes(mcp)
    register_wiki_routes(mcp)
    register_project_context_routes(mcp)
    register_metrics_routes(mcp)
    register_orchestrator_routes(mcp)
    register_inbox_routes(mcp)
    register_kanban_routes(mcp)
    register_dev_files_routes(mcp)
    register_dev_routes(mcp)
