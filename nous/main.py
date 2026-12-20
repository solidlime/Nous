from __future__ import annotations

import asyncio
import json
import logging
import os
from pathlib import Path
from typing import TYPE_CHECKING, Any

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.tools.base import Tool
from mcp.server.transport_security import TransportSecuritySettings
from mcp.shared.exceptions import MCPError

if TYPE_CHECKING:
    from starlette.requests import Request

    from nous.application.workers.scheduler_worker import SchedulerWorker
    from nous.services.orchestrator import OrchestratorLedger

from nous import __version__
from nous.api.http.routes import register_http_routes
from nous.api.mcp.middleware import PersonaMiddleware
from nous.api.mcp.tools import register_tools
from nous.application.use_cases import AppContextRegistry
from nous.config.settings import get_settings
from nous.infrastructure.logging.structured import get_logger, setup_logging

# Set HF_HOME early, before any module triggers huggingface_hub import
# This must happen before huggingface_hub.constants is evaluated
_data_root = os.environ.get("NOUS_DATA_ROOT", str(Path(__file__).resolve().parent.parent / "data"))
os.environ.setdefault("HF_HOME", str(Path(_data_root) / "cache" / "huggingface"))

# ── Monkey-patch Tool.run() to re-raise MCPError (preserves JSON-RPC error codes) ──
# MCPServer's Tool.run() wraps all exceptions in ToolError, but MCPError must
# propagate unwrapped so the low-level MCP server can convert it to a proper
# JSON-RPC error response (e.g. -32000 PERSONA_REQUIRED). Persona *resolution*
# failures are translated to the common tool envelope instead (audit C1), so
# `X-Persona: <unknown>` yields error.code=NOT_FOUND rather than ToolError's
# opaque "Error executing tool <name>" text (v4.0.1).
_original_tool_run = Tool.run

from mcp.server.mcpserver.exceptions import ToolError  # noqa: E402

from nous.api.mcp._envelope import ToolErrorCode, tool_error  # noqa: E402
from nous.domain.shared.errors import PersonaNotFoundError, PersonaValidationError  # noqa: E402

_PERSONA_ERROR_CODES: dict[type[BaseException], ToolErrorCode] = {
    PersonaNotFoundError: ToolErrorCode.NOT_FOUND,
    PersonaValidationError: ToolErrorCode.VALIDATION_ERROR,
}


def _persona_error_envelope(exc: BaseException) -> str | None:
    """Return the C1 envelope for a persona resolution failure, else None.

    Tool.run() re-wraps what the tool body raised and chains the original with
    ``raise ... from exc`` (``__cause__``), so the *explicit* chain is walked —
    ``__context__`` is deliberately not followed: it can hold an already-handled
    persona error raised while a different failure was being reported.
    """
    seen: set[int] = set()
    current: BaseException | None = exc
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        code = _PERSONA_ERROR_CODES.get(type(current))
        if code is not None:
            return tool_error(code, str(current))
        current = current.__cause__
    return None


async def _patched_tool_run(self, arguments, context=None, convert_result=False):
    try:
        # fastmcp Tool.run の context 引数は Optional を受ける（型は None を許さず宣言される）
        return await _original_tool_run(self, arguments, context, convert_result)  # pyright: ignore[reportArgumentType]
    except ToolError as e:
        cause = e.__cause__ or e.__context__
        if isinstance(cause, MCPError):
            raise cause from None
        envelope = _persona_error_envelope(e)
        if envelope is not None:
            # Persona resolution sits below every tool, so no tool body can wrap it.
            return self.fn_metadata.convert_result(envelope) if convert_result else envelope
        raise
    except MCPError:
        raise


# fastmcp の Tool.run をエラー変換パッチで置き換える（monkey patch: setattr で割当てる）
setattr(Tool, "run", _patched_tool_run)  # noqa: B010


def _install_mcp_allowlist() -> None:
    """SDK は完全一致と `:*` 接頭辞しか見ないため、CIDR/ワイルドカード対応の照合に差し替える."""
    from mcp.server.transport_security import TransportSecurityMiddleware

    from nous.config.mcp_allowlist import host_allowed, origin_allowed

    logger = logging.getLogger(__name__)

    def _validate_host(self, host: str | None) -> bool:
        if not host:
            return False
        if host_allowed(self.settings.allowed_hosts, host):
            return True
        logger.warning("Invalid Host header: %s", host)
        return False

    def _validate_origin(self, origin: str | None) -> bool:
        if not origin:
            return True
        if origin_allowed(self.settings.allowed_origins, origin):
            return True
        logger.warning("Invalid Origin header: %s", origin)
        return False

    setattr(TransportSecurityMiddleware, "_validate_host", _validate_host)  # noqa: B010
    setattr(TransportSecurityMiddleware, "_validate_origin", _validate_origin)  # noqa: B010


