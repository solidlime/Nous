# Nous 独自カンバン（#251）

2026-12-06。開発タブのカンバン枠（`nous/api/http/static-next/tabs/dev.js:373`）を実データに繋ぎ、
同じボードを MCP ツールからも触れるようにする。pi 側の `~/.pi/kanban` には依存しない。

## 決定（ルアン・メェイ事前審査 2026-12-06 の指摘を反映）

1. **保存は全ペルソナ共通の 1 ファイル** `{DATA_ROOT}/runtime/kanban.sqlite`。
   既存の `SQLiteConnection` はペルソナ別なので使わない。`nous/services/orchestrator.py` の
   `ledger_path()` / `get_ledger()` と同じ作り（`threading.local` + WAL + busy_timeout）。
2. **ボード表は作らない。** `project` 文字列がボードの不変キー。表示名や並び順が要るようになったら
   同じキーのメタ表を足す。
3. **project の正規化はサービス層に 1 つだけ置く**（`normalize_project`）。`foo_bar` と `foo-bar` は
   別プロジェクト。HTTP も MCP も必ずこれを通す。
4. **列は3つ固定** `todo` / `doing` / `done`。`CHECK` 制約で縛る。列追加が要件になった時点で
   データを保持する migration を入れる。
5. **ID は AUTOINCREMENT。** 削除後に ID を再利用すると、古い画面の操作が別カードに当たる。
6. **更新と移動は同じ関数**（`update(project, card_id, col=...)`）。MCP も `kanban_move` は
   `kanban_update` と同じサービス関数を呼ぶ。
7. **UI は ← → ボタン**。移動先をラベルに出し、送信中は無効化、成功後だけ再描画。ドラッグはやらない。

## サービス層 `nous/services/kanban.py`

```python
COLUMNS = ("todo", "doing", "done")

def normalize_project(slug: str) -> str      # strip().lower()、[a-z0-9._-]+ のみ、空/不正は ValueError
def kanban_path() -> Path                    # {DATA_ROOT}/runtime/kanban.sqlite
def get_board(path: str | Path | None = None) -> KanbanBoard   # プロセス内キャッシュ（orchestrator.get_ledger と同型）
def reset_board_cache() -> None              # テスト用

class KanbanBoard:
    def list(self, project: str) -> dict[str, list[dict]]     # 3列ぶん。空の列も含む
    def add(self, project, body, col="todo", priority=0, labels="") -> dict
    def update(self, project, card_id, *, body=None, col=None, priority=None, labels=None) -> dict
    def remove(self, project, card_id) -> bool
    def close(self) -> None
```

card の形: `{"id": int, "body": str, "col": str, "priority": int, "labels": str,
"created_at": str, "updated_at": str}`。時刻は ISO8601（`nous.domain.shared.time_utils.get_now`）。

DDL:

```sql
CREATE TABLE IF NOT EXISTS kanban_cards (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project TEXT NOT NULL,
    body TEXT NOT NULL,
    col TEXT NOT NULL CHECK (col IN ('todo','doing','done')),
    priority INTEGER NOT NULL DEFAULT 0,
    labels TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_kanban_board ON kanban_cards (project, col, priority DESC, id);
```

`update` は該当行が無ければ `KeyError`、`col` が語彙外なら `ValueError`、`body` が空文字なら `ValueError`。
`remove` は消せたら True、無ければ False。

## HTTP `nous/api/http/routers/kanban.py`

`register_kanban_routes(mcp)` 形式（既存の `routers/inbox.py` と同じ）。`routers/__init__.py` と
`routes.py` に登録を足す。

| メソッド | パス | 本文 | 応答 |
|---|---|---|---|
| GET | `/api/kanban/{project}` | — | `{"project": str, "columns": {"todo": [...], "doing": [...], "done": [...]}}` |
| POST | `/api/kanban/{project}/cards` | `{"body": str, "col"?: str, "priority"?: int, "labels"?: str}` | `{"card": {...}}` 201 |
| PUT | `/api/kanban/{project}/cards/{card_id}` | 部分更新（`body` / `col` / `priority` / `labels`） | `{"card": {...}}` |
| DELETE | `/api/kanban/{project}/cards/{card_id}` | — | `{"removed": true}` |

エラーは `api_error()`（`nous/api/http/errors.py`）で 400（語彙外・空本文）/ 404（カード無し）/ 500。
認証は `PersonaMiddleware` が `/api/*` を横断して見るので、ルータ側では何もしない。

## MCP `nous/api/mcp/_tools_kanban.py` + `tools.py`

| ツール | 引数 |
|---|---|
| `kanban_list` | `project` |
| `kanban_add` | `project`, `body`, `col="todo"`, `priority=0`, `labels=""` |
| `kanban_update` | `project`, `card_id`, `body=None`, `priority=None`, `labels=None` |
| `kanban_move` | `project`, `card_id`, `col` |
| `kanban_remove` | `project`, `card_id` |

- 実体は `_tool_kanban_*(ctx, persona, ...)`、帰りは `tool_ok` / `tool_error`（`_envelope.py`）。
- `tools.py` の `TOOL_DISPATCH` に 5 本足す（足し忘れると builtin 委譲が静かに `Unknown tool` になる）。
- `nous/domain/tools/registry.py` の `TOOL_SPECS` にも 5 本宣言する（`tests/parity/test_tool_contract_registry.py` が強制）。

## UI `nous/api/http/static-next/tabs/dev.js`

`kanbanPanel()` を差し替える。

- project 入力（既定は `state.project || "nous"`、変更は `localStorage["nous.kanban.project"]` に保存）
- `GET /api/kanban/{project}` を引いて 3 列を描く。カードは `.kcard` に `.title`（body）と
  `.meta`（`#id` / labels / `!priority`）。
- 各カードに `←` `→` ボタン。送信中は `disabled`、成功したら取り直す。失敗は `.muted` にエラー文。
- 空の列は「空」を `.muted` で出す。API が落ちたら理由を出す（黙って空にしない）。

## 検証

- サービス: 正規化・追加・移動・削除・列語彙外・空本文・存在しない id の単体テスト。
- HTTP: 4 エンドポイントの往復（`tests/unit/...` の既存ルータテストの作法に合わせる）。
- MCP: 5 ツールの正常系 + エラー系。
- UI: `dev.test.js` の実マウントで、cards が描画され、`→` 押下で `PUT` が飛ぶこと。
- 実ブラウザで開発タブを開き、追加→移動→削除を 1 周する（本番は `nas:26262`）。

## やらないこと

- カスタム列、カードの並べ替え（ドラッグ）、担当者・期限、ボードのメタ情報。
- pi の `~/.pi/kanban` との同期。
