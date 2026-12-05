#!/usr/bin/env python3
"""旧 /dashboard と旧パイプラインの削除（#203 / 計画書 8章）。

**不可逆**。使う前にゲートと保留期限を自分で確かめる。確認なしに消すことはできない。

    python scripts/retire_legacy_dashboard.py            # 何が消えるか見るだけ
    python scripts/retire_legacy_dashboard.py --check    # 前提を検証して終了
    python scripts/retire_legacy_dashboard.py --apply    # 実際に消す

消すものは2つ。**同じゲート・同じ保留で1回に消す**:
- 旧 `/dashboard`（`static/` と `sections/` と旧専用ルート）
- 旧パイプライン（`pipeline/inference.py` と `post.py`、`service.py` の `chat()`）

分けて消さない。分けると間の状態（画面だけ消えて旧経路が残る）でテストが
緑になり、その緑は一瞬で嘘になる。

前提（--apply が自分で確かめる。1つでも欠ければ何も消さない）:
1. 計器 `scripts/parity_dashboard.py` が全群 PASS
2. 最後の実測から 1 週間（計画書 8章の保留。`--measured YYYY-MM-DD` で渡す）
3. git の作業ツリーが清浄（消したものを戻せるように）

なぜ実測日を引数で渡すのか: 実測の日付は計画書に書かれている人間の記録で、
スクリプトが推測できる値ではない。推測して「保留を満たした」と主張したら、
このスクリプトは安全装置として意味を失う。

**削除の後で自分を疑う**: 最後に collect / ruff / HTTP スモークを自分で回し、
どこかが赤なら「消したが赤い」と言って終わる。2026-12-04 の試運転では
この自己検証が3つの穴を見つけた（`_tool_index_cache` の残骸、`TOOL_DISPATCH`
の循環 import、結合テストを Pi サブプロセスへ行かせていたこと）。どれも
pytest を回すだけでは見えなかった。
"""

from __future__ import annotations

import argparse
import ast
import datetime as dt
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import NoReturn

ESCALATION_SCRIPT = Path(__file__).resolve()
ROOT = Path(__file__).resolve().parent.parent
PKG = ROOT / "nous"
STATIC = ROOT / "nous" / "api" / "http" / "static"
SECTIONS = ROOT / "nous" / "api" / "http" / "sections"
DASHBOARD_PY = ROOT / "nous" / "api" / "http" / "dashboard.py"
SERVICE_PY = ROOT / "nous" / "application" / "chat" / "service.py"
PIPELINE_DIR = ROOT / "nous" / "application" / "chat" / "pipeline"
HTTP_DOC = ROOT / "docs" / "http_api_reference.md"
VITEST_CONFIG = ROOT / "vitest.config.js"

# 旧画面だけのテスト。本体と一緒に消える（残すと import で落ちる）。
ORPHAN_TESTS = [
    ROOT / "tests" / "unit" / "test_chat_layout_markup.py",
    ROOT / "tests" / "unit" / "test_lazy_manifest.py",
    ROOT / "tests" / "unit" / "test_tab_head_markup.py",
]
# 一部のケースだけが旧画面依存で、ファイルごとは消せないもの。
# (ファイル, 消すテスト名)
PARTIAL_TESTS = [
    ("tests/unit/test_next_dashboard.py", ["test_old_dashboard_still_served"]),
    (
        "tests/unit/test_chat_service.py",
        [
            "test_chat_tab_buttons_use_panel_toggle_handlers",
            "test_chat_tab_renders_all_toggle_panels",
            "test_chat_tab_renders_memory_panel_support_sections",
            "test_chat_js_has_single_panel_toggle_definitions",
            # その4本が使うヘルパ。残すと参照先の静的ファイルが消えて落ちる。
            "_read_chat_js",
        ],
    ),
    (
        "tests/unit/test_wiki_router.py",
        [
            "test_dashboard_renders_wiki_tab",
            "test_dashboard_nav_wiring_is_complete",
            "test_dashboard_renders_delete_button",
            "test_dashboard_renders_search_box",
        ],
    ),
    (
        "tests/integration/test_http_routers.py",
        [
            # 旧画面自身（/dashboard/{persona} とその shell）を見るもの。
            "TestDashboardEndpoints",
            "TestDashboardStateRestoration",
            # /api/chat/{p}/layout は旧 chat.chunk.js 専用。
            "TestChatLayout",
            # /static/ の実ファイル前提（package.json を配信して確かめる）。
            "TestStaticServingSecurity",
        ],
    ),
    ("tests/integration/test_dashboard_e2e.py", ["test_dashboard_html_loads"]),
]

# 旧画面を指しているルート。ハンドラを残すと、呼ばれた瞬間に ImportError で
# 500 になる（関数内 import なので起動時には気づけない。試運転で実際に
# `/dashboard/herta` が 500 を返した）。
# (ハンドラのファイル, 消す名前のリスト, 登録側のファイル, 登録行に含まれる文字列)
DEAD_ROUTES = [
    (
        "nous/api/http/routers/chat/chat_management.py",
        ["get_chat_layout"],
        "nous/api/http/routers/chat/__init__.py",
        "/api/chat/{persona}/layout",
    ),
    (
        "nous/api/http/routers/persona/persona_dashboard.py",
        # `_render_old_dashboard` はこれを呼ぶだけのヘルパ。一緒に消さないと残骸になる。
        ["dashboard_page_persona", "_render_old_dashboard"],
        "nous/api/http/routers/persona/__init__.py",
        "/dashboard/{persona}",
    ),
]

# モジュール先頭で旧画面を import しているファイル。この1行を消さないと、
# そのファイルのテストが **全件 collect できなくなる**（試運転で 71 本が消えた）。
# (ファイル, その行に含まれる文字列)
DEAD_IMPORTS = [
    ("tests/unit/test_chat_service.py", "from nous.api.http.sections.chat import"),
]

# import を消したあとに宙に浮く定数。`NAME = (` から閉じ括弧までを消す。
DEAD_CONSTANTS = [
    ("tests/unit/test_chat_service.py", "_CHAT_JS_PATH"),
]

HOLD_DAYS = 7