_install_mcp_allowlist()


def _parse_allowlist(value: object, default: list[str]) -> list[str]:
    """Coerce a WebUI override (comma-separated str), env string, or list into a host list."""
    if isinstance(value, list) and value:
        return [str(v).strip() for v in value if str(v).strip()]
    if isinstance(value, str) and value.strip():
        from nous.config.settings import _parse_str_list

        parsed = _parse_str_list(value)
        if parsed:
            return parsed
    return default


def _default_transport_security() -> TransportSecuritySettings:
    """Allowlist for the MCP SDK's DNS-rebinding protection.

    The SDK auto-enables protection with a localhost-only allowlist, which
    421-rejects intra-docker clients (mcp-hub → Host: nous:26262).
    Values come from Settings defaults, environment, or WebUI overrides
    (mcp_security.* — restart to apply). Protection itself stays ON.
    Entries accept exact matches, `host:*`, wildcards and CIDR (see mcp_allowlist).
    """
    from nous.config.runtime_config import RuntimeConfigManager
    from nous.config.settings import McpSecurityConfig

    defaults = McpSecurityConfig()
    cfg = RuntimeConfigManager()
    hosts, _ = cfg.get_effective_value("mcp_security", "allowed_hosts")
    origins, _ = cfg.get_effective_value("mcp_security", "allowed_origins")
    return TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=_parse_allowlist(hosts, defaults.allowed_hosts),
        allowed_origins=_parse_allowlist(origins, defaults.allowed_origins),
    )


class MemoryFastMCP(MCPServer):
    """MCPServer subclass injecting PersonaMiddleware + SecurityHeaders + CORS."""

    def _add_cors_middleware(self, app):
        from starlette.middleware.cors import CORSMiddleware

        from nous.api.http.middleware import SecurityHeadersMiddleware

        settings = get_settings()
        cfg = settings.cors
        app.add_middleware(
            CORSMiddleware,
            allow_origins=cfg.allowed_origins,
            allow_credentials=cfg.allow_credentials,
            allow_methods=cfg.allow_methods,
            allow_headers=cfg.allow_headers,
        )
        app.add_middleware(SecurityHeadersMiddleware)

    def streamable_http_app(self, **kwargs):
        kwargs.setdefault("json_response", True)
        kwargs.setdefault("stateless_http", True)
        if "transport_security" not in kwargs:
            kwargs["transport_security"] = _default_transport_security()
        app = super().streamable_http_app(**kwargs)
        app.add_middleware(PersonaMiddleware)
        self._add_cors_middleware(app)
        return app

    def sse_app(self, **kwargs):
        if "transport_security" not in kwargs:
            kwargs["transport_security"] = _default_transport_security()
        app = super().sse_app(**kwargs)
        app.add_middleware(PersonaMiddleware)
        self._add_cors_middleware(app)
        return app


def _mount_static_files(mcp: MemoryFastMCP) -> None:
    """Mount /static/ と /static-next/ を配信する（改訂21）。

    /static-next/ が本番の画面（S8 で `/` に切替済み）。旧 /static/ の実体は削除済みで、
    このマウントは URL を 404 のまま残すためだけに置いてある（撤去は別カード）。
    """
    import mimetypes

    from starlette.responses import FileResponse, Response

    roots = {
        "/static": Path(__file__).resolve().parent / "api" / "http" / "static",
        "/static-next": Path(__file__).resolve().parent / "api" / "http" / "static-next",
    }

    def _serve(prefix: str):
        static_dir = roots[prefix]

        async def serve_static(request: Request):  # noqa: F821
            filepath = request.path_params.get("filepath", "").lstrip("/")
            safe_path = Path(filepath).as_posix().lstrip("/")

            full_path = (static_dir / safe_path).resolve()
            if not full_path.is_relative_to(static_dir.resolve()):
                return Response("Not Found", status_code=404)
            if not full_path.is_file():
                return Response("Not Found", status_code=404)

            mime_type, _ = mimetypes.guess_type(str(full_path))
            if full_path.suffix == ".wasm":
                # 環境によって guess_type が None / 誤値を返すため明示する（WASM は正しい MIME 必須）。
                mime_type = "application/wasm"
            # サブモジュールは ?v= で版付けできない。更新がキャッシュで隠れないよう毎回確かめさせる。
            return FileResponse(
                str(full_path),
                media_type=mime_type or "application/octet-stream",
                headers={"Cache-Control": "no-cache"},
            )

        return serve_static

    for prefix in roots:
        mcp.custom_route(f"{prefix}/{{filepath:path}}", methods=["GET", "HEAD"])(_serve(prefix))


#: 巡回1回で積む起床材料の上限。`pending_wakeups()` の既定（50）のままだと、予算で翌日送りに
#: された行が窓を占めて、51件目以降の新しい相談・雑談が自動起床から飢える（REVIEW 指摘 #7）。
_INBOX_DRAIN_LIMIT = 200


