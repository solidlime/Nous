"""Chat HTTP routes — thin registration layer.

Split into 3 sub-modules:
- chat_stream.py — SSE streaming endpoint (+ helpers)
- chat_messages.py — session CRUD, message updates, rollback
- chat_management.py — config, tools, commitments, attachments, tool execution
"""

from __future__ import annotations

from nous.api.http.routers.chat.avatar_models import (  # noqa: F401
    list_avatar_models,
    serve_avatar_model,
    upload_avatar_model,
)
from nous.api.http.routers.chat.chat_management import (  # noqa: F401
    attachment_serve,
    attachment_upload,
    execute_chat_tool,
    get_chat_commitments,
    get_chat_config,
    get_config_defaults,
    list_mcp_tools,
    memory_image_serve,
    save_chat_config,
)
from nous.api.http.routers.chat.chat_messages import (  # noqa: F401
    delete_chat_session,
    get_chat_session,
    list_chat_sessions,
    rename_chat_session,
    rollback_chat_session,
    update_chat_message,
)
from nous.api.http.routers.chat.chat_stream import (  # noqa: F401
    chat_approval,
    chat_dialog,
    chat_endpoint,
    chat_events,
    chat_events_epoch,
    chat_follow_up,
    chat_steer,
    chat_turn_cancel,
)


def register_chat_routes(mcp) -> None:
    """HTTP chat routes — thin registration layer."""
    mcp.custom_route("/api/chat/{persona}/config", methods=["GET"])(get_chat_config)
    mcp.custom_route("/api/chat/{persona}/config", methods=["POST"])(save_chat_config)
    mcp.custom_route("/api/chat/{persona}/config/defaults", methods=["GET"])(get_config_defaults)
    mcp.custom_route("/api/chat/{persona}/mcp-tools", methods=["GET"])(list_mcp_tools)
    mcp.custom_route("/api/chat/{persona}", methods=["POST"])(chat_endpoint)
    mcp.custom_route("/api/chat/{persona}/events", methods=["GET"])(chat_events)
    mcp.custom_route("/api/chat/{persona}/events/epoch", methods=["GET"])(chat_events_epoch)
    mcp.custom_route("/api/chat/{persona}/approval", methods=["POST"])(chat_approval)
    mcp.custom_route("/api/chat/{persona}/dialog", methods=["POST"])(chat_dialog)
    mcp.custom_route("/api/chat/{persona}/steer", methods=["POST"])(chat_steer)
    mcp.custom_route("/api/chat/{persona}/follow_up", methods=["POST"])(chat_follow_up)
    mcp.custom_route("/api/chat/{persona}/turn/{turn_id}/cancel", methods=["POST"])(chat_turn_cancel)
    mcp.custom_route("/api/chat/{persona}/commitments", methods=["GET"])(get_chat_commitments)
    mcp.custom_route("/api/chat/{persona}/sessions", methods=["GET"])(list_chat_sessions)
    mcp.custom_route("/api/chat/{persona}/sessions/{session_id}", methods=["GET"])(get_chat_session)
    mcp.custom_route("/api/chat/{persona}/sessions/{session_id}/title", methods=["PUT"])(rename_chat_session)
    mcp.custom_route("/api/chat/{persona}/sessions/{session_id}", methods=["DELETE"])(delete_chat_session)
    mcp.custom_route("/api/chat/{persona}/sessions/{session_id}/messages/{msg_id}", methods=["PUT"])(
        update_chat_message
    )
    mcp.custom_route("/api/chat/{persona}/sessions/{session_id}/rollback", methods=["POST"])(rollback_chat_session)
    mcp.custom_route("/api/chat/{persona}/attachment/upload", methods=["POST"])(attachment_upload)
    mcp.custom_route("/api/chat/{persona}/attachment/{filename}", methods=["GET"])(attachment_serve)
    mcp.custom_route("/api/chat/{persona}/persona/images/{filename}", methods=["GET"])(memory_image_serve)
    mcp.custom_route("/api/chat/{persona}/tool", methods=["POST"])(execute_chat_tool)
    mcp.custom_route("/api/chat/{persona}/avatar/models", methods=["GET"])(list_avatar_models)
    mcp.custom_route("/api/chat/{persona}/avatar/model", methods=["GET"])(serve_avatar_model)
    mcp.custom_route("/api/chat/{persona}/avatar/model", methods=["POST"])(upload_avatar_model)
