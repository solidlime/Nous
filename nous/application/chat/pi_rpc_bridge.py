"""Pi RPC ブリッジ — `pi --mode rpc` を子プロセスで起こし、SSE イベントに変換する。

設計の根拠は計画書 17 章「RPC ブリッジの実機検証」と「拡張UIの扱い」。
実測で確認した事実だけを前提にしている:

- `{"id","type":"prompt","message":…}` を stdin に書くと `message_update` の
  `assistantMessageEvent.text_delta` がトークン差分で流れる(19/21件)。
- `agent_settled` でターン終端が取れる。
- **stdin を閉じると Pi は exit 0 で自分から落ちる**。だから生死は stdout EOF で判定する。
- `extension_ui_request` には応答不要(`setStatus`/`setWidget`/`notify`)と
  **応答必須**(`select`/`confirm`/`input`/`editor`)がある。応答しないとターンが止まる。
  実測では `ask_user_question` で `timeout=None`、30秒放置しても `agent_settled` が来なかった。

不変条件:
- 例外を外へ投げない。失敗は ErrorSSE にしてターンを終わらせる(止まったままにしない)。
- ダイアログは必ず解決する。応答・timeout・abort のどれかで必ず返す。
- 子プロセスは必ず回収する。残すと孤児になる(計画書 14.8)。
- **橋はイベントループごとに 1 つ**。サーバーのループと、ワーカーの
  1 ティック（`asyncio.run` ごとに新しいループ）は別の橋を持つ。
  サブプロセスのパイプと Future は起こしたループに縛られるので、
  跨いで使うと reader が `got Future attached to a different loop` で死ぬ。
"""

from __future__ import annotations

import asyncio
import contextlib
import inspect
import json
import os
import signal
import threading
import uuid
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from nous.infrastructure.logging.structured import get_logger

if TYPE_CHECKING:
    from collections.abc import Callable, Coroutine

logger = get_logger(__name__)

# 内部ターン（worker の判断プロンプト）を pi へ渡すときの印（kanban #252）。
# 拡張 nous-events.ts がこの行を見て turn.completed に internal: true を載せ、
# プロンプト本文からは取り除く（モデルには見せない）。サーバと拡張で同じ文字列を持つ。
INTERNAL_TURN_MARK = "[nous:internal-turn]"

# 応答必須のダイアログ method。これ以外は投げっぱなしとして扱う。
DIALOG_METHODS = frozenset({"select", "confirm", "input", "editor"})
# 応答不要と実測で確認した method(それ以外も「応答不要」として扱うが、
# 未知の method が来たらログに残す。無言で捨てない)。
FIRE_AND_FORGET_METHODS = frozenset({"setStatus", "setWidget", "notify"})

DEFAULT_DIALOG_TIMEOUT = 120.0
DEFAULT_TURN_TIMEOUT = 600.0
# 子プロセスの 1 行上限。64KiB 既定だと大きい JSONL 行で reader が落ちる(実測)。
SUBPROCESS_LINE_LIMIT = 16 * 1024 * 1024
# ペルソナ別エージェントディレクトリで共有するもの(計画書 17.7)。
# extensions はディレクトリごと辿らせる。nous.json(ペルソナと鍵)もここ。
SHARED_AGENT_FILES = ("settings.json", "models.json", "auth.json", "nous.json", "extensions")
# agent.yaml の system_prompt を Pi へ渡す唯一の口。Pi は agentDir 直下の
# SYSTEM.md(置換) と APPEND_SYSTEM.md(追記) を読む。置換すると道具・規律の
# 既定文言まで消えるので追記側を使い、人格と共通土台を同居させる(計画書 3 章)。
PERSONA_PROMPT_FILE = "APPEND_SYSTEM.md"
# イメージに焼いたグローバル拡張の置き場(Dockerfile の COPY 先)。
# agent_dir がホストマウント(NOUS_PI_AGENT_DIR=/data/pi/agent)だとイメージ側の
# /home/nous/.pi/agent は見えないので、起動時にここから種を蒐く。
SEED_AGENT_DIR = os.environ.get("NOUS_PI_SEED_AGENT_DIR") or "/home/nous/.pi/agent"


class SessionNotRunningError(RuntimeError):
    """割込み先のセッションが無い(または既に落ちている)。呼び出し側は 409 に写す。"""

    def __init__(self, persona: str) -> None:
        super().__init__(f"pi rpc session is not running: {persona}")
        self.persona = persona


class DialogResponse:
    """ダイアログへの応答。"""

    __slots__ = ("value", "confirmed", "cancelled")

    def __init__(
        self,
        value: Any = None,
        confirmed: bool = False,
        cancelled: bool = False,
    ) -> None:
        self.value = value
        self.confirmed = confirmed
        self.cancelled = cancelled

    def to_payload(self, req_id: str, method: str) -> dict[str, Any]:
        """`extension_ui_response` のペイロードを組み立てる。

        `confirm` だけは `confirmed` を返す。実装がそう解釈するためで、
        `cancelled` を返すと「いいえ」と区別できない(計画書 19 章)。
        """
        if method == "confirm":
            return {"type": "extension_ui_response", "id": req_id, "confirmed": bool(self.confirmed)}
        if self.cancelled:
            return {"type": "extension_ui_response", "id": req_id, "cancelled": True}
        return {"type": "extension_ui_response", "id": req_id, "value": self.value}

    @classmethod
    def cancel(cls) -> DialogResponse:
        return cls(cancelled=True)


@dataclass
class PiRpcConfig:
    """ブリッジの設定。値は環境変数から注入する(コードに埋めない)。"""

    command: tuple[str, ...] = ("pi", "--mode", "rpc", "--print")
    agent_dir: str | None = None
    cwd: str | None = None
    dialog_timeout: float = DEFAULT_DIALOG_TIMEOUT
    turn_timeout: float = DEFAULT_TURN_TIMEOUT
    # ダイアログの既定挙動。wait なら人間の応答を待つ。cancel なら即取消。
    dialog_default: str = "wait"
    # 子プロセスへ上書きする環境（降下時の HOME / agentDir など）。
    env_extra: dict[str, str] = field(default_factory=dict)
    # 起動 argv を包む（権限降下の `setpriv ...` を差し込むため）。
    wrap_argv: Callable[[tuple[str, ...]], tuple[str, ...]] | None = None

    @classmethod
    def from_env(cls) -> PiRpcConfig:
        raw = os.environ.get("NOUS_PI_RPC_COMMAND")
        command = tuple(raw.split()) if raw else ("pi", "--mode", "rpc", "--print")
        return cls(
            command=command,
            agent_dir=os.environ.get("NOUS_PI_AGENT_DIR"),
            cwd=os.environ.get("NOUS_PI_CWD"),
            dialog_timeout=_float_env("NOUS_PI_DIALOG_TIMEOUT", DEFAULT_DIALOG_TIMEOUT),
            turn_timeout=_float_env("NOUS_PI_TURN_TIMEOUT", DEFAULT_TURN_TIMEOUT),
            dialog_default=os.environ.get("NOUS_PI_DIALOG_DEFAULT", "wait"),
        )