def _inbox_prompt(row: dict[str, Any]) -> str:
    """起床1通を、宛先の1ターンぶんの文面にする。本文の正本は ``body_json``（16.3）。"""
    from nous.services.inbox import FOLLOWUP_KIND

    body = row.get("body_json")
    try:
        decoded = json.loads(body) if isinstance(body, str) else body
    except ValueError:
        decoded = None
    text = decoded.get("text") if isinstance(decoded, dict) else None
    sender = row["sender_id"]

    if row.get("kind") == FOLLOWUP_KIND:
        # 依頼元を再開させるだけの合図。返信を作らせないので「答えよ」とは書かない。
        return (
            f"---\n{str(text or '').strip()}\n---\n"
            "あなたが投げた相談には返答が揃った。返信は要らない。"
            "集まった返答を踏まえて、ここまでの結論を1〜2文で自分の記憶に残せ。"
        )
    if row.get("kind") == "chat":
        # 雑談に「相談に答えよ」と書くと、モデルが助言を探し始めて返事が固くなる。
        # 返信の送り方は consult と同じ（下のコメント）。
        return (
            f"{sender} から雑談の声かけが届いている。\n"
            f"---\n{str(text or '').strip()}\n---\n"
            "タスクは無い。1〜2文で、あなた自身として返せ（あなたの文がそのまま返信になる）。"
        )
    # 返信はオーケストレータが送る（16.5「READ をモデルのツール経由にせず」と同じ理屈）。
    # ツールでも送らせると、従順なモデルでは返信が二重に届く。
    return (
        f"{sender} から相談が届いている。\n"
        f"---\n{str(text or '').strip()}\n---\n"
        "この相談に1〜2文で答えよ。必要なら調べてよい。"
        "今すぐ返せない内容なら、その旨を短く書け（あなたの文がそのまま返信になる）。"
    )


async def _run_inbox_turn(ctx: Any, row: dict[str, Any], config: Any = None) -> tuple[str, dict[str, Any]] | None:
    """起床1件ぶんのターンを回し、(本文, usage) を返す。``None`` はユーザーターン中。

    返信を送るかどうかは呼び元の責務。consult / chat は返信し、継続行は記憶に流す
    だけで返信しない（返すと依頼元と返答者が互いを起こし続ける）。
    """
    from nous.application.chat.service import ChatService, get_turn_hub
    from nous.domain.memory.session_ids import ACTIVITY_SESSION_PREFIX
    from nous.domain.shared.time_utils import get_now

    hub = get_turn_hub()
    if not hub.begin_background_turn(ctx.persona):
        # ユーザーターン中は重ねない（kanban #67）。ack はまだ打たない——
        # 打つと「読んだのに答えない」で行が消える。呼び元が次の巡回へ送る。
        return None
    usage: dict[str, Any] = {}
    prompt = _inbox_prompt(row)
    try:
        parts: list[str] = []
        # 内部ターンの接頭辞は既存の語彙を使う（idle タイマーを自分でリセットしない）。
        session_id = f"{ACTIVITY_SESSION_PREFIX}{get_now().strftime('%Y-%m-%d')}"
        # internal=True: 起床のプロンプトはユーザーの発話ではない（kanban #252）。
        # 応答の記憶化は下で run_hook_extraction を直接呼ぶ（この経路は turn.completed を
        # pi 拡張へ流さない）ので、internal でも記憶に残る。
        async for sse in ChatService().turn_events(ctx, config or ctx.config, session_id, prompt, internal=True):
            if not sse.startswith("data: "):
                continue
            try:
                payload = json.loads(sse.removeprefix("data: "))
            except ValueError:
                continue
            kind = payload.get("type")
            if kind == "text_delta":
                parts.append(str(payload.get("content") or ""))
            elif kind == "done":
                # usage は done に載る。拾わないと相談経路だけ予算が常に0になる。
                raw = payload.get("usage")
                if isinstance(raw, dict):
                    usage = raw
            elif kind == "error":
                raise RuntimeError(f"chat error: {payload.get('message') or payload}")
    finally:
        hub.end_background_turn(ctx.persona)

    answer = "".join(parts).strip()
    # 記憶化。Web チャットのターンは pi 拡張が `turn.completed` を HTTP で投稿し、
    # `routers/chat/events.py` の hook がそれを拾う。相談の内側ターンはループを
    # プロセス内で回すので**その投稿を通らない**——ここで同じ hook を直接呼ばないと、
    # 人形が相談に答えた思考が記憶に残らない（S7-1 の実測で発見）。
    # 返信の成否とは切り離す：抽出が落ちても返信は届ける。
    try:
        from nous.application.hooks.memory_extraction import run_hook_extraction

        await run_hook_extraction(
            ctx,
            ctx.persona,
            {
                "type": "turn.completed",
                "detail": {"user_text": prompt, "assistant_text": answer},
            },
            session_id,
        )
    except Exception:
        get_logger("scheduler").exception("inbox: memory extraction failed (message=%s)", row["message_id"])
    return answer, usage