# ── 旧パイプライン（`inference.py` 経由のターン）の削除 ─────────────────────
# 画面側と同じゲート・同じ保留で消す（別スクリプトを作らない。計画書 288行）。
# ここに並ぶものは 2026-12-04 に worktree で実際に消して緑を確かめた集合
# （DAILY ではなく、その時点のレシピであることに注意）。

# `pipeline/` は丸ごと消せない。14 モジュール中、旧ターン専用はこの6本だけ。
# 残り8本は `nous/api/http/routers/memory/search.py:227-230` が import している。
#
# 2026-12-05 の到達性検査（`check_reachable`）で、`chat()` を消しても本番入口
# `nous.main` から到達できないまま**残っていた** 4 本をここに加えた。`chat()` の
# 中だけで使われるので、`chat()` と一緒に死ぬ。
#
# - `prompt.py`: `PromptBuildStep`。静的部分は #228 で `prompt_blocks.py` へ、
#   `them` は `injection.py` へ移った。残りはスキル読み込み（Pi は
#   `_link_skills` でネイティブに渡す）と `prompt_inject` の emit（#230 で Pi
#   経路へ移植する）だけ。
# - `compress.py`: `CompressStep`。Pi は自前の compaction を持つ。
# - `summarizer.py`: `SummarizerMixin._summarize_old_turns`。**別物**の
#   `nous/application/chat/summarizer.py:summarize_and_store` が生きた実装
#   （`_pi_post_turn` が使う）。まぎらわしいが消してよいのは pipeline 側だけ。
# - `trimmer.py`: `TrimmerMixin`。`compress.py` の親クラス。
PIPELINE_TARGETS = [
    PIPELINE_DIR / "inference.py",
    PIPELINE_DIR / "post.py",
    PIPELINE_DIR / "prompt.py",
    PIPELINE_DIR / "compress.py",
    PIPELINE_DIR / "summarizer.py",
    PIPELINE_DIR / "trimmer.py",
]

# `chat()` と一緒に死ぬ定義。`Class.method` の形も受ける。
# `search_tools` の3本は Pi が道具を direct 公開するので受け皿が要らない
# （`tests/meta/test_pi_tool_surface_parity.py` が差を固定している）。
PIPELINE_DEAD_DEFS = [
    ["_chat_backend", "_run_post_process"],
    ["_tool_fingerprint", "_ensure_tool_index", "_execute_search_tools"],
    ["ChatService.chat"],
]

# import を落としたあとに宙に浮く代入。
PIPELINE_DEAD_CONSTANTS = ["_tool_index_cache"]

# これだけは文字列の置換が確実（`chat()` が消えると分岐の片側が呼べなくなる）。
PIPELINE_TEXT_EDITS = [
    (
        '        if _chat_backend() == "pi":\n'
        '            return self._pi_turn_events(ctx, config, session_id, user_message, turn_id or "", images or [])\n'
        "        return self.chat(ctx, config, session_id, user_message, debug=debug, images=images or [], turn_id=turn_id)\n",
        '        return self._pi_turn_events(ctx, config, session_id, user_message, turn_id or "", images or [])\n',
    ),
    # `chat()` を消すと `ChatTurnContext` は型注釈だけで使われるようになり、
    # 実行時 import が TC001 で落ちる。`from __future__ import annotations`
    # があるので TYPE_CHECKING へ移せる。
    (
        "from nous.application.chat.pipeline.context import ChatTurnContext\n",
        "",
    ),
    (
        "if TYPE_CHECKING:\n    from collections.abc import AsyncIterator\n",
        "if TYPE_CHECKING:\n    from collections.abc import AsyncIterator\n\n"
        "    from nous.application.chat.pipeline.context import ChatTurnContext\n",
    ),
]

# 旧経路専用のテスト。ファイルごと消える。
PIPELINE_ORPHAN_TESTS = [
    ROOT / "tests" / "unit" / "test_post_background_tasks.py",
    # 旧 PostProcessStep の仕事を数えるための検査。数える対象が消えたら役目も終わる
    # （受け皿は `_pi_post_turn` に入っていて、各テストが直接固定している）。
    ROOT / "tests" / "meta" / "test_pi_parity_with_legacy_postprocess.py",
    # 以下は削除した 4 モジュールだけを検証していた。
    # `CompressStep` / `SummarizerMixin` / `TrimmerMixin` の口を Pi 側は持たない。
    ROOT / "tests" / "unit" / "test_compress_step.py",
    ROOT / "tests" / "unit" / "test_summarizer.py",
    ROOT / "tests" / "unit" / "test_trimmer.py",
    ROOT / "tests" / "unit" / "test_compress_artifact_refs.py",
]