def _float_env(name: str, default: float) -> float:
    try:
        return float(os.environ[name])
    except (KeyError, TypeError, ValueError):
        return default


def _plugin_api_key() -> str:
    """子プロセスへ渡す plugin API キー。未設定・読めないときは空(送信を止めるだけ)。

    **ゲートと同じ対象を読む**: ingest の検証は ``ctx.settings.plugin.api_key``
    (``events.py``) で行い、``plugin.api_key`` は ``hot_reload: False`` のため
    WebUI の変更は override に保存されるだけで Settings には再起動まで届かない。
    RCM を読むと「ブリッジは新鍵、ゲートは旧鍵」の窓ができ、ingest が無言で 401 になる。
    起動時の ``apply_overrides_to_settings()`` が override を Settings に焼いているので
    ``get_settings()`` が正しい。
    """
    try:
        from nous.config.settings import get_settings

        return (get_settings().plugin.api_key or "").strip()
    except Exception:
        logger.warning("plugin api key unavailable, pi ingest disabled", exc_info=True)
        return ""


def _as_limit(raw: object) -> int:
    """設定値を回数の上限として読む。0 は無制限。

    設定は JSON 由来なので int 以外も来る。旧経路と同じく黙って既定（無制限）へ
    落とす（`inference.py:102` の `_rounds_raw` と同じ扱い）。bool は int の
    派生なので明示的に外す（True が「1 回」になるのを避ける）。
    """
    if isinstance(raw, int) and not isinstance(raw, bool) and raw > 0:
        return raw
    return 0


class _ToolBudget:
    """ターン内の道具呼び出し数とラウンド数を数える。

    Pi にはツール回数の上限が無い（`pi --help` に該当フラグが無く、dist にも
    `maxToolCalls`/`maxSteps` が無いことを確認済み）。数えないと、失敗する
    同じ道具を延々と回して費用だけが積まれる。

    旧経路は2つ持っていた（`inference.py:218` の呼び出し数と `:102` のラウンド数）。
    呼び出し数だけでは足りない: 1 ラウンドに 1 回ずつ呼ぶモデルは呼び出し上限まで
    回り続け、モデル呼び出しの費用がそのまま積み上がる。
    """

    __slots__ = ("max", "count", "max_rounds", "rounds")

    def __init__(self, max_calls: object = 0, max_rounds: object = 0) -> None:
        self.max = _as_limit(max_calls)
        self.count = 0
        self.max_rounds = _as_limit(max_rounds)
        self.rounds = 0

    def exceeded(self) -> bool:
        """1 回数えてから呼び出し上限を超えたかを返す（上限 0 は無制限）。"""
        self.count += 1
        return self.max > 0 and self.count > self.max

    def round_exceeded(self) -> bool:
        """1 ラウンド数えてからラウンド上限を超えたかを返す（上限 0 は無制限）。"""
        self.rounds += 1
        return self.max_rounds > 0 and self.rounds > self.max_rounds


def _tool_result_payload(evt: dict[str, Any], max_chars: int = 0) -> object:
    """`tool_execution_end` を画面が読める形にする。

    旧経路の `tool_result` は `{"error": ...}` があれば失敗として赤くする
    (`dev.js` の `card.settle(ok, result)`)。Pi は成否を `isError` で持つので、
    失敗のときだけ `error` を立てる。本文は `content` の text を連結する。

    ``max_chars`` > 0 なら**ここで切る**。切らないと、大きな `bash` の出力が
    そのまま `segments` に保存され、再読込のたびに全量が返る（旧経路は
    `inference.py:503` で送出前に切っていた。Pi 経路にだけ無かった）。
    """
    result = evt.get("result") or {}
    content = result.get("content") if isinstance(result, dict) else None
    text = ""
    if isinstance(content, list):
        text = "\n".join(str(b.get("text") or "") for b in content if isinstance(b, dict))
    if max_chars > 0 and len(text) > max_chars:
        remaining = len(text) - max_chars
        text = text[:max_chars] + f"... [truncated: {remaining} chars remaining]"
    if evt.get("isError"):
        return {"error": text or "ツールが失敗しました"}
    return {"content": text}


def _usage_from_pi(raw: object) -> dict[str, Any] | None:
    """Pi の usage を旧経路と同じキーに写像する。

    Pi は `{input, output, totalTokens, cost: {total}}` を出す(実測)。旧経路は
    `prompt_tokens` / `completion_tokens` / `total_tokens` / `cost_usd`。
    `cost.total` は**既に USD** なので単価計算をしない。Pi 側の値引きがあると
    `estimate_cost` の概算とズレるため、実額を優先する。
    """
    if not isinstance(raw, dict) or not raw:
        return None

    def _int(value: object) -> int:
        if isinstance(value, bool) or not isinstance(value, (int, float, str)):
            return 0
        try:
            return int(value)
        except (TypeError, ValueError):
            return 0

    prompt = _int(raw.get("input"))
    completion = _int(raw.get("output"))
    total = _int(raw.get("totalTokens")) or prompt + completion
    if not (prompt or completion or total):
        return None
    usage: dict[str, Any] = {
        "prompt_tokens": prompt,
        "completion_tokens": completion,
        "total_tokens": total,
    }

    def _pick(*keys: str) -> int:
        for key in keys:
            if raw.get(key) is not None:
                return _int(raw.get(key))
        return 0

    cache_read = _pick("cacheRead", "cache_read", "cache_read_tokens")
    if cache_read > 0:
        usage["cache_read_tokens"] = cache_read
    cache_write = _pick("cacheWrite", "cache_write", "cache_write_tokens")
    if cache_write > 0:
        usage["cache_write_tokens"] = cache_write
    cost = raw.get("cost")
    if isinstance(cost, dict):
        total_cost = cost.get("total")
        if isinstance(total_cost, (int, float)) and total_cost > 0:
            usage["cost_usd"] = round(float(total_cost), 6)
    return usage