async def _answer_consult(service: Any, ctx: Any, row: dict[str, Any], config: Any = None) -> dict[str, Any]:
    """起床1件（consult / chat）を1ターンに注入し、その本文を返信として送る。

    名前は consult だけだった頃のまま。chat も文面が違うだけで経路は同じ。
    """
    turn = await _run_inbox_turn(ctx, row, config)
    if turn is None:
        return {"action": "busy"}
    answer, usage = turn
    if not answer:
        # 空のまま ack すると、誰にも届かないまま行が消える（expire も unreplied も
        # pending しか見ないため取り戻せない）。例外にして再試行に乗せる。
        raise RuntimeError("起床ターンの回答が空")
    try:
        service.send(
            str(row["recipient_id"]),
            [str(row["sender_id"])],
            "reply",
            {"text": answer},
            in_reply_to=str(row["message_id"]),
        )
    except Exception:
        # 返信を送れなかった。ack しないので次の巡回で起き直せる（同じ本文の
        # 重複返信は `_folded` が畳む）。
        get_logger("scheduler").exception("inbox: reply failed (message=%s)", row["message_id"])
        return {"action": "reply_failed"}
    # READ(acked) は配送まで終わってから付ける。先に付けると、生成に失敗したときに
    # ack 済みの行が全レーダーから消える（expire / unreplied は pending 限定）。
    service.ack(str(row["message_id"]))
    return {"action": "replied", "usage": usage}


async def _absorb_continuation(service: Any, ctx: Any, row: dict[str, Any], config: Any = None) -> dict[str, Any]:
    """継続行（返答が揃った合図）を1ターンに注入し、**返信せず**記憶に流す。

    返信を送ると、依頼元が起きてまた返信し、返答者がまた起きる（自動返信ループ）。
    ここで起きる理由は統合だけなので、本文は記憶化にしか使わない。
    """
    turn = await _run_inbox_turn(ctx, row, config)
    if turn is None:
        return {"action": "busy"}
    if not turn[0]:
        # 配送はしないが、空回答を嫌って ack すると「統合が走らなかった」ことが
        # 何処にも残らない。consult と同じく例外にして再試行と試行上限に乗せる。
        raise RuntimeError("継続ターンの回答が空")
    service.ack(str(row["message_id"]))
    return {"action": "absorbed", "usage": turn[1]}


def _run_inbox_job(job: dict[str, Any], ledger: OrchestratorLedger) -> dict[str, Any]:
    """``kind="inbox"`` の1回。pending でなければ起きずに ``skipped`` を返す。

    ``activity`` と kind を分けるのは、``recur("activity")`` に引かれて再武装させない
    ため。同じ kind にすると相談1件が周期ごとに永久に起こし続ける。ここは1件1回で
    ``JOB_DONE`` に閉じる。

    ``ActivityWorker.run_persona`` は使わない。あれは ``autonomy_enabled`` が False だと
    何もせず返すので、自律を切っている相手に相談が届かなくなる。相談は人間の発話と
    同格で、本人の自発活動の設定とは独立に届く必要がある。
    """
    from nous.application.chat.pi_rpc_bridge import run_tick
    from nous.application.workers.scheduler_worker import OwnerUnavailableError, QuietHoursError
    from nous.services.inbox import FOLLOWUP_KIND, InboxService

    service = InboxService(ledger)
    message_id = str(job["job_id"]).rsplit(":", 1)[-1]
    # shortcut: 未処理の起床材料が _INBOX_DRAIN_LIMIT を超えると取りこぼす。超えたら単行取得の口を足す。
    row = next(
        (r for r in service.pending_wakeups(limit=_INBOX_DRAIN_LIMIT) if r["message_id"] == message_id),
        None,
    )
    if row is None:
        # acked / expired / failed / 行なし。2周目に同じジョブが来ても即閉じる。
        return {"action": "skipped", "reason": "not pending"}
    try:
        ctx = AppContextRegistry.get(str(job["owner_id"]))
    except PersonaNotFoundError as exc:
        # owner が消えている。QuietHoursError に潰すと毎巡回 defer されて滞留する。
        # 行を pending のまま残すと _drain_inbox が毎巡回でジョブを積み直すので閉じる。
        # 掃除に失敗しても元の例外を優先する（原因を潰さない）。
        try:
            service.fail_now(message_id)
        except Exception:
            get_logger("scheduler").warning("inbox: fail %s failed", message_id, exc_info=True)
        raise OwnerUnavailableError(f"unavailable: {exc}") from exc
    except Exception as exc:  # 削除中の persona など（一時的な失敗かもしれない）
        raise QuietHoursError(f"unavailable: {exc}") from exc
    if ctx.config is None:
        # 取り込んだ人形（カード #199 / #268）は config.json を持たない——あれは WebUI の
        # チャットタブで保存したときにしか作られない。ここで諦めると、設定済みの persona
        # にしか相談が届かず、取り込んだ人形は永久に眠ったままになる。既定値で回す。
        from nous.domain.config.chat_config import ChatConfigFileRepository

        config = ChatConfigFileRepository(get_settings().data_root).get(str(job["owner_id"]))
    else:
        config = ctx.config
    # 継続行の turn は返信を送らない（送ると依頼元と返答者が互いを起こし続ける）。
    handler = _absorb_continuation if row["kind"] == FOLLOWUP_KIND else _answer_consult
    result = run_tick(handler(service, ctx, row, config))
    if result.get("action") in ("busy", "reply_failed"):
        # 一過性。ack していないので次の巡回で起き直せる。ここで DONE に閉じると
        # job_id に日付が無いので `INSERT OR IGNORE` が既存行に当たり、その相談は
        # 二度と起こされなくなる。`QuietHoursError` は run_cycle の静穏扱いに乗る口で、
        # `_defer`（翌日 00:05）ではなく `_period_of(kind)` ぶん先（inbox は既定 60 秒）
        # に戻して再試行する。
        raise QuietHoursError(f"{result['action']}: retry next cycle")
    return result