# 一部のケースだけが旧経路依存。それを落としても残りは生き残る。
# (ファイル, 消す定義名)。`Class.method` の形も受ける。
PIPELINE_PARTIAL_TESTS = [
    (
        "tests/unit/test_chat_pipeline.py",
        [
            "TestSamplingInternalizedInference",
            "TestVolatileContextInjection",
            "TestReasoningPropagationInference",
            "TestThinkingSegmentInference",
            "TestTimestampInjection",
            "TestTimestampTimezoneAndDoublePrefix",
            "TestInferenceBugfixes",
            "test_inference_passes_chat_session_id_to_provider",
            "TestToolBudgetKeepsToolsDeclared",
        ],
    ),
    (
        "tests/unit/test_chat_service.py",
        ["TestChatService", "TestStage3EvictIntegration", "TestToolOnlyFallback", "TestBackendSelection"],
    ),
    ("tests/unit/test_post_process_validation.py", ["TestPerTurnJudgeRemoved", "TestCharacterConsistencyGap"]),
    ("tests/unit/test_pi_rpc_dialog.py", ["TestChatBackend"]),
    (
        "tests/unit/test_memory_panel_wiring.py",
        ["TestPreliminaryFlag.test_service_has_no_preliminary_sse", "TestPostBuildsSavedOnlySSE"],
    ),
    ("tests/unit/test_vision_textonly_guard.py", ["test_inference_skips_image_injection_for_text_only"]),
    # 以下は削除する 4 モジュールを直接検証していたケース。
    #
    # `CompressStep` の予算判定は Pi の自前 compaction に受け皿が無い（数える
    # 対象が消える）。それ以外は**生きた関数を直接叩く形に書き換えて残した**——
    # `_build_prompt_with_skills` / `test_context_appended_to_prompt` は
    # `build_injection_block` を、`test_prompt_inject_events` は
    # `search.py:_build_injection` を叩く。消すのは下請けごと意味が変わるものだけ。
    #
    # 注意: ここに名前を足す前に、そのテストが**生き残る関数**を叩いていないか見る。
    # `test_prompt_inject_*` は書き換え後 `search.py:_emit_prompt_inject`（残る）を
    # 叩いているので、ここに入れてはいけない——生きた網羅を黙って捨てることになる。
    ("tests/unit/test_chat_pipeline.py", ["TestTrimOrderToolResultsBeforeMemorySections"]),
    ("tests/unit/test_injection_block.py", ["test_chat_and_api_paths_produce_identical_block"]),
    # `post._inserted_retrieved` は「実際に載った記憶だけを retrieved に返す」を
    # 計算していた。Pi 経路にこの計算が無く、消費側（旧 `memory-retrieved-list`）も
    # 一緒に消えるので、テストごと落とす。**Pi の done イベントでは retrieved が
    # 常に空**になる——新画面は読んでいないので実害は無いが、記録として残す。
    ("tests/unit/test_prompt_inject_events.py", ["test_retrieved_contains_only_inserted_memories"]),
    ("tests/unit/test_tool_approval.py", ["TestInferenceGate"]),
]

# 共有状態の後始末フィクスチャからも `post` の残骸を落とす。
# import 行だけでは足りない——同じ名前で `.clear()` を呼んでいる行が残り、
# ruff の F821 と HTTP スモークの両方で落ちる（dp6 の実測）。
PIPELINE_CONFTESTS = [
    ("tests/unit/conftest.py", "_post_bg_tasks"),
    ("tests/parity/conftest.py", "_post_bg_tasks"),
]

# 旧経路が消えると、HTTP 結合テストのチャット送信は必ず Pi 経路を通る。
# `pi` が PATH にある環境では本物のサブプロセスが起き、後片付けが終わらない
# （削除試運転で teardown が 180 秒タイムアウト）。本物を見るテストは
# `PiRpcBridge` を直接使うので、そこだけは影響を受けない。
PIPELINE_CONFTEST_APPEND = (
    "tests/integration/conftest.py",
    "\n\n@pytest.fixture(autouse=True)\ndef _stub_pi_turns(monkeypatch):\n"
    '    """HTTP 結合テストのチャットを Pi サブプロセスへ行かせない。\n'
    "\n"
    "    ここが見たいのはセッションの分離であってターンの中身ではない。本物の\n"
    "    `pi` が PATH にあるとターンが終わらず teardown が固まる。\n"
    '    """\n'
    "    from nous.application.chat.service import ChatService\n"
    "\n"
    "    async def _fake_pi_turn_events(self, ctx, config, session_id, user_message, **kwargs):  # noqa: ANN001, ANN202\n"
    '        yield \'data: {"type": "done"}\\n\\n\'\n'
    "\n"
    '    monkeypatch.setattr(ChatService, "_pi_turn_events", _fake_pi_turn_events)\n',
)

# 旧経路を指したままの文書。残すと `check_docs_drift.py` が phantom で落ちる。
PIPELINE_DOC_EDITS = [
    (
        ROOT / "docs" / "ui-screens-parity.md",
        "`request_approval` を呼ぶのは旧 `nous/application/chat/pipeline/inference.py:473` だけ（2026-12-03 実測）。",
        "`request_approval` を呼ぶのは旧 `pipeline/inference.py` だけだった（2026-12-03 実測）。"
        "その後 `pi_rpc_bridge.py` へ移植し、本番で両方向（allow / deny）を実測した（2026-12-04）。旧経路は削除した。",
    ),
]

# 消すルートの doc の節。「### `GET /path`」見出しから次の「### `」または
# 「---」までを落とす。残すと `check_docs_drift.py` が「文書にあるが実装に無い」
# の phantom として落ちる（削除した木が赤になる）。試運転で 2 件出た。
DOC_DROP_ENDPOINTS = [
    "/api/chat/{persona}/layout",
    "/dashboard/{persona}",
]

# 旧画面だけが呼んでいたが、**消さずに残す** EP と、その理由。
#
# `check_dead_endpoints()` は「旧画面が呼んでいて、生き残る側が呼ばない EP」を
# 洗い出す。そこで出たものを全部消すのは誤り——curl や将来の画面から叩ける
# 運用用の口は、画面が消えても価値が残る。逆に、理由を書かずに残すと
# 「消し忘れ」と「意図して残した」が見分けられなくなる。だから明示する。
#
# ここに無いものが残っていると `--apply` は失敗する。判断を飛ばせない。
KEPT_ENDPOINTS = {
    # 監査ログの読み出し。UI が無くても curl / スクリプトから使う。
    "/api/session-events/{persona}": "監査ログの読み出し。運用で curl から叩く",
    # 手動の再編纂。cron を待たずに直したいときの逃げ道。
    "/api/wiki/{persona}/_recompile": "手動再編纂。cron を待たない運用の逃げ道",
    # 以下は機能自体が新画面に無い（#223）。消すと UI ごと喪失するので残す。
    "/api/chat/{persona}/commitments": "内省のinsight。新画面に受け皿が無い（#223）",
    "/api/chat/{persona}/mcp-tools": "MCP道具一覧。新画面に受け皿が無い（#223）",
    "/api/chat/{persona}/config/defaults": "設定の既定値。新画面に「初期化」が無い（#223）",
    "/api/chat/{persona}/persona/images/{filename}": "記憶に紐づく画像の配信。画面に依らない",
    "/api/v2/recent/{persona}": "最近の記憶の読み出し。curl で使う",
    "/api/v2/images/{persona}": "画像付き記憶の読み出し。curl で使う",
    "/api/wiki/run/{persona}": "手動の編纂起動。cron を待たない運用の逃げ道",
    # 診断系。画面が消えても監視・設定確認から叩く。
    "/api/image-gen/health": "画像生成先の疎通確認。設定画面と監視から叩く",
    "/api/chat/{persona}/image-gen/test": "画像生成の試し打ち。設定時の確認に使う",
    "/api/tts/{persona}/health": "TTS の疎通確認。監視から叩く",
}