def _general_api_key() -> str:
    """子プロセスへ渡す general.api_key。空 = dev pass-through(認証なし)。

    ``PersonaMiddleware._resolve_api_key(None)`` と同じ経路(RCM: override > env >
    Settings)。こちらは ``hot_reload: True`` なので、回転が middleware に効くのと
    同じタイミングで子へ渡す必要がある(継承させると旧値を送り続ける)。
    """
    try:
        from nous.config.runtime_config import RuntimeConfigManager

        value, _source = RuntimeConfigManager().get_effective_value("general", "api_key")
        return str(value or "").strip()
    except Exception:
        logger.warning("general api key unavailable, pi auth disabled", exc_info=True)
        return ""


def _self_base_url() -> str:
    """子プロセスから見たこのサーバの origin。拡張の ingest 先に使う。

    渡さないと拡張は `DEFAULT_ENDPOINT`（`http://nas:26262/api/events/ingest`）へ
    送る。あれは本番ホスト名なので、テスト用の別ポートで立てたサーバでも
    **本番の記憶に書く**（`nas` は多くの環境で解決できてしまうので無言で通る）。
    記憶がどの DB に入るかは環境ごとに閉じていなければならない。

    loopback に固定する: 子プロセスは同じホストで動くので、外向けの
    ホスト名（0.0.0.0 やコンテナ名）を組み立てる必要がない。
    """
    try:
        from nous.config.settings import get_settings

        port = int(get_settings().server.port)
    except Exception:
        logger.warning("server port unavailable, pi ingest falls back to the extension default", exc_info=True)
        return ""
    return f"http://127.0.0.1:{port}"


@dataclass
class _Session:
    """1 プロセス分の状態。"""

    proc: asyncio.subprocess.Process
    stderr_task: asyncio.Task | None = None
    reader_task: asyncio.Task | None = None
    # 保留ダイアログ: req_id -> Future[DialogResponse]
    dialogs: dict[str, asyncio.Future] = field(default_factory=dict)
    settled: asyncio.Event = field(default_factory=asyncio.Event)
    exited: bool = False