def _drain_inbox(ledger: OrchestratorLedger) -> int:
    """Inbox の巡回（S6-3）。期限切れの確定・継続行の積み増し・起床ジョブ。

    - TTL を過ぎた consult を ``expired`` で確定する。依頼元は返答を待たずに
      進む設計なので、ここが遅れてもターンは止まらない（止まるのは「未回答の
      まま放置」だけ）。落とさないと、相手が永久に寝ていた場合に限って
      依頼元のキューが膨らみ続ける。
    - 返答が揃った相関は継続行として依頼元へ1回だけ積む。返信(reply)を起床対象に
      すると、依頼元が起きてまた返信する自動返信ループになる。
    - 未処理の起床材料（consult / chat / 継続行）は ``kind="inbox"`` のジョブとして
      積む（宛先の本人が起きる）。``activity`` を流用してはいけない:
      ``recur("activity")`` に引かれて毎周期再武装し、1件が丸一日ぶん起床と
      予算を焼く。``recur`` を張らない kind は、1回走ったら JOB_DONE で閉じる。
    """
    from nous.domain.shared.time_utils import get_now
    from nous.services.inbox import InboxService

    logger = get_logger("scheduler")
    service = InboxService(ledger)
    for message_id in service.expire():
        logger.info("inbox: consult expired (%s)", message_id)
    for message_id in service.queue_continuations():
        logger.info("inbox: continuation queued (%s)", message_id)
    added = 0
    for row in service.pending_wakeups(limit=_INBOX_DRAIN_LIMIT):
        ledger.add_job(
            f"inbox:{row['recipient_id']}:{row['message_id']}",
            "inbox",
            str(row["recipient_id"]),
            next_run_at=get_now(),
        )
        added += 1
    return added


def _run_dev_job(job: dict) -> dict:
    """開発ワーカー（S6-4）。1サイクル1依頼、タスク完了で1回だけ承認を積む。

    ``recur`` を張らない。依頼は ``start_task`` が ``kind="dev"`` のジョブを
    積むので、1件について1回走って閉じれば足りる（activity を流用すると
    同じ依頼で毎周期 worktree を作り直す）。
    """
    from nous.application.workers.scheduler_worker import QuietHoursError
    from nous.services.dev_worker import WorkerBusy, run_worker

    try:
        return run_worker(job)
    except WorkerBusy as exc:
        # 同時1（計画書 12.5.3）。**正常結果として返してはいけない**。
        # 返すと run_cycle が「成功」と見て record_usage の末に JOB_DONE で
        # 閉じ、依頼が黙って消える（人間は走ったと思ったまま待ち続ける）。
        # QuietHoursError は「失敗ではなく後回し」の既存の口で、PENDING のまま
        # 次の巡回へ再武装する。lease が明ければそこ走る。
        logger = get_logger("scheduler")
        logger.info("dev worker busy: %s", exc)
        raise QuietHoursError(f"worker busy: {exc}") from exc