def _fail(msg: str) -> NoReturn:
    print(f"NG: {msg}", file=sys.stderr)
    raise SystemExit(1)


def check_parity() -> None:
    """計器を実際に走らせて全群 PASS を確かめる。"""
    r = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "parity_dashboard.py")],
        capture_output=True,
        text=True,
        cwd=ROOT,
    )
    if r.returncode != 0:
        tail = (r.stdout or "")[-2000:]
        _fail(f"parity ゲートが閉じている。削除できない。\n{tail}")
    print("OK: parity 全群 PASS")


def check_hold(measured: str | None, today: str | None, override: str | None = None) -> None:
    if not measured:
        _fail("--measured YYYY-MM-DD を渡すこと（計画書 8章の保留期限の起点）")
    try:
        m = dt.date.fromisoformat(measured)
    except ValueError:
        _fail(f"--measured が日付でない: {measured}")
    now = dt.date.fromisoformat(today) if today else dt.date.today()
    opens = m + dt.timedelta(days=HOLD_DAYS)
    if now < opens:
        if not override:
            _fail(f"保留中。実測 {m} + {HOLD_DAYS} 日 = {opens} まで削除できない（今日 {now}）")
        # 保留を意図的に外す場合は理由を必須にする。既定を緩めると、次に同じ
        # 穴が開いたとき「なぜ開けたか」が残らない。
        print(f"注意: 保留を解除した（実測 {m}, 解除予定 {opens}, 今日 {now}）——理由: {override}")
        return
    print(f"OK: 保留を満たした（実測 {m}, 解除 {opens}, 今日 {now}）")


def check_clean() -> None:
    r = subprocess.run(["git", "status", "--porcelain"], capture_output=True, text=True, cwd=ROOT)
    if r.returncode != 0:
        _fail("git が使えない")
    if r.stdout.strip():
        _fail(f"作業ツリーが清浄でない。先に commit すること。\n{r.stdout[:800]}")
    print("OK: 作業ツリーは清浄")


def _drop_trailing_blank(text: str) -> str:
    """関数を抜いた跡の空行を3行以上残さない。EOF の余分な空行も落とす。"""
    while "\n\n\n\n" in text:
        text = text.replace("\n\n\n\n", "\n\n\n")
    return text.rstrip("\n") + "\n"


def _drop_import_line(path: Path, needle: str) -> bool:
    """1行 import を消す。"""
    lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
    kept = [ln for ln in lines if needle not in ln]
    if len(kept) == len(lines):
        return False
    path.write_text("".join(kept), encoding="utf-8")
    return True


def _drop_constant(path: Path, name: str) -> bool:
    """`NAME = (` から行頭の `)` までを消す（複行代入用）。

    1行で完結する `NAME = ...` なら、その1行だけ。直前の `#:` コメントも
    一緒に消す（コメントだけ残ると、何も説明していない行になる）。

    注釈付き代入（`NAME: Type = ...`）も消す。`NAME = ` だけを見ていると、
    `_tool_index_cache: tuple[...] | None = None` が残骸として残る（dp8 の実測）。
    """
    lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
    out: list[str] = []
    i = 0
    hit = False
    while i < len(lines):
        ln = lines[i]
        if not hit and (ln.startswith(f"{name} =") or ln.startswith(f"{name}:")):
            hit = True
            while out and out[-1].lstrip().startswith("#:"):
                out.pop()
            if ln.rstrip().endswith("("):
                i += 1
                while i < len(lines) and lines[i].strip() != ")":
                    i += 1
                i += 1  # `)` 自体
            else:
                i += 1
            continue
        out.append(ln)
        i += 1
    if not hit:
        return False
    path.write_text(_drop_trailing_blank("".join(out)), encoding="utf-8")
    return True


def _apply_text_edit(path: Path, old: str, new: str) -> bool:
    """完全一致の置換を1回だけ行う。見つからなければ何もしない。"""
    text = path.read_text(encoding="utf-8")
    if old not in text:
        return False
    path.write_text(text.replace(old, new, 1), encoding="utf-8")
    return True


def _drop_lines_containing(path: Path, needle: str) -> bool:
    """その文字列を含む行を全部消す。import だけでなく、その名前の使用行も消したいとき。"""
    lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
    kept = [ln for ln in lines if needle not in ln]
    if len(kept) == len(lines):
        return False
    path.write_text(_drop_trailing_blank("".join(kept)), encoding="utf-8")
    return True


def _drop_defs(path: Path, names: list[str]) -> list[str]:
    """トップレベルの def / class を名前で消す。消せなかった名前を返す。

    ast で行範囲を取る。テキストのインデント推測だと、メソッドと同名の
    関数を取り違えてクラスの中身を削る事故が起きる（実際に起きた）。
    ``Class.method`` の形も受ける（メソッド1本だけを消したいときがある。
    `test_service_has_no_preliminary_sse` がそれ）。
    """
    import ast as _ast

    text = path.read_text(encoding="utf-8")
    tree = _ast.parse(text)
    targets = set(names)
    spans: list[tuple[int, int]] = []
    found: set[str] = set()

    def _span(node) -> tuple[int, int]:
        first = min([node.lineno] + [d.lineno for d in node.decorator_list])
        return first, node.end_lineno or node.lineno

    for node in tree.body:
        if isinstance(node, (_ast.ClassDef, _ast.FunctionDef, _ast.AsyncFunctionDef)) and node.name in targets:
            spans.append(_span(node))
            found.add(node.name)
        if isinstance(node, _ast.ClassDef):
            for child in node.body:
                if not isinstance(child, (_ast.ClassDef, _ast.FunctionDef, _ast.AsyncFunctionDef)):
                    continue
                dotted = f"{node.name}.{child.name}"
                if dotted in targets:
                    spans.append(_span(child))
                    found.add(dotted)

    if not spans:
        return list(names)

    lines = text.splitlines(keepends=True)
    drop: set[int] = set()
    for a, b in spans:
        # 1-indexed の行番号を 0-indexed に。直前の空行も1つ飲む。
        for ln in range(a - 1, b):
            drop.add(ln)
        if a - 2 >= 0 and not lines[a - 2].strip():
            drop.add(a - 2)

    kept = [ln for i, ln in enumerate(lines) if i not in drop]
    path.write_text(_drop_trailing_blank("".join(kept)), encoding="utf-8")
    return [n for n in names if n not in found]