class PiRpcBridge:
    """1 ループ分の Pi RPC クライアント。

    会話の 1 ターンを `stream_turn()` で回し、SSE 文字列を yield する。
    ペルソナごとに子プロセスを 1 つ保つ（同じループの中では使い回す）。
    """

    def __init__(self, config: PiRpcConfig | None = None) -> None:
        self._config = config or PiRpcConfig.from_env()
        self._sessions: dict[str, _Session] = {}
        self._lock = asyncio.Lock()
        # 空鍵の警告はプロセスで 1 回だけ（ペルソナごとに繰り返さない）。
        self._warned_no_plugin_key = False

    # ── ダイアログ応答(WebUI から呼ばれる) ────────────────────────

    @property
    def dialog_timeout(self) -> float:
        """UI 側のダイアログ watchdog に渡す待ち時間。"""
        return self._config.dialog_timeout

    async def submit_dialog(self, persona: str, req_id: str, response: DialogResponse) -> bool:
        """WebUI からの応答で保留中の Future を解決する。

        宛先のプロセスが無い・落ちている・該当が無い・解決済みなら False。
        """
        sess = self._sessions.get(persona)
        if sess is None or sess.exited:
            return False
        fut = sess.dialogs.get(req_id)
        if fut is None or fut.done():
            return False
        fut.set_result(response)
        return True

    def is_dialog_pending(self, persona: str, req_id: str) -> bool:
        """まだ答えていないダイアログか（SSE リプレイの選別用）。

        回答済み・タイムアウト済みの ``dialog_request`` を再生すると、
        再読込のたびに「応答待ち」が積まれて解決不能な幽霊になる。
        """
        sess = self._sessions.get(persona)
        if sess is None or sess.exited or not req_id:
            return False
        fut = sess.dialogs.get(req_id)
        return fut is not None and not fut.done()

    # ── 割込み(steer / follow_up) ───────────────────────────────

    async def steer(self, persona: str, message: str) -> dict[str, Any]:
        """起動中のターンへ割込みメッセージを注入する(計画書 251-257)。

        Pi の応答は待たない。steer は「応答を待たない非同期」な割込みで、
        disposition を取れても WebUI の価値は増えない一方、Pi が無応答だと
        POST が 2 秒吊れる。よって ``{"queued": True}`` を即返す。
        セッションが無ければ spawn せず SessionNotRunningError(勝手に起こさない)。
        """
        return await self._interrupt(persona, message, "steer")

    async def follow_up(self, persona: str, message: str) -> dict[str, Any]:
        """セッションへ follow-up メッセージを注入する(憑依の注入口)。

        憑依の状態機械(誰が誰を憑依中か・二重憑依の拒否)は未実装(S6-3/S6-4)。
        """
        return await self._interrupt(persona, message, "follow_up")

    async def _interrupt(self, persona: str, message: str, command: str) -> dict[str, Any]:
        sess = self._sessions.get(persona)
        if sess is None or sess.exited:
            raise SessionNotRunningError(persona)
        await self._write(sess, {"id": uuid.uuid4().hex, "type": command, "message": message})
        return {"queued": True}

    # ── プロセス管理 ────────────────────────────────────────────────

    def _child_env(self, persona: str) -> dict[str, str]:
        """子プロセスの環境。1ペルソナ1プロセスなので env で分離できる(14.1)。"""
        env = dict(os.environ)
        env["NOUS_PERSONA"] = persona
        # 拡張の ingest / MCP / 検索は API キーで守られている。nous.json に鍵を置くと
        # 配布物に secret が焼き付くので、サーバが知っている鍵をプロセス env で渡す(G6②)。
        #
        # plugin 鍵(events.py のゲート)と general 鍵(PersonaMiddleware)は別物で、
        # general は hot_reload=True なので WebUI の回転が即座に strict 化する。
        # 親の env を継承させると回転後/空鍵時に古い値を送り続けるので、**無条件で上書き**
        # する(空なら空文字 = 拡張側が Authorization を付けない)。
        env["NOUS_PLUGIN__API_KEY"] = _plugin_api_key()
        env["NOUS_API_KEY"] = _general_api_key()
        # 拡張の ingest 先を「このサーバ」に固定する。未設定なら拡張の既定
        # (本番ホスト名)へ行き、テストスタックの会話が本番の記憶に混ざる。
        base = _self_base_url()
        if base:
            env["NOUS_HOOK_URL"] = f"{base}/api/events/ingest"
            env["NOUS_BASE_URL"] = base
        if not env["NOUS_PLUGIN__API_KEY"] and not self._warned_no_plugin_key:
            # 空のまま spawn すると拡張は ingest を無言で止める(stderr 1行は DEBUG 止まり)。
            # 運用で見えるように 1 回だけ INFO で残す(合法な構成: plugin 無効の開発機)。
            self._warned_no_plugin_key = True
            logger.info(
                "plugin.api_key 未設定: pi 子プロセスの ingest とイベント記録は無効(plugin.enabled/api_key を設定して再起動)"
            )
        if self._config.agent_dir:
            per_persona = self._persona_agent_dir(persona)
            env["PI_CODING_AGENT_DIR"] = per_persona
            self._sync_persona_prompt(persona, per_persona)
        # 降下時の HOME / agentDir。最後に上書きする（上の計算より強い）。
        env.update(self._config.env_extra)
        return env

    def _agent_definition(self, persona: str):
        """agent.yaml を読む。data_root はチャット設定と同じ解決(設定ファイルのパス)。

        agentDir から逆算しない——デプロイでは agentDir=`/data/pi/agent`、
        data_root=`/data` で兄弟ではない(実測)。
        """
        try:
            from nous.config.settings import get_settings
            from nous.domain.config.agent_yaml import load_agent_yaml

            return load_agent_yaml(get_settings().data_root, persona)
        except Exception:
            logger.warning("agent.yaml lookup failed persona=%s", persona, exc_info=True)
            return None

    def _sync_persona_prompt(self, persona: str, per_persona: str) -> None:
        """agent.yaml の system_prompt を APPEND_SYSTEM.md へ写す(agent.yaml が正本)。

        プロンプトはターンではなくプロセス起動時にしか効かないので、YAML を編集して
        再起動すると反映される(カード #186 の完了条件)。置換の SYSTEM.md ではなく追記の
        APPEND_SYSTEM.md を使う: 置換すると Pi の道具・規律の既定文言まで消える。
        YAML が空ならファイルを作らない(素の Pi として動く)。失敗は spawn を殺さない。

        ペルソナ文のあとに `prompt_blocks` の静的 2 ブロック(優先順位・キャラ厳守)を
        続ける(#228)。旧 `PromptBuildStep` はこれらを system プロンプトに積んでいたが、
        Pi 経路は `PromptBuildStep` を通らないため、本番では一度も適用されていなかった。
        """
        agent = self._agent_definition(persona)
        if agent is None or not agent.system_prompt.strip():
            return
        from nous.application.chat.prompt_blocks import CHARACTER_ADHERENCE_BLOCK, PRECEDENCE_BLOCK

        display = (agent.name or persona).strip() or persona
        body = (
            agent.system_prompt.rstrip()
            + "\n"
            + PRECEDENCE_BLOCK
            + CHARACTER_ADHERENCE_BLOCK.format(persona=display)
            + "\n"
        )
        target = os.path.join(per_persona, PERSONA_PROMPT_FILE)
        data = body.encode("utf-8")
        try:
            with open(target, "rb") as fh:
                if fh.read() == data:
                    return
        except OSError:
            pass
        try:
            tmp = target + ".tmp"
            with open(tmp, "wb") as fh:
                fh.write(data)
            os.replace(tmp, target)
        except OSError:
            logger.warning("persona prompt write failed persona=%s", persona, exc_info=True)

    def _agent_model_command(self, persona: str) -> dict[str, Any] | None:
        """agent.yaml の model を適用する `set_model` コマンド。無指定なら None。

        形式は `provider/id`(計画書 8章の `model` 列)。provider が無い値は、Pi 側で
        provider を一意に決められないので送らない(推測で別の provider を選ばない)。
        """
        agent = self._agent_definition(persona)
        if agent is None or not agent.model.strip():
            return None
        provider, _, model_id = agent.model.strip().partition("/")
        if not model_id:
            logger.warning("agent.yaml model must be 'provider/id' persona=%s value=%s", persona, agent.model)
            return None
        return {"type": "set_model", "provider": provider, "modelId": model_id}

    def _persona_agent_dir(self, persona: str) -> str:
        """ペルソナ別 agentDir。設定は共通を symlink し、sessions だけ分ける(17.7)。"""
        base = self._config.agent_dir
        assert base is not None
        per_persona = os.path.join(base, persona)
        try:
            self._seed_base_dir(base)
            os.makedirs(os.path.join(per_persona, "sessions"), exist_ok=True)
            for name in SHARED_AGENT_FILES:
                src = os.path.join(base, name)
                dst = os.path.join(per_persona, name)
                if os.path.exists(src) and not os.path.lexists(dst):
                    os.symlink(src, dst, target_is_directory=os.path.isdir(src))
            self._link_skills(per_persona, persona)
        except OSError:
            logger.warning("pi agent dir not creatable, falling back persona=%s", persona)
            return base
        return per_persona

    def _link_skills(self, per_persona: str, persona: str) -> None:
        """nous のスキルを Pi のネイティブ機構に渡す（#225）。

        Pi は agentDir/skills と cwd/.pi/skills を読み、SKILL.md の
        name/description をシステムプロンプトに載せる。nous のスキルは**同じ形式**
        (YAML frontmatter + SKILL.md) なので、変換せずにそのまま見せられる。

        ペルソナ固有のスキルがあればそちらを、無ければグローバルを見せる。
        Pi のローダーは1ディレクトリしか受け取らないため、両方は見せられない
        (ペルソナ固有がグローバルを上書きする、nous の検索順と同じ)。
        """
        try:
            from nous.config.settings import get_settings

            settings = get_settings()
            persona_dir = os.path.join(settings.data_root, "persona", persona, "skills")
            source = persona_dir if os.path.isdir(persona_dir) else settings.skills_dir
        except Exception:
            logger.warning("skills dir not resolvable persona=%s", persona, exc_info=True)
            return
        if not os.path.isdir(source):
            return
        dst = os.path.join(per_persona, "skills")
        try:
            if os.path.lexists(dst):
                # 既存のリンクが古い場所を指していたら張り直す（データ根の移動に追従）。
                if os.path.islink(dst) and os.path.realpath(dst) == os.path.realpath(source):
                    return
                if os.path.isdir(dst) and not os.path.islink(dst):
                    return
                os.unlink(dst)
            os.symlink(source, dst, target_is_directory=True)
        except OSError:
            # スキルのリンクに失敗しても、人格と道具の設定まで巻き添えにしない。
            # ただし無言にはしない — 「スキルが見えない」は静かな故障になる。
            logger.warning(
                "skills symlink failed persona=%s source=%s dst=%s",
                persona,
                source,
                dst,
                exc_info=True,
            )

    def _seed_base_dir(self, base: str) -> None:
        """イメージに焼いた拡張をマウント先の agentDir へ同期する。

        Dockerfile は `/home/nous/.pi/agent/extensions/` に拡張を置くが、実効の
        agentDir は `NOUS_PI_AGENT_DIR`(ホストマウントの `/data/pi/agent`)なので
        そのままでは読まれない。**正本はイメージ**とし、内容が違うときだけ書く:
        一度きりの複製にすると、イメージを更新しても古いコピーが永久に残り、
        「拡張が読まれていない」のと同じ種類の無言の乖離になる。

        書き込みは `.tmp` + `os.replace` で原子的に行う(途中で落ちても次回直る。
        拡張子が `.ts`/`.js` でない `.tmp` は pi のローダーに読まれない)。失敗は
        ここで握る — ペルソナディレクトリの設定まで巻き添えにしない。
        """
        try:
            if os.path.realpath(base) == os.path.realpath(SEED_AGENT_DIR):
                return
            src_dir = os.path.join(SEED_AGENT_DIR, "extensions")
            dst_dir = os.path.join(base, "extensions")
            if not os.path.isdir(src_dir):
                # 静かに何もしないと「拡張が無い」が誰にも見えない(今回の事故の形)。
                logger.warning("pi seed source missing: %s", src_dir)
                return
            os.makedirs(dst_dir, exist_ok=True)
            for name in sorted(os.listdir(src_dir)):
                # pi の isExtensionFile と同じ規則(.ts/.js のみ)。ずらすと片方だけ
                # 静かにずれる — それが今回の事故の形なので合わせておく。
                if not name.endswith((".ts", ".js")):
                    continue
                src = os.path.join(src_dir, name)
                dst = os.path.join(dst_dir, name)
                if not os.path.isfile(src):
                    continue  # 名前に .ts を持つディレクトリ等は対象外
                with open(src, "rb") as fh:
                    data = fh.read()
                try:
                    with open(dst, "rb") as fh:
                        unchanged = fh.read() == data
                except OSError:
                    unchanged = False  # 欠損・破損・壊れた symlink は書き直す
                if unchanged:
                    continue
                tmp = dst + ".tmp"
                with open(tmp, "wb") as fh:
                    fh.write(data)
                os.replace(tmp, dst)
                logger.info("pi extension seeded: %s", dst)
        except OSError:
            logger.warning("pi extension seed failed (dir=%s)", SEED_AGENT_DIR, exc_info=True)

    async def _ensure_session(self, persona: str) -> _Session:
        async with self._lock:
            sess = self._sessions.get(persona)
            if sess is not None and not sess.exited:
                return sess
            env = self._child_env(persona)
            argv = self._config.command
            if self._config.wrap_argv is not None:
                argv = self._config.wrap_argv(argv)
            proc = await asyncio.create_subprocess_exec(
                *argv,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                env=env,
                cwd=self._config.cwd,
                # 新しいプロセスグループで起こす。停止時に子孫ごと殺すため。
                start_new_session=True,
                # 64KiB 既定だと大きい JSONL 行で LimitOverrunError になり reader が死ぬ。
                limit=SUBPROCESS_LINE_LIMIT,
            )
            sess = _Session(proc=proc)
            sess.stderr_task = asyncio.create_task(self._drain_stderr(persona, sess))
            self._sessions[persona] = sess
            logger.info("pi rpc started persona=%s pid=%s", persona, proc.pid)
            set_model = self._agent_model_command(persona)
            if set_model:
                try:
                    await self._write(sess, set_model)
                except Exception:
                    # モデル適用の失敗で spawn を殺さない(既定モデルで動き続ける)。
                    logger.warning("pi set_model failed persona=%s model=%s", persona, set_model.get("modelId"))
            return sess

    async def _drain_stderr(self, persona: str, sess: _Session) -> None:
        """stderr を読み続ける。読まないとパイプが詰まって Pi が止まる。"""
        assert sess.proc.stderr is not None
        try:
            while True:
                line = await sess.proc.stderr.readline()
                if not line:
                    break
                text = line.decode("utf-8", "replace").rstrip()
                if text:
                    logger.debug("pi rpc stderr persona=%s: %s", persona, text)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("pi rpc stderr drain failed persona=%s", persona)

    async def _write(self, sess: _Session, payload: dict[str, Any]) -> None:
        if sess.proc.stdin is None or sess.exited:
            raise RuntimeError("pi rpc stdin is closed")
        sess.proc.stdin.write((json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8"))
        await sess.proc.stdin.drain()

    async def stop(self, persona: str) -> None:
        """プロセスを止める。SIGTERM → 10秒 → SIGKILL。

        Pi は stdin EOF で自分から落ちる(実測)ので、まず stdin を閉じる。
        """
        async with self._lock:
            sess = self._sessions.pop(persona, None)
        if sess is None:
            return
        await self._terminate(sess, persona)

    async def abort_turn(self, persona: str, grace: float = 8.0) -> bool:
        """走っているターンを止める。戻り値は「動いているターンがあったか」。

        Pi に ``abort`` を送り、``agent_settled`` が ``grace`` 秒以内に来なければ
        プロセスグループごと落とす（SIGTERM → 3 秒 → SIGKILL）。部分応答は
        ``stream_turn(text_sink=...)`` に溜まっているので、呼び出し側が
        ``stream_turn`` の終了後にそのまま保存する（ここでは保存しない）。

        プロセスを落とすと reader が EOF を読み、``stream_turn`` は普通に終わる。
        中断したセッションは ``exited`` が立つので、次のターンで建て直す。
        """
        sess = self._sessions.get(persona)
        if sess is None or sess.exited or sess.proc.returncode is not None:
            return False
        with contextlib.suppress(Exception):
            await self._write(sess, {"type": "abort"})
        asyncio.create_task(self._kill_unless_settled(sess, persona, grace))
        return True

    async def _kill_unless_settled(self, sess: _Session, persona: str, grace: float) -> None:
        """abort で降りない相手を SIGTERM → SIGKILL で落とす。"""
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(sess.settled.wait(), grace)
            return
        if sess.exited or sess.proc.returncode is not None:
            return
        proc = sess.proc
        logger.warning("pi rpc abort not settled, terminating persona=%s pid=%s", persona, proc.pid)
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(proc.wait(), 3.0)
            return
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
        with contextlib.suppress(asyncio.TimeoutError, Exception):
            await asyncio.wait_for(proc.wait(), 5.0)

    async def _terminate(self, sess: _Session, persona: str) -> None:
        if sess.exited:
            return
        proc = sess.proc
        with contextlib.suppress(Exception):
            if proc.stdin is not None and not proc.stdin.is_closing():
                proc.stdin.close()
        try:
            await asyncio.wait_for(proc.wait(), timeout=10.0)
        except TimeoutError:
            # 1回で降りないのは異常ではない(実行中ターンの完了を待つ設計)。
            # ただし待ち続けない。グループごと落とす。
            logger.warning("pi rpc did not exit on EOF, killing persona=%s pid=%s", persona, proc.pid)
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
            with contextlib.suppress(asyncio.TimeoutError, Exception):
                await asyncio.wait_for(proc.wait(), timeout=5.0)
        sess.exited = True
        for fut in list(sess.dialogs.values()):
            if not fut.done():
                fut.set_result(DialogResponse.cancel())
        sess.dialogs.clear()
        for task in (sess.reader_task, sess.stderr_task):
            if task is not None and not task.done():
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await task
        logger.info("pi rpc stopped persona=%s code=%s", persona, proc.returncode)

    async def shutdown(self) -> None:
        """全プロセスを止める。同じループから呼ばれる前提。"""
        for persona in list(self._sessions.keys()):
            await self.stop(persona)

    def kill_sync(self) -> None:
        """子プロセスだけ落とす（await できない場面向け）。

        ループが閉じた後の橋は `proc.wait()` も `stdin.close()` も呼べない。
        呼べば `got Future attached to a different loop` で終わる。だから
        SIGKILL を撃つだけにする。

        ただし transport は畳む。`close()` は最初に `_closed = True` を立てて
        からパイプを閉じるので、そこで `Event loop is closed` が飛んでも
        `__del__` は早期 return し、残ったパイプも回収される（実測）。
        これをしないと、ループを捨てたティックごとに FD が漏れたまま
        GC 待ちになる。
        """
        for sess in self._sessions.values():
            sess.exited = True
            with contextlib.suppress(ProcessLookupError, PermissionError, OSError):
                os.killpg(os.getpgid(sess.proc.pid), signal.SIGKILL)
            # 上の suppress の後に置く。殺せなかった場合もパイプは閉じる。
            # `Process` の型には `_transport` が無いので getattr で取る（実体は必ず持つ）。
            transport = getattr(sess.proc, "_transport", None)
            if transport is not None:
                with contextlib.suppress(Exception):
                    transport.close()
        self._sessions.clear()

    # ── ターン ────────────────────────────────────────────────────

    async def stream_turn(
        self,
        persona: str,
        message: str,
        on_dialog: Callable[[str, dict[str, Any]], Any] | None = None,
        text_sink: list[str] | None = None,
        usage_sink: list[dict[str, Any]] | None = None,
        tool_result_max_chars: int = 4000,
        max_tool_calls: int = 0,
        max_tool_rounds: int = 0,
        budget: _ToolBudget | None = None,
    ):
        """1 ターンを回し、SSE 文字列を yield する。

        `on_dialog(persona, request)` は応答必須のダイアログが来たときに呼ばれ、
        `DialogResponse` か `awaitable` を返す。None なら timeout 後にキャンセルする。
        `text_sink` を渡すと text_delta を蓄積する（呼び出し側が done を出すため）。
        `usage_sink` を渡すと assistant の usage を追記する。１ターンに複数の
        assistant メッセージが来る（ツールの前後）ので、**合算は呼び出し側**。
        終端の done はここでは出さない（永続化した id は呼び出し側しか知らない）。

        ``tool_result_max_chars`` は道具出力の上限。``budget`` を渡すと、ターン内の
        道具呼び出し数を数えて上限を超えたら `abort` を送る（旧経路
        `inference.py:218` の予算を Pi 側に写した）。``max_tool_rounds`` は
        モデル呼び出しのラウンド上限（`inference.py:102` の相当）。旧経路は
        上限に達すると道具を実行せず「今ある情報で答えよ」と差し戻したが、
        橋からは Pi のループへ結果を注入できないので、こちらは打ち切る。
        """
        from nous.application.chat.events import ErrorSSE

        try:
            sess = await self._ensure_session(persona)
        except Exception as exc:
            logger.exception("pi rpc spawn failed persona=%s", persona)
            yield ErrorSSE(message=f"Pi の起動に失敗しました: {exc}").to_sse()
            return

        sess.settled.clear()
        req_id = uuid.uuid4().hex
        budget = budget or _ToolBudget(max_tool_calls, max_tool_rounds)
        try:
            await self._write(sess, {"id": req_id, "type": "prompt", "message": message})
        except Exception as exc:
            logger.exception("pi rpc write failed persona=%s", persona)
            yield ErrorSSE(message=f"Pi への送信に失敗しました: {exc}").to_sse()
            await self.stop(persona)
            return

        stdout = sess.proc.stdout
        if stdout is None:
            yield ErrorSSE(message="Pi の stdout が取れません").to_sse()
            return

        async def read_events() -> None:
            """stdout を読み続け、SSE に変換してキューへ入れる。"""
            # 「reader が終わった」= このセッションはもう使えない、ではない。
            # `agent_settled` で普通に抜ける回は生きている。死んだ回だけを
            # died で印す（EOF と例外の両方）。
            died = False
            try:
                while True:
                    line = await stdout.readline()
                    if not line:
                        died = True
                        break  # EOF = Pi 死亡(実測: stdin を閉じると exit 0 で落ちる)
                    text = line.decode("utf-8", "replace").strip()
                    if not text:
                        continue
                    try:
                        evt = json.loads(text)
                    except json.JSONDecodeError:
                        logger.debug("pi rpc non-json line: %s", text[:200])
                        continue
                    handled = await self._handle_event(
                        persona, sess, evt, on_dialog, text_sink, usage_sink, tool_result_max_chars
                    )
                    # 上限を超えた回も**転送する**。呼び出しは実際に起きたので、
                    # 隠すと画面と実際の経路がずれる（旧経路も呼び出しは流していた）。
                    for sse in handled:
                        await queue.put(sse)
                    # ラウンド上限。`turn_start` は Pi のモデル呼び出し 1 回につき 1 つ
                    # 出る（実測: 道具 2 回のターンで 3 つ = 道具の前後 + 最終回答）。
                    if evt.get("type") == "turn_start" and budget.round_exceeded():
                        logger.warning("pi rpc round budget exceeded persona=%s max=%d", persona, budget.max_rounds)
                        with contextlib.suppress(Exception):
                            await self._write(sess, {"type": "abort"})
                        await queue.put(
                            ErrorSSE(
                                message=(
                                    f"モデル呼び出しが上限（{budget.max_rounds} ラウンド）に達したので"
                                    "ターンを打ち切りました"
                                )
                            ).to_sse()
                        )
                        break
                    if evt.get("type") == "tool_execution_start" and budget.exceeded():
                        logger.warning("pi rpc tool budget exceeded persona=%s max=%d", persona, budget.max)
                        with contextlib.suppress(Exception):
                            await self._write(sess, {"type": "abort"})
                        await queue.put(
                            ErrorSSE(
                                message=(f"道具の呼び出しが上限（{budget.max} 回）に達したのでターンを打ち切りました")
                            ).to_sse()
                        )
                        break
                    if evt.get("type") == "agent_settled":
                        # ターン終端(計画書 17.2)。これを待たないと EOF まで
                        # 戻らず、毎ターン turn_timeout まで吊る。
                        break
                    if evt.get("type") == "response" and evt.get("success") is False:
                        # 受理拒否はターンの終端でもある。Pi はこのあと
                        # `agent_settled` を送らない（実測）ので、ここで抜けないと
                        # エラーを出したまま turn_timeout まで待ち続ける。
                        logger.warning("pi rpc turn aborted by rejection persona=%s", persona)
                        break
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("pi rpc reader failed persona=%s", persona)
                # reader が例外で死んだ回も同じ。ここを立てないと、壊れた
                # セッションを掴み続けて**毎ターン同じ失敗**を繰り返す
                # （実測 2026-12-04: ループ跨ぎの RuntimeError で reader が
                # 死に、exited が立たないまま以後の自発ターンが全部無言で
                # 失敗した）。
                died = True
            finally:
                if died:
                    # 死んだセッションを次ターンに使い回さない。保留中の
                    # ダイアログも timeout まで待たせず即座に解放する。
                    sess.exited = True
                    for fut in list(sess.dialogs.values()):
                        if not fut.done():
                            fut.set_result(DialogResponse.cancel())
                    sess.dialogs.clear()
                sess.settled.set()
                await queue.put(None)

        queue: asyncio.Queue = asyncio.Queue()
        sess.reader_task = asyncio.create_task(read_events())

        try:
            while True:
                try:
                    sse = await asyncio.wait_for(queue.get(), timeout=self._config.turn_timeout)
                except TimeoutError:
                    logger.warning("pi rpc turn timeout persona=%s", persona)
                    yield ErrorSSE(message="Pi の応答がタイムアウトしました").to_sse()
                    await self.stop(persona)
                    return
                if sse is None:
                    break
                yield sse
        finally:
            task = sess.reader_task
            sess.reader_task = None
            if task is not None and not task.done():
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await task

    async def _handle_event(
        self,
        persona: str,
        sess: _Session,
        evt: dict[str, Any],
        on_dialog: Callable[[str, dict[str, Any]], Any] | None,
        text_sink: list[str] | None = None,
        usage_sink: list[dict[str, Any]] | None = None,
        tool_result_max_chars: int = 4000,
    ) -> list[str]:
        """1 イベントを SSE 文字列のリストへ変換する(副作用: ダイアログを起動する)。"""
        from nous.application.chat.events import (
            ErrorSSE,
            TextDeltaSSE,
            ThinkingDeltaSSE,
            ToolCallSSE,
            ToolResultSSE,
            UIEventSSE,
        )

        etype = evt.get("type")

        # prompt の受け付け拒否。**これを見ないとターンが 10 分吊る**（実測）。
        # 認証が無いと Pi は `agent_settled` を送らず、`response` に
        # `success:false` と理由を入れて黙る。読む側はそれを捨てていたので、
        # 画面には何も出ず turn_timeout（既定 600 秒）まで固まっていた。
        # 本番で切り替えた直後に「チャットが無反応」になる形がこれ（#203）。
        if etype == "response":
            if evt.get("success") is False:
                detail = str(evt.get("error") or "Pi がプロンプトを受理しませんでした")
                # 最初の 1 行だけ画面に出す。残りは運用で読む。
                first = detail.strip().splitlines()[0] if detail.strip() else detail
                logger.error("pi rpc prompt rejected persona=%s error=%s", persona, detail[:500])
                return [ErrorSSE(message=first).to_sse()]
            return []

        # ツールの進捗。Pi は実行そのものを `tool_execution_*` で流すが、
        # 旧パイプラインは `tool_call` / `tool_result` を出していた。画面は
        # 旧経路の形しか知らないので、ここで写像する。
        #   `message_update` の `toolcall_*` は**引数の組み立て途中**で、実行の
        #   開始ではない。両方を出すと同じ呼び出しが二重に並ぶ(実測)。
        if etype == "tool_execution_start":
            tool_id = str(evt.get("toolCallId") or "")
            args = evt.get("args")
            return [
                ToolCallSSE(
                    name=str(evt.get("toolName") or "tool"),
                    input=args if isinstance(args, dict) else {},
                    id=tool_id,
                ).to_sse()
            ]

        if etype == "tool_execution_end":
            return [
                ToolResultSSE(
                    name=str(evt.get("toolName") or "tool"),
                    result=_tool_result_payload(evt, tool_result_max_chars),
                    id=str(evt.get("toolCallId") or ""),
                ).to_sse()
            ]

        # 費用とトークン。`message_end` の assistant ノは usage を持つ。
        # Pi は `cost.total` を既に USD で出すので、自前の単価計算は要らない
        # (単価未設定の環境でも金額が正しい。ここが旧経路との差)。
        if etype == "message_end":
            msg = evt.get("message") or {}
            if msg.get("role") == "assistant" and usage_sink is not None:
                usage = _usage_from_pi(msg.get("usage"))
                if usage:
                    usage_sink.append(usage)
            return []

        if etype == "message_update":
            inner = evt.get("assistantMessageEvent") or {}
            itype = inner.get("type")
            if itype == "text_delta":
                delta = inner.get("delta") or ""
                if not delta:
                    return []
                if text_sink is not None:
                    text_sink.append(delta)
                return [TextDeltaSSE(content=delta).to_sse()]
            if itype == "thinking_delta":
                delta = inner.get("delta") or ""
                return [ThinkingDeltaSSE(content=delta).to_sse()] if delta else []
            return []

        if etype == "extension_ui_request":
            method = evt.get("method") or ""
            if method in DIALOG_METHODS:
                # 応答するまでターンが止まる。必ず解決する。
                asyncio.create_task(self._run_dialog(persona, sess, evt, on_dialog))
                return []
            if method not in FIRE_AND_FORGET_METHODS:
                logger.info("pi rpc unknown fire-and-forget ui method=%s persona=%s", method, persona)
                # 未知の method は流さない(画面が解釈できない形を送らない)。無言では捨てない。
                return []
            # setStatus の statusText には ANSI が混ざる(実測)。剥がすのは表示側の責務なので、
            # ここでは Pi が送った文字列をそのまま流す(削ると色付きの進捗が崩れる)。
            return [UIEventSSE(method=method, params=evt.get("params") or {}).to_sse()]

        if etype == "extension_error":
            logger.warning(
                "pi rpc extension error persona=%s path=%s event=%s error=%s",
                persona,
                evt.get("extensionPath"),
                evt.get("event"),
                str(evt.get("error"))[:300],
            )
            return []

        return []

    async def _run_dialog(
        self,
        persona: str,
        sess: _Session,
        evt: dict[str, Any],
        on_dialog: Callable[[str, dict[str, Any]], Any] | None,
    ) -> None:
        """ダイアログを 1 つ処理する。**必ず**応答を返す。

        応答の優先順:
        1. `dialog_default == "cancel"`(不在モード) -> 即キャンセル
        2. `on_dialog` が無い -> キャンセル
        3. `on_dialog` が DialogResponse / awaitable を返す -> その値
        4. `on_dialog` が通知のみ(None) -> `submit_dialog()` を timeout(既定120秒)まで待つ
        """
        req_id = evt.get("id") or ""
        method = evt.get("method") or ""
        if not req_id:
            return
        try:
            if self._config.dialog_default == "cancel":
                logger.info("pi rpc dialog auto-cancelled (default=cancel) persona=%s", persona)
                await self._write(sess, DialogResponse.cancel().to_payload(req_id, method))
                return

            # WebUI が答えるための Future を登録する。
            fut: asyncio.Future = asyncio.get_running_loop().create_future()
            sess.dialogs[req_id] = fut
            try:
                if on_dialog is None:
                    # 応答経路が無い。待たずにキャンセルする。
                    response = DialogResponse.cancel()
                else:
                    answer = on_dialog(persona, evt)
                    if inspect.isawaitable(answer):
                        answer = await answer
                    if answer is not None:
                        response = answer
                    else:
                        try:
                            response = await asyncio.wait_for(fut, timeout=self._config.dialog_timeout)
                        except TimeoutError:
                            logger.warning("pi rpc dialog timeout persona=%s method=%s", persona, method)
                            response = DialogResponse.cancel()
            finally:
                sess.dialogs.pop(req_id, None)

            await self._write(sess, response.to_payload(req_id, method))
            logger.info(
                "pi rpc dialog answered persona=%s method=%s cancelled=%s",
                persona,
                method,
                response.cancelled,
            )
        except Exception:
            logger.exception("pi rpc dialog handling failed persona=%s", persona)
            with contextlib.suppress(Exception):
                await self._write(sess, DialogResponse.cancel().to_payload(req_id, method))


_bridges: dict[asyncio.AbstractEventLoop, PiRpcBridge] = {}
_bridges_lock = threading.Lock()


def get_bridge() -> PiRpcBridge:
    """**今のイベントループに属する**橋を返す。

    橋はサブプロセスのパイプ・`asyncio.Event`・`Future` を、それを起こした
    ループに縛る。ワーカーのスレッドは 1 ティックごとに `asyncio.run()` で
    新しいループを作るので、前のループの橋を渡すと `readline()` が
    `got Future attached to a different loop` で落ち、以後そのペルソナの
    自発ターンが**無言で全部失敗する**（実測 2026-12-04、本番の現行イメージ）。

    ループごとに分けるのが正しい: サーバーのループの生きたセッションを、
    ワーカーの 1 ティックが壊さない。
    """
    loop = asyncio.get_running_loop()
    with _bridges_lock:
        # 閉じたループの橋はもう await できない。子プロセスはループを
        # 閉じても死なない（実測）ので、ここで同期で落とす。
        for dead in [lp for lp in _bridges if lp.is_closed()]:
            _bridges.pop(dead).kill_sync()
        bridge = _bridges.get(loop)
        if bridge is None:
            bridge = _bridges[loop] = PiRpcBridge()
        return bridge


async def shutdown_bridge() -> None:
    """全ループの橋を畳む。

    `main._shutdown()` はこれを**新しいループ**から呼ぶので、await に頼らず
    同期で SIGKILL する（元のループのパイプはもう await できない）。
    """
    with _bridges_lock:
        bridges = list(_bridges.values())
        _bridges.clear()
    for bridge in bridges:
        bridge.kill_sync()


async def close_current_loop_bridge() -> None:
    """今のループの橋を畳む。橋が無ければ何もしない。"""
    loop = asyncio.get_running_loop()
    with _bridges_lock:
        bridge = _bridges.pop(loop, None)
    if bridge is not None:
        await bridge.shutdown()


def run_tick[T](coro: Coroutine[Any, Any, T]) -> T:
    """Worker の 1 ティック。専用のループで回し、橋をループと共に畳む。

    Worker はティックごとに `asyncio.run()` で新しいループを作る。サブプロセスの
    パイプと Future はそのループに属するので、橋を残すとアイドルの `pi` が次の
    ティックまで生き残り、ループを閉じた後に transport が GC されて
    `Event loop is closed` を吐く（実測 2026-12-04）。
    """

    async def _run() -> T:
        try:
            return await coro
        finally:
            await close_current_loop_bridge()

    return asyncio.run(_run())