def _wire_inbox_jobs(scheduler: SchedulerWorker) -> None:
    """inbox の配線（種別ハンドラと巡回フック）。``start()`` は呼ばない。

    切り出してあるのはテストのため。``_start_scheduler`` の中に埋めると、配線が
    切れても ``_drain_inbox`` / ``_run_inbox_job`` を直接呼ぶテストは緑のままになる。
    テストはこの関数で配線した scheduler の ``run_cycle`` で第二ターンまで回す。
    """
    # inbox は recur を張らない（1件1回で閉じる）。
    scheduler.on("inbox", lambda job: _run_inbox_job(job, scheduler.ledger))
    # 巡回ごとに期限切れの確定・継続行の積み増し・起床ジョブの追加を行う。
    scheduler.on_cycle(lambda: _drain_inbox(scheduler.ledger))


def _start_scheduler(settings, activity_worker) -> None:
    """Scheduler を起動する（``workers.scheduler_enabled=true`` のときだけ呼ばれる）。

    ここが唯一の時計になる。
    - ``activity`` … 指定間隔で起こし、作業は ActivityWorker にやらせる（判断は本人）。
    - ``proactive`` / ``prospective`` … 既存 worker が自分で回しているので
      ``set_external_owner`` で「触るな」と宣言する。ここを宣言しないと二重に走る。

    ``scheduler_enabled`` と ``recur`` の周期は**起動時に1回だけ**読む（hot reload は
    効かない）。``/api/orchestrator/tick`` は毎リクエスト読むので非対称だが、
    止める側に倒れるので安全側。切り替えはコンテナ再起動で行う。
    """
    from datetime import timedelta

    from nous.application.chat.pi_rpc_bridge import run_tick
    from nous.application.use_cases import AppContextRegistry
    from nous.application.workers.scheduler_worker import (
        SchedulerWorker,
        register_scheduler_jobs,
        restrict_wakeup_owners,
    )
    from nous.domain.shared.time_utils import get_now

    logger = get_logger("scheduler")
    # 周期は ActivityWorker の内部ゲート（activity_interval_seconds）に合わせる。
    # scheduler_interval_seconds（60秒）で起こすと、内部ゲートで即 return None になり
    # 起床予算24/日を最初の24分で焼き切る（全部が無駄起床になる）。
    lead = min(settings.workers.scheduler_interval_seconds, settings.workers.activity_interval_seconds)
    scheduler = SchedulerWorker(
        daily_tokens=settings.workers.scheduler_daily_tokens,
        daily_wakeups=settings.workers.scheduler_daily_wakeups,
    )

    # 既存 worker の担当。Scheduler は予算台帳だけを持ち、実行はしない。
    scheduler.set_external_owner("proactive", "ProactiveWorker")
    scheduler.set_external_owner("prospective", "ProspectiveWorker")
    # 起床対象の allow-list。空なら全員。claim 前に効くので、登録前から台帳に
    # 残っている対象外ジョブも予算を焼かず、再武装もしない。
    wake_allow = set(settings.workers.wakeup_personas)
    scheduler.set_owner_policy(lambda owner: not wake_allow or owner in wake_allow)

    def _run_activity(job: dict) -> dict:
        """1 体分の自発活動。ActivityWorker の判断と実行をそのまま使う。

        allow-list は登録時だけでなく実行時にも見る。登録より前に積まれた
        ``activity:<対象外>:<date>`` が台帳に残っていると、絞り込みを後から
        入れてもそいつは既定通り起こされる（register は INSERT OR IGNORE）。
        """
        owner = str(job["owner_id"])
        if not restrict_wakeup_owners([owner], settings.workers.wakeup_personas):
            return {"action": "skipped", "reason": "not_in_wakeup_personas", "owner": owner}
        ctx = AppContextRegistry.get(owner)
        result = run_tick(activity_worker.run_persona(ctx))
        return result or {"action": "idle"}

    def _register_all() -> int:
        """ディスク上の全 persona にジョブを積む。無ければ積まない（既存は skip）。

        ``personas()``（生成済みのみ）は使わない。遅延生成なので起動直後は空で、
        誰かが HTTP でその persona に触るまで永久に起きない（kanban #85 と同じ罠）。
        """
        return register_scheduler_jobs(
            scheduler.ledger,
            restrict_wakeup_owners(AppContextRegistry.all_personas(), settings.workers.wakeup_personas),
            get_now(),
            kind="activity",
        )

    scheduler.on("activity", _run_activity)
    scheduler.recur("activity", timedelta(seconds=lead))
    # inbox は recur を張らない（1件1回で閉じる）。配線は _wire_inbox_jobs に切り出す。
    _wire_inbox_jobs(scheduler)
    # dev も recur を張らない（1件1回）。
    scheduler.on("dev", _run_dev_job)

    # 承認の期限切れ（既定 120 秒）は誰も見ていないと溜まる。
    def _expire_approvals() -> int:
        from nous.services.approvals import ApprovalService

        return len(ApprovalService(scheduler.ledger).expire())

    scheduler.on_cycle(_register_all)
    scheduler.on_cycle(_expire_approvals)

    try:
        added = _register_all()
    except Exception:  # 起動直後で persona_dir が読めなくても fatal にしない
        logger.warning("Scheduler: persona list unavailable at startup")
        added = 0
    logger.info(
        "Scheduler started (interval=%ss, jobs=%s, owners=%s, daily_tokens=%s, daily_wakeups=%s)",
        lead,
        added,
        sorted(wake_allow),
        settings.workers.scheduler_daily_tokens,
        settings.workers.scheduler_daily_wakeups,
    )
    if wake_allow:
        # typo や全件除外で「誰も起きない Scheduler」を黙って回さない。
        on_disk = set(AppContextRegistry.all_personas())
        missing = sorted(wake_allow - on_disk)
        if missing:
            logger.warning("Scheduler: wakeup_personas has no persona on disk: %s", missing)
        if not (wake_allow & on_disk):
            logger.warning("Scheduler: wakeup_personas=%s matches nothing — nothing will wake up", sorted(wake_allow))
    scheduler.start()
    _workers.append(scheduler)