def _drop_doc_endpoint(needle: str) -> bool:
    """`### GET /path` の節（次の見出しまで）を落とす。

    見出しは**完全一致**で探す。`/dashboard/{persona}` を部分一致にすると
    `/api/dashboard/{persona}` の節まで消し、実装に在るものが文書から
    消えて逆方向の drift になる。
    """
    lines = HTTP_DOC.read_text(encoding="utf-8").splitlines(keepends=True)
    head = f"### `GET {needle}`"
    start = next((i for i, ln in enumerate(lines) if ln.rstrip() == head), None)
    if start is None:
        return False
    end = len(lines)
    for i in range(start + 1, len(lines)):
        s = lines[i].rstrip()
        if s.startswith("### `") or s.startswith("## ") or s == "---":
            end = i
            break
    kept = lines[:start] + lines[end:]
    HTTP_DOC.write_text(_drop_trailing_blank("".join(kept)), encoding="utf-8")
    return True


def _drop_vitest_static_glob() -> bool:
    """vitest の include から旧 `static/` の glob を落とす。

    消えても vitest は落ちない（該当なしとして後回しされる）が、消えた
    ディレクトリを指したままだと、後から同じ名前で何か置いたときに
    黙って拾う。残骸を残さないために削る。
    """
    text = VITEST_CONFIG.read_text(encoding="utf-8")
    needle = "'nous/api/http/static/**/*.test.js', "
    if needle not in text:
        return False
    VITEST_CONFIG.write_text(text.replace(needle, ""), encoding="utf-8")
    return True


def _drop_route_registration(path: Path, needle: str) -> bool:
    """`mcp.custom_route("<needle>", ...)(handler)` の1行と、その handler の import 名を消す。

    needle は**経路全体**で照合する（`custom_route("<needle>"` の形で探す）。
    部分一致にすると `/dashboard/{persona}` が `/api/dashboard/{persona}` にも当たり、
    消してはいけないルートを静かに消す（実際にそうなった）。
    """
    lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
    target = f'custom_route("{needle}"'
    kept: list[str] = []
    handlers: list[str] = []
    for ln in lines:
        if target in ln:
            # `...)(get_chat_layout)` から名前を拾う。
            if ")(" in ln:
                handlers.append(ln.rsplit(")(", 1)[1].rstrip().rstrip(")").strip())
            continue
        kept.append(ln)
    if not handlers:
        return False
    # import 一覧からも外す（残すと F401 で ruff が落ちる）。
    drops = {f"{h}," for h in handlers}
    kept = [ln for ln in kept if ln.strip() not in drops]
    path.write_text("".join(kept), encoding="utf-8")
    return True


def check_reachable() -> list[str]:
    """旧パイプラインを消した後、本番の入口から到達できないモジュールを返す。

    テストだけが掴んでいるモジュールは、pytest が緑のまま**本番からは死んでいる**。
    試運転で `prompt.py` と `compress.py` がこれになり（推移的に `summarizer.py` と
    `trimmer.py` も）、テストは全部通った。直接の参照を数えるだけでは、
    `compress` を消さない限り `trimmer` が「参照あり」に見えて漏れる。
    だから到達性（推移閉包）で見る。

    対象は削ったディレクトリの中だけ。リポジトリ全体を見ると `nous/cli` のような
    入口も「誰にも import されない」で引っかかり、本当の異常が埋もれる。

    残骸は残骸として人間に渡す。黙って自動削除しない。`prompt.py` のように、
    テストが守っていて、しかも生きた経路がまだ受け取っていない振る舞いを持つ
    ファイルがあるため。
    """
    if not PIPELINE_DIR.exists():
        return []

    def modname(p: Path) -> str:
        parts = list(p.relative_to(ROOT).with_suffix("").parts)
        if parts[-1] == "__init__":
            parts = parts[:-1]
        return ".".join(parts)

    files = {p: modname(p) for p in sorted(PKG.rglob("*.py"))}
    by_mod = {m: p for p, m in files.items()}

    # モジュール → 直接の依存先モジュール
    edges: dict[str, set[str]] = {m: set() for m in by_mod}
    for path, mod in files.items():
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))
        except SyntaxError:
            continue
        pkg = mod.rsplit(".", 1)[0] if "." in mod else mod
        for node in ast.walk(tree):
            names: list[str] = []
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom):
                if node.level:
                    base = pkg.split(".")
                    base = base[: len(base) - (node.level - 1)] if node.level > 1 else base
                    src = ".".join(base + ([node.module] if node.module else []))
                else:
                    src = node.module or ""
                if src:
                    names = [src] + [f"{src}.{a.name}" for a in node.names]
            for name in names:
                cand = name
                while cand and cand not in by_mod:
                    cand = cand.rsplit(".", 1)[0] if "." in cand else ""
                if cand and cand != mod:
                    edges[mod].add(cand)

    # 本番の入口。`nous.main` が HTTP も MCP も組み上げる。
    roots = [m for m in ("nous.main",) if m in by_mod]
    reachable: set[str] = set()
    stack = list(roots)
    while stack:
        m = stack.pop()
        if m in reachable:
            continue
        reachable.add(m)
        stack.extend(edges[m] - reachable)

    pipeline_prefix = modname(PIPELINE_DIR) + "."
    orphans: list[str] = []
    for mod in sorted(by_mod):
        if not mod.startswith(pipeline_prefix) or mod in reachable:
            continue
        lines = len(by_mod[mod].read_text(encoding="utf-8").splitlines())
        orphans.append(f"{mod} ({lines} 行)")
    return orphans


