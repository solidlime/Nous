# 日記をペルソナ本人の一人称で書かせる（2026-12-10）

## 問題
`journal-YYYY-MM-DD` の本文に「ヘルタと〇〇が…」のような三人称の記述が出る。日記は本人が書くものなのに、書いているのが外部の記録者になっている。

## 原因（コードで確認済み）
1. `nous/application/wiki/journal_prompts.py:26` — プロンプトの枠が「あなたは日記を書く**記録係**です」。本人ではない。
   一人称で書けという指示は無く、「本人の口調」指定は `## 感想` の 1 行だけ。
2. `nous/application/wiki/journal_helpers.py:208` — 営みの 1 行が `user_text` と `assistant_text` を ` / ` で連結したもの。
   どちらが誰の発話かプロンプトに書いていないので、モデルは外側から「ヘルタと〇〇」と語る。
3. `nous/application/chat/memory_prompts.py:44` — 記憶は「一人称視点で記録する」と指示しているが、実際は
   「ヘルタは〜した」の三人称で保存される。日記の材料の時点で三人称。

## 変更（プロンプトのみ。ロジック・スキーマ・API は変えない）
- `_JOURNAL_PROMPT` の枠を「{persona} 本人」に変える。
- 一人称規則を明示: 自分は「私」、地の文で自分の名前を使わない。相手の名前・呼び方は材料のまま。
- 材料の記憶が三人称で書かれていても、そのまま写さず自分の視点に直す。
- 営みの行の ` / ` が「前半=相手 / 後半=私」であることを明記する。
- `## 活動` / `## 感想` の「本人」を「私」に揃える。
- `_build_journal_prompt` に `persona` を渡す（既定は空文字 → フォールバック表記）。

## 影響範囲
- `nous/application/wiki/journal_prompts.py`（文言）
- `nous/application/wiki/journal.py`（`_build_journal_prompt` の引数と `_compile_journal` の呼び出し）
- `tests/unit/test_wiki_worker.py`（`日記を書く記録係` を探している箇所、一人称規則の assert 追加）
- 全ペルソナ共通。既存ページは書き換えない（次に書いた日から一人称になる）。

## 検証
- `uv run pytest tests/unit/test_wiki_worker.py -q`
- `uv run ruff check . && uv run ruff format --check .` / `make typecheck`
- ルアン・メェイ REVIEW（PASS 以外は BLOCK）

## デプロイ
1. `main` へ push → GitHub Actions `docker.yml` が `ghcr.io/solidlime/nous:latest` を build & push。
2. CI 緑を確認後、Portainer stack `nous`（id 37 / endpoint 2）を `pull_image=true` で redeploy。
3. `make verify-deploy`（拡張が agentDir に居るか + 道具がモデルへ渡ったか）。
4. 次の日記サイクル（既定 23:00 JST）で `## 活動` が一人称になったことを実ページで確認する。

## やらないこと
- 記憶抽出側（`memory_prompts.py`）の三人称問題は直さない。日記側で吸収する。別件として起票する。
- 既存の日記ページの書き換え、見出し構造の変更。