def create_app() -> MemoryFastMCP:
    """Create and configure the MCPServer application."""
    # get_settings()（シングルトン）を使う: RuntimeConfigManager の setattr が
    # AppContextRegistry 配下の全 ctx.settings に届く同一インスタンスを保証する
    # （oracle PLAN 審査 #1 — 従来は Settings() の別インスタンスを ctx に渡しており
    # ホットリロードが RCM 内部で完結して ctx に届いていなかった）。
    from nous.config.runtime_config import RuntimeConfigManager

    settings = get_settings()
    setup_logging(settings.log_level)
    logger = get_logger("main")

    # 起動時に overrides を Settings へ適用する（再起動後も非 hot 変更が効く保証 — 審査 #1）。
    RuntimeConfigManager().apply_overrides_to_settings()

    logger.info("Starting Nous v%s on %s:%s", __version__, settings.server.host, settings.server.port)

    # 公開運用の危険な組み合わせは起動時に 1 度だけ警告する（既定の dev 構成は許容）。
    from nous.config.security_diagnostics import diagnose_security

    for warning in diagnose_security(settings):
        logger.warning("security[%s]: %s %s", warning.code, warning.message, warning.hint)

    AppContextRegistry.configure(settings)

    # ディレクトリ構造を確保
    settings.ensure_directories()

    # Seed default skills if directory is empty (Docker volume mount may have hidden bundled skills)
    try:
        _default_skills = Path("/opt/nous/default-skills")
        _skills_path = Path(settings.skills_dir)
        if _default_skills.exists() and _default_skills.is_dir():
            _has_skills = (
                any(
                    (_skills_path / d / "SKILL.md").exists()
                    for d in os.listdir(str(_skills_path))
                    if (_skills_path / d).is_dir()
                )
                if _skills_path.exists()
                else False
            )
            if not _has_skills:
                import shutil

                for item in _default_skills.iterdir():
                    dest = _skills_path / item.name
                    if item.is_dir() and not dest.exists():
                        shutil.copytree(str(item), str(dest))
                    elif item.is_file() and not dest.exists():
                        shutil.copy2(str(item), str(dest))
                logger.info("Seeded default skills from %s", str(_default_skills))
    except Exception:
        logger.debug("Skill seeding skipped", exc_info=True)

    # HF_HOME is already set at module level — no need to set again

    # version=__version__ so MCP clients see which build they are talking to in
    # the initialize handshake (the SDK default is an empty string).
    mcp = MemoryFastMCP("Nous", version=__version__)

    # Auto-import on startup
    if settings.import_dir:
        try:
            from nous.application.memory.auto_import import run_auto_import

            results = run_auto_import(settings)
            if results:
                for persona, counts in results.items():
                    logger.info("Auto-imported persona '%s': %s", persona, counts)
        except Exception:
            logger.exception("Auto-import failed")

    register_tools(mcp)
    register_http_routes(mcp)

    # Mount static files for dashboard CSS/JS
    _mount_static_files(mcp)

    # Health check endpoint (docker-compose healthcheck)
    @mcp.custom_route("/health", methods=["GET", "HEAD"])
    async def health(request: Request):  # noqa: F811
        import json as _json

        from starlette.responses import Response

        status: dict[str, Any] = {"status": "healthy", "services": {}}

        # Check Qdrant
        try:
            from qdrant_client import QdrantClient

            client = QdrantClient(url=settings.qdrant.url, api_key=settings.qdrant.api_key)
            try:
                client.get_collections()
            finally:
                client.close()
            status["services"]["qdrant"] = "ok"
        except Exception as e:
            status["services"]["qdrant"] = f"error: {e}"
            status["status"] = "degraded"

        return Response(
            _json.dumps(status, ensure_ascii=False),
            media_type="application/json",
            status_code=200 if status["status"] == "healthy" else 503,
        )

    # Start background workers (references kept for graceful shutdown in main())
    from nous.application.workers.activity_worker import ActivityWorker
    from nous.application.workers.proactive_worker import ProactiveWorker
    from nous.application.workers.prospective_worker import ProspectiveWorker
    from nous.application.workers.wiki_worker import WikiWorker

    # 先見的記憶（audit M2）。期限の近い約束を 1 時間ごとに照合して監査ログに残す。
    # 注入は get_context がライブで行う（ここでは何も書き込まない）。
    prospective_worker = ProspectiveWorker()
    prospective_worker.start()
    _workers.append(prospective_worker)

    # 自発発言（kanban #44）。idle な persona に自分から 1〜2 文を push する。
    # 既定無効: session_config.autonomy_enabled=true で有効化。
    proactive_worker = ProactiveWorker()
    proactive_worker.start()
    _workers.append(proactive_worker)

    # 自発活動（kanban #47）。idle な persona に自分で選んだ行動を 1 tick 1 つ実行させる。
    # 既定無効: session_config.autonomy_enabled=true で有効化。
    #
    # Scheduler（#188）が有効なときは、この worker は**自前の時計を持たない**。
    # 時計が2つあると「どちらが起きたか」が分からず、上限も二重に効く。
    # ActivityWorker は「起こされたら何をするか」だけを担当し、いつ起こすかは Scheduler が決める。
    activity_worker = ActivityWorker()
    if not settings.workers.scheduler_enabled:
        activity_worker.start()
    _workers.append(activity_worker)

    # 自律起床と予算上限（kanban #188、計画書 フェーズ3）。既定は無効。
    # 有効にすると ActivityWorker の時計を止め、ここが唯一の時計になる（二重起動しない）。
    if settings.workers.scheduler_enabled:
        _start_scheduler(settings, activity_worker)

    # ドリーミング（wiki 編纂）。既定無効: NOUS_WIKI__ENABLED=true で有効化。
    # start() 自体は enabled を見ない（compose で env を渡し忘れると「started」だけ出て
    # 毎回無言で早期 return する状態になる）ので、ここで警告する。
    wiki_worker = WikiWorker(settings)
    if not settings.wiki.enabled:
        logger.warning("WikiWorker is disabled (NOUS_WIKI__ENABLED is not true): wiki will not be compiled")
    wiki_worker.start()
    _workers.append(wiki_worker)

    return mcp