# 旧画面を消した後、呼び元が1つも無くなる EP を列挙する。
#
# カード #203 には「旧専用ルーター約78EP を削除」と書いてあったが、実測すると
# 96 EP 中「旧画面だけが呼ぶ」ものは **3 件**しかなかった（→ `docs/ui-screens-parity.md`）。
# 78 は旧画面が呼ぶ EP の総数のようで、新画面も呼ぶものを含んでいた。
# 実際に消すべきなのは「新画面・Pi 拡張・スクリプトのどれからも呼ばれず、
# 旧画面からだけ呼ばれていたもの」だけで、それを人間の手で数えると必ずずれる。
#
# だから数える。`--apply` が消した直後に自分で実行し、残骸を出す。
def check_dead_endpoints() -> list[str]:
    """旧画面だけが呼んでいた EP を返す。

    「誰も呼ばない EP」ではなく、**旧画面が呼んでいたのに、旧画面を消すと
    誰も呼ばなくなる EP** を数える。この違いは大きい。前者を数えると
    `/api/orchestrator/tick` のように元から画面から呼ばれない運用用 EP や、
    未配線のまま残っている `import/preview` まで「今回の残骸」に見えて、
    関係ないものを片付ける羽目になる。

    判定は「登録されている EP の固定セグメントが、そのコーパスに順序どおり現れるか」。
    OpenAPI を起こさないのは、route 登録が `mcp.custom_route()` の直書きで
    FastAPI の app に乗っておらず、きれいな形で列挙できないため。

    テストは数えない。ここでテストを数えると、「誰も呼ばない EP」が
    「テストが呼ぶ EP」に見えて番人が黙る。
    """
    eps: list[tuple[str, str]] = []
    for p in PKG.rglob("*.py"):
        src = p.read_text(encoding="utf-8", errors="ignore")
        for m in re.finditer(r'custom_route\(\s*"([^"]+)"', src):
            eps.append((m.group(1), str(p.relative_to(ROOT))))

    def read_tree(root: Path) -> str:
        parts: list[str] = []
        if not root.exists():
            return ""
        for p in root.rglob("*"):
            if not p.is_file() or "node_modules" in p.parts:
                continue
            if p.suffix not in (".js", ".mjs", ".html", ".ts", ".py"):
                continue
            if str(p.relative_to(ROOT)).startswith("tests/"):
                continue
            if p.resolve() == ESCALATION_SCRIPT:
                # このスクリプト自身は EP のパスを**データとして**書いている
                # （`KEPT_ENDPOINTS` / `DEAD_ROUTES`）。数えると自分を呼び元に
                # 数えてしまい、全部「生きている」に見えて番人が黙る。
                continue
            try:
                parts.append(p.read_text(encoding="utf-8", errors="ignore"))
            except OSError:
                continue
        return "\n".join(parts)

    # 旧画面は「消される側」だが、呼び元の判定にはまだ要る（--check の時点で存在する）。
    # パスは ROOT から引く。モジュール定数（`STATIC`）を直に使うと、ROOT を
    # 差し替えたテストだけ別のツリーを見る。
    legacy = read_tree(ROOT / "nous" / "api" / "http" / "static") + read_tree(
        ROOT / "nous" / "api" / "http" / "sections"
    )
    # 生き残るコーパス。ここに無くて旧画面にあるものだけが残骸。
    live = "\n".join(
        [
            read_tree(ROOT / "nous" / "api" / "http" / "static-next"),
            read_tree(ROOT / "pi"),
            read_tree(ROOT / "scripts"),
        ]
    )

    def fixed_segments(path: str) -> list[str]:
        out = []
        for s in path.strip("/").split("/"):
            if not s or (s.startswith("{") and s.endswith("}")) or "$" in s:
                continue
            out.append(s)
        return out

    def called_by(corpus: str, segs: list[str]) -> bool:
        """セグメントが、1 回の呼び出しに収まる間隔で順序どおり現れるか。

        間隔を区切らないと `/api/personas/import/preview` が「`import` と
        `preview` という語がどこかにある」だけで呼ばれていることになる
        （実際にこの誤判定が出た）。かといって最初の一致だけを起点にすると、
        今度はコーパスの最初の `api` から探して見落とす（`/api/search/{persona}`
        で実際に起きた）。だから**起点の候補を全部試す**。

        完全一致が取れないのは、URL が `"/api/chat/" + persona + "/layout"` の
        ように継続・テンプレートで組み立てられるため。1 呼び出しの範囲は
        通常数十文字に収まるので、窓で切る。
        """
        window = 240
        first, rest = segs[0], segs[1:]
        from_pos = 0
        while True:
            i = corpus.find(first, from_pos)
            if i < 0:
                return False
            pos = i + len(first)
            ok = True
            for seg in rest:
                j = corpus.find(seg, pos)
                if j < 0 or j - pos > window:
                    ok = False
                    break
                pos = j + len(seg)
            if ok:
                return True
            from_pos = i + 1

    dead: list[str] = []
    seen: set[str] = set()
    for path, src in eps:
        if path in seen:
            continue
        seen.add(path)
        segs = fixed_segments(path)
        if not segs:
            continue
        if called_by(legacy, segs) and not called_by(live, segs):
            dead.append(f"{path}  ({src})")
    return dead


def undecided_endpoints(legacy_only: list[str], still_registered: set[str], kept: dict[str, str]) -> list[str]:
    """消す前に控えた EP のうち、まだ登録されていて理由も無いものを返す。

    `still_registered` を引数で受けるのは、これが「消した後の状態」を見る
    判定だから。`check_dead_endpoints()` は削除前しか意味を持たない。
    """
    return [line for line in legacy_only if line.split()[0] in still_registered and line.split()[0] not in kept]


