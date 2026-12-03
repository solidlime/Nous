from __future__ import annotations

from nous.api.http.routers.persona.persona_crud import create_persona, delete_persona, update_persona_profile
from nous.api.http.routers.persona.persona_dashboard import (
    dashboard_data,
    dashboard_page,
    dashboard_page_persona,
    next_dashboard_page,
    next_dashboard_page_persona,
)
from nous.api.http.routers.persona.persona_dashboard_v2 import register_persona_v2_routes
from nous.api.http.routers.persona.persona_health import health, list_personas
from nous.api.http.routers.persona.persona_import_agents import import_definitions, preview_import

__all__ = ["register_persona_routes"]

# persona_import.import_conversation は登録しない。body の file_path をそのまま
# open するので、外部に出すとコンテナ内の任意ファイルを記憶に取り込める。
# 必要になったらアップロード＋パス固定にしてからここに足す。


def register_persona_routes(mcp) -> None:
    mcp.custom_route("/health", methods=["GET"])(health)
    mcp.custom_route("/api/personas", methods=["GET"])(list_personas)
    # 改訂21 → S8: `/` は新画面が本番。旧画面は `/dashboard/{persona}` に退路として
    # 残す（削除予定日まで）。`/next` は昔のブックマークを切らないために残す。
    mcp.custom_route("/", methods=["GET"])(dashboard_page)
    mcp.custom_route("/dashboard/{persona}", methods=["GET"])(dashboard_page_persona)
    mcp.custom_route("/next", methods=["GET"])(next_dashboard_page)
    mcp.custom_route("/next/{persona}", methods=["GET"])(next_dashboard_page_persona)
    mcp.custom_route("/api/dashboard/{persona}", methods=["GET"])(dashboard_data)
    mcp.custom_route("/api/personas", methods=["POST"])(create_persona)
    mcp.custom_route("/api/personas/{persona}", methods=["DELETE"])(delete_persona)
    # d5: card.png削除（内部使用ゼロ）。profile PUTはscripts/seed.pyが使用中のため残す。
    mcp.custom_route("/api/personas/{persona}/profile", methods=["PUT"])(update_persona_profile)
    # カード #199: pi の人形定義（agents/*.md）をペルソナとして取り込む。
    # 外向きの副作用が大きいのでプレビューを先に置く。再実行しても同じ結果。
    mcp.custom_route("/api/personas/import", methods=["POST"])(import_definitions)
    mcp.custom_route("/api/personas/import/preview", methods=["GET"])(preview_import)
    register_persona_v2_routes(mcp)