# Module-level registry of background workers created by create_app().
# main() drains these on shutdown (stop → join → close_all_async).
_workers: list = []

mcp = create_app()

# Hot-reload callbacks for embedding/reranker/qdrant (idempotent).
from nous.config.runtime_config import RuntimeConfigManager, register_model_reload_callbacks  # noqa: E402

register_model_reload_callbacks(RuntimeConfigManager())


def _shutdown() -> None:
    """Graceful shutdown: stop workers → join → close async resources.

    Order matters (#081): workers must be fully stopped before closing
    Qdrant/SQLite connections they may still be using.
    Each step is exception-isolated so one failure cannot skip the rest.
    """
    from nous.application.use_cases import AppContextRegistry
    from nous.infrastructure.logging.structured import get_logger

    logger = get_logger("main")

    try:
        for worker in _workers:
            worker.stop(timeout=5)
    except Exception:
        logger.exception("Shutdown: worker stop failed")
    finally:
        _workers.clear()

    try:
        asyncio.run(AppContextRegistry.close_all_async())
    except Exception:
        logger.exception("Shutdown: close_all_async failed")

    # pi RPC の子プロセスを畳む。呼ばれていなかったため停止後も残っていた。
    try:
        from nous.application.chat.pi_rpc_bridge import shutdown_bridge

        asyncio.run(shutdown_bridge())
    except Exception:
        logger.exception("Shutdown: pi rpc bridge shutdown failed")


def _bind_session_loop() -> None:
    """SessionManager にサーバーのイベントループを教える (kanban #86)。

    ワーカースレッドから自発発言を履歴に書くとき、窓が握る sqlite 接続は
    生成スレッドに縛られる。追記をこのループへマーシャルさせるために束縛する。
    """
    from nous.application.chat.service import get_session_manager

    try:
        get_session_manager().bind_loop(asyncio.get_running_loop())
    except Exception:
        get_logger("main").exception("bind_session_loop failed")


async def _serve(server: Any) -> None:
    """サーバーを回す前に SessionManager へループを束縛する。"""
    _bind_session_loop()
    await server.serve()


def main() -> None:
    """Run the Nous server."""
    import uvicorn

    settings = get_settings()
    app = mcp.streamable_http_app(json_response=True, stateless_http=True)
    server = uvicorn.Server(uvicorn.Config(app, host=settings.server.host, port=settings.server.port))
    try:
        asyncio.run(_serve(server))
    finally:
        _shutdown()


if __name__ == "__main__":
    main()