def registered_endpoints() -> set[str]:
    """いま登録されている EP のパス集合。"""
    out: set[str] = set()
    for p in PKG.rglob("*.py"):
        src = p.read_text(encoding="utf-8", errors="ignore")
        for m in re.finditer(r'custom_route\(\s*"([^"]+)"', src):
            out.add(m.group(1))
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description="旧 /dashboard を削除する（不可逆）")
    ap.add_argument("--check", action="store_true", help="前提だけ検証する")
    ap.add_argument("--apply", action="store_true", help="実際に削除する")
    ap.add_argument("--measured", help="最後の parity 実測日 YYYY-MM-DD")
    ap.add_argument(
        "--waive-hold",
        metavar="REASON",
        help="保留を意図的に解除する（理由必須。出力とコミットに残す）",
    )
    ap.add_argument("--today", help="今日の日付（テスト用）")
    args = ap.parse_args()

    targets = [p for p in (STATIC, SECTIONS, DASHBOARD_PY) if p.exists()]
    print("消すもの:")
    for p in targets:
        n = sum(1 for _ in p.rglob("*")) if p.is_dir() else 1
        print(f"  {p.relative_to(ROOT)}  ({n} エントリ)")
    for p in ORPHAN_TESTS:
        if p.exists():
            print(f"  {p.relative_to(ROOT)}")
    for rel, names in PARTIAL_TESTS:
        if (ROOT / rel).exists():
            print(f"  {rel}: {', '.join(names)}")

    pipe_targets = [p for p in PIPELINE_TARGETS if p.exists()]
    print("消すもの（旧パイプライン）:")
    for p in pipe_targets:
        n = len(p.read_text(encoding="utf-8").splitlines())
        print(f"  {p.relative_to(ROOT)}  ({n} 行)")
    for doc_line in PIPELINE_DEAD_DEFS:
        print(f"  {SERVICE_PY.relative_to(ROOT)}: {', '.join(doc_line)}")
    for p in PIPELINE_ORPHAN_TESTS:
        if p.exists():
            print(f"  {p.relative_to(ROOT)}")

    if not args.apply:
        if args.check:
            check_parity()
            check_hold(args.measured, args.today, args.waive_hold)
            check_clean()
        print("\n--apply を付けると実行する（今は何もしていない）")
        return 0

    check_parity()
    check_hold(args.measured, args.today, args.waive_hold)
    check_clean()

    # 消す**前に**控える。`static/` を消した後では「旧画面が呼んでいた」が
    # 判定できず、番人が空振りする（実際に空振りしていた——--apply の末尾で
    # 数えても、旧画面が無いので全部「呼ばれていない」になり、常に 0 件）。
    legacy_only_eps = check_dead_endpoints()

    r = subprocess.run(
        ["git", "rm", "-r", "-q", "--ignore-unmatch", *[str(p.relative_to(ROOT)) for p in targets]],
        capture_output=True,
        text=True,
        cwd=ROOT,
    )
    if r.returncode != 0:
        _fail(f"git rm が失敗した: {r.stderr[:800]}")
    # `git rm -r` は**追跡下**のファイルしか消さない。`static/node_modules` は
    # .gitignore 下にあるので残り、ディレクトリごと生きたままになる——そのせいで
    # 「削除済み」を見る番人の `STATIC.exists()` が真を返し続けた（試運転で発覚）。
    # 宣言した対象は丸ごと消す。
    for p in targets:
        if p.is_dir():
            try:
                shutil.rmtree(p)
            except OSError as exc:
                _fail(f"{p.relative_to(ROOT)} を消せない: {exc}")

    for p in ORPHAN_TESTS:
        if p.exists():
            subprocess.run(["git", "rm", "-q", str(p.relative_to(ROOT))], cwd=ROOT, check=True)
    for rel, needle in DEAD_IMPORTS:
        path = ROOT / rel
        if not path.exists():
            continue
        if not _drop_import_line(path, needle):
            print(f"  注意: {rel} に {needle!r} が無い（既に消えている？）")
    for rel, name in DEAD_CONSTANTS:
        path = ROOT / rel
        if not path.exists():
            continue
        if not _drop_constant(path, name):
            print(f"  注意: {rel} に {name} が無い（既に消えている？）")
    for rel, names in PARTIAL_TESTS:
        path = ROOT / rel
        if not path.exists():
            continue
        for name in names:
            missing = _drop_defs(path, [name])
            if missing:
                print(f"  注意: {rel} の {name} が見当たらない（既に無い？）")
    for handler_file, handler_names, route_file, needle in DEAD_ROUTES:
        rp = ROOT / route_file
        if not rp.exists():
            continue
        if not _drop_route_registration(rp, needle):
            print(f"  注意: {route_file} に {needle} の登録が無い")
        hp = ROOT / handler_file
        if hp.exists():
            missing = _drop_defs(hp, handler_names)
            for name in missing:
                print(f"  注意: {handler_file} に {name} が無い")

    # 消したルートの doc を落とす。残すと docs drift が「文書にあるが実装に無い」
    # で落ちる（削除後の状態が赤になる）。試運転で実際に 2 件残った。
    for needle in DOC_DROP_ENDPOINTS:
        if not _drop_doc_endpoint(needle):
            print(f"  注意: {HTTP_DOC.name} に {needle} の節が無い")
    if not _drop_vitest_static_glob():
        print(f"  注意: {VITEST_CONFIG.name} に旧 static の glob が無い")

    # ── 旧パイプライン。上の画面側と同じゲート・同じ保留で、この1回で消す ──
    r = subprocess.run(
        ["git", "rm", "-q", "--ignore-unmatch", *[str(p.relative_to(ROOT)) for p in pipe_targets]],
        capture_output=True,
        text=True,
        cwd=ROOT,
    )
    if r.returncode != 0:
        _fail(f"git rm（パイプライン）が失敗した: {r.stderr[:800]}")
    for p in PIPELINE_ORPHAN_TESTS:
        if p.exists():
            subprocess.run(["git", "rm", "-q", str(p.relative_to(ROOT))], cwd=ROOT, check=True)
    for old, new in PIPELINE_TEXT_EDITS:
        if not _apply_text_edit(SERVICE_PY, old, new):
            print(f"  注意: {SERVICE_PY.relative_to(ROOT)} に置換対象が無い（既に `chat()` は呼ばれていない？）")
    for names in PIPELINE_DEAD_DEFS:
        for name in _drop_defs(SERVICE_PY, names):
            print(f"  注意: {SERVICE_PY.relative_to(ROOT)} に {name} が無い")
    for name in PIPELINE_DEAD_CONSTANTS:
        if not _drop_constant(SERVICE_PY, name):
            print(f"  注意: {SERVICE_PY.relative_to(ROOT)} に {name} が無い")
    for rel, names in PIPELINE_PARTIAL_TESTS:
        path = ROOT / rel
        if not path.exists():
            continue
        for name in names:
            for undropped in _drop_defs(path, [name]):
                print(f"  注意: {rel} の {undropped} が見当たらない")
    for rel, needle in PIPELINE_CONFTESTS:
        path = ROOT / rel
        if path.exists() and not _drop_lines_containing(path, needle):
            print(f"  注意: {rel} に {needle} の行が無い")
    conftest_path = ROOT / PIPELINE_CONFTEST_APPEND[0]
    if conftest_path.exists() and "_stub_pi_turns" not in conftest_path.read_text(encoding="utf-8"):
        with conftest_path.open("a", encoding="utf-8") as fh:
            fh.write(PIPELINE_CONFTEST_APPEND[1])
    for path, old, new in PIPELINE_DOC_EDITS:
        if not _apply_text_edit(path, old, new):
            print(f"  注意: {path.relative_to(ROOT)} に旧経路の記述が無い")

    # 自ら検証する。壊れたツリーを「消した」と言って残さない。
    # まず機械的に直せるもの（消した import の残骸・並び順）を直す。
    # 消す前の repo は ruff クリーンなので、ここで変わるのは自分の編集の跡だけ。
    subprocess.run(
        [sys.executable, "-m", "ruff", "check", "--fix", "-q", "nous", "tests", "scripts"],
        capture_output=True,
        text=True,
        cwd=ROOT,
    )

    print("\n検証中（collect / ruff / 全ルートの HTTP）…")
    problems: list[str] = []
    for suite in ("tests/unit", "tests/integration"):
        c = subprocess.run(
            [sys.executable, "-m", "pytest", suite, "--collect-only", "-q"],
            capture_output=True,
            text=True,
            cwd=ROOT,
        )
        if c.returncode != 0:
            problems.append(f"{suite} が collect できない:\n" + (c.stdout or "")[-3000:])
    r2 = subprocess.run(
        [sys.executable, "-m", "ruff", "check", "nous", "tests", "scripts"],
        capture_output=True,
        text=True,
        cwd=ROOT,
    )
    if r2.returncode != 0:
        problems.append("ruff が落ちる:\n" + (r2.stdout or "")[-2000:])

    # HTTP。`pytest` では足りない: 旧画面を叩いていたテストは旧画面と一緒に
    # 消えるので、消えたテストは二度と守ってくれない。登録されているルート
    # そのものを叩く。関数内 import の消し残しはここでしか見つからない
    # （実際に `/dashboard/{persona}` が 500 のまま pytest は緑だった）。
    s = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "smoke_http.py")],
        capture_output=True,
        text=True,
        cwd=ROOT,
    )
    if s.returncode != 0:
        problems.append("HTTP が 5xx を返す:\n" + (s.stdout or "")[-2000:])

    if problems:
        print("\n消したが、まだ緑ではない:")
        for prob in problems:
            print(f"  - {prob}")
        print("\n（削除自体は済んでいる。上のエラーを直すこと）")
        return 1

    print("OK: collect も ruff も HTTP も通った。次にやること:")
    print("  .venv/bin/python -m pytest tests/unit -q")
    print("  .venv/bin/python -m pytest tests/integration -q")
    print("  ./node_modules/.bin/vitest run")
    print("  実ブラウザで / と 0 人環境を確認（tests/e2e/next-verify.mjs）")

    # 旧経路を消したのに、テストだけが掴んで本番からは死んでいるものを列挙する。
    # ここが空になって初めて「旧コードが消えた」と言える。黙って自動削除はしない。
    orphans = check_reachable()
    if orphans:
        # ここで 0 を返すと「消した」という嘘になる。旧経路を消しても本番入口から
        # 到達できないモジュールが残っていれば、カードの完了条件（旧コードが消え）は
        # 満たされていない。試運転では 4 本 719 行が黙って残り、exit 0 だった。
        print("\nNG: 本番から到達できないモジュールが残っている（消すか、使うか決める）:")
        for line in orphans:
            print(f"  - {line}")
        print(
            "\n  テストが緑でも、それらは本番で一度も実行されない。\n"
            "  一括削除すると、テストが守っている振る舞いまで一緒に消える。\n"
            "  1 本ずつ「生きた経路が受け取っているか」を確かめて `PIPELINE_TARGETS`\n"
            "  に入れるか、受取先を書いて除外すること。"
        )
        return 1

    print("OK: 旧パイプラインのディレクトリに、本番から到達できないモジュールは無い")

    # EP も同じことを確かめる。画面を消しても、その画面だけが呼んでいた
    # EP はサーバー側に残る。モジュールの到達性だけ見ていると、この残骸は
    # 「登録されているが誰も呼ばない」状態で静かに生き続ける。
    # 消す前に控えた「旧画面だけが呼んでいた EP」を、消した後の状態と突き合わせる。
    # 残っているなら、それは (a) 消し忘れ か (b) 理由を書かずに残したか。
    dead_eps = undecided_endpoints(legacy_only_eps, registered_endpoints(), KEPT_ENDPOINTS)
    if dead_eps:
        print("\nNG: 旧画面だけが呼んでいた EP が残っている（消すか、`KEPT_ENDPOINTS` に理由を書く）:")
        for line in dead_eps:
            print(f"  - {line}")
        print(
            "\n  外部クライアント・将来の画面のために残すなら、それでよい。\n"
            "  ただし「消し忘れ」と「意図して残した」が見分けられなくなるので、\n"
            "  `KEPT_ENDPOINTS`（このファイル）に理由を1行書くこと。"
        )
        return 1

    kept = [line for line in legacy_only_eps if line.split()[0] in KEPT_ENDPOINTS]
    print(
        f"OK: 旧画面だけが呼んでいた EP {len(legacy_only_eps)} 本は、消したか理由つきで残した（残した: {len(kept)} 本）"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
