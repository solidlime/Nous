from nous.api.http.routers.admin import register_admin_routes
from nous.api.http.routers.events_ingest import register_events_ingest_routes
from nous.api.http.routers.mcp_servers import register_mcp_server_routes
from nous.api.http.routers.memory.aliases import register_alias_routes
from nous.api.http.routers.memory.memory import register_memory_routes
from nous.api.http.routers.memory.project_context import register_project_context_routes
from nous.api.http.routers.memory.relations import register_relation_routes
from nous.api.http.routers.memory.search import register_search_routes
from nous.api.http.routers.memory.wiki import register_wiki_routes
from nous.api.http.routers.metrics import register_metrics_routes
from nous.api.http.routers.persona import register_persona_routes
from nous.api.http.routers.persona.item import register_item_routes
from nous.api.http.routers.persona.persona_agent_settings import register_agent_settings_routes
from nous.api.http.routers.persona.persona_settings import register_persona_settings_routes
from nous.api.http.routers.persona.skills import register_skills_routes
from nous.api.http.routers.session.session_events import register_session_events_routes

__all__ = [
    "register_admin_routes",
    "register_agent_settings_routes",
    "register_alias_routes",
    "register_events_ingest_routes",
    "register_item_routes",
    "register_mcp_server_routes",
    "register_memory_routes",
    "register_metrics_routes",
    "register_persona_routes",
    "register_persona_settings_routes",
    "register_project_context_routes",
    "register_relation_routes",
    "register_search_routes",
    "register_session_events_routes",
    "register_skills_routes",
    "register_wiki_routes",
]
