# イメージのタグ運用と切り戻し

Nous のイメージタグがどう増え、どう戻すかの決まり。事故のたびに「どのタグが本物か」を
調べ直さないために書いておく。

## タグの種類

| タグ | 意味 | 備考 |
|---|---|---|
| `latest` | **作業タグの 1 つ**。ビルドの既定の行き先 | 本番が使っているとは限らない（下記） |
| `s5-next` / `s6-next` / `s7-next` | フェーズの検証タグ | 検証中の版 |
| `<commit sha>` の先頭 8 桁（`e9bdf88f` など） | 不変。特定の版を指す | 追跡と切り戻しに使う |

**選ぶのは `NOUS_IMAGE_TAG` ひとつ。** `docker-compose.yml` の `nous` と `sandbox-manager` は
どちらも `image: ghcr.io/solidlime/nous:${NOUS_IMAGE_TAG:-latest}` を参照するので、
この 1 変数で両方が一緒に動く。片方だけ古い版で動く状態は作らない
（manager と nous の API が食い違うと sandbox の起動が失敗する）。

## 現在の状態（2026-12-05 時点の実測）

| スタック | `NOUS_IMAGE_TAG` | 実際のイメージ | revision ラベル |
|---|---|---|---|
| 37 `nous`（本番） | `s8-e90df119` | `ghcr.io/solidlime/nous:s8-e90df119` | `e90df119`（2026-12-04T13:05Z ビルド） |
| 83 `nous-s6test-v2` | `s8-4e2bd83c` | `ghcr.io/solidlime/nous:s8-4e2bd83c` | `4e2bd83c`（2026-12-04T11:57Z ビルド） |

**本番は `latest` ではない。** なので「`latest` を push したから本番が更新される」ことはない。
逆に言えば、`latest` は今どのスタックの正でもない。

**版は `/health.build` でしか分からない。** イメージのビルド日時や `NOUS_IMAGE_TAG` は
「何を動かすつもりだったか」であって「何が動いているか」ではない。2026-12-04 に
本番が 4 世代前のイメージのまま動いていた（`NOUS_CHAT_BACKEND=pi` なのに Pi 経路が
一度も走っていない）のは、確認する口が無かったから。配備のたびに
`scripts/verify_deploy.py --expect-sha <sha>` を通す。

ノード上のタグ（2026-12-02 実測）:

```text
ghcr.io/solidlime/nous:e9bdf88f  sha256:f2c6344f...  1時間前
ghcr.io/solidlime/nous:s7-1c     sha256:a0a630bb...  3時間前
ghcr.io/solidlime/nous:s7-1b     sha256:d790fbf5...  5時間前
ghcr.io/solidlime/nous:s7-1      sha256:88622c9b...  6時間前
ghcr.io/solidlime/nous:s6-next   sha256:a4d59afd...  8時間前
ghcr.io/solidlime/nous:latest    sha256:e87ae1e0...  9時間前
ghcr.io/solidlime/nous:s5-next   sha256:8baf6740...  37時間前  ← 本番
```

`s7-1` / `s7-1b` / `s7-1c` のように、**同じフェーズで連番のタグが増える**。
これは検証のやり直しのたびにタグを切っているため。連番タグは使い捨てで、
参照が終わったら消す（下記「掃除」）。

## タグは動く。digest は動かない

```bash
docker inspect nous --format '{{.Config.Image}} {{index .RepoDigests 0}}'
crane digest ghcr.io/solidlime/nous:s5-next
```

`*` タグは同じ名前のまま中身が変わる。**何が動いていたかを後から特定するには digest か
commit sha しかない。** 実際 `nous` コンテナのラベルには
`org.opencontainers.image.revision=c609e83926662d5e05f01be3699a1a224f0643fc` と
`org.opencontainers.image.created=2026-11-30T23:10:22.494Z` が残っていて、
これで「その時ビルドした commit」を辿れる。

## 切り戻し

**env 1 個で戻す。** `NOUS_IMAGE_TAG` を前の値（commit sha が最も確実）に変えて再デプロイする。

```bash
# 1. 直前の版を知る（コンテナのラベル、または GHCR のタグ一覧）
docker inspect nous --format '{{index .Config.Labels "org.opencontainers.image.revision"}}'
crane ls ghcr.io/solidlime/nous | tail -20

# 2. Portainer で NOUS_IMAGE_TAG を差し替えて再デプロイ
#    portainer_stack_update(stack_id=37, env={"NOUS_IMAGE_TAG": "<旧sha>"}, pull_image=True)

# 3. 確認
docker inspect nous --format '{{.Config.Image}}'
```

`pull_image=True` を忘れると、ノードにある古いイメージがそのまま使われる。

DB のスキーマ変更が入った版から戻す場合は、**戻す前にバックアップを取る**。
migration を伴う変更は前方互換ではないので、イメージを戻しても DB は戻らない。

## タグを動かすときの手順

1. `s?-next` または commit sha でテストスタック（83）に配り、実測で検証する
2. 検証が通った commit sha を `NOUS_IMAGE_TAG` に入れてスタック 37 を更新する
3. デプロイ後、コンテナのラベル `revision` が期待した commit であることを確認する
4. `/health` の `build` が期待した commit と一致することを確認する（下記）

### `/health` が動いている版を返す（2026-12-04 追加）

```bash
curl -s http://<host>:26262/health | jq .build
git rev-parse HEAD | cut -c1-12
```

`build` は `docker.yml` が `--build-arg NOUS_BUILD_SHA=${{ github.sha }}` で焼いた値。
ローカルビルドなどで渡されない場合は `unknown`。

**なぜ足したか**: 2026-12-04 まで、本番スタックは `NOUS_CHAT_BACKEND=pi` なのに
**11-30 ビルドのイメージ**が動いていた。そのコミット `c609e839` は
`832d15fd`（`#199`、バックエンド選択を `turn_events` に一本化）の**祖先**なので、
自発ターンは `ChatService().chat()` を直に呼び、旧パイプラインに落ちていた。
本番ログ 7 日間で `pi rpc started` は **0 件**、`POST /api/chat` も 0 件、
一方 `PromptBuildStep`（旧経路）が30分おきに出続けていた。

見つけられなかった理由は単純で、**実行中のプロセスに版を尋ねる口が無かった**から。
ラベルはビルド時の情報で、動いているプロセスが読めるものではなかった。

`scripts/verify_deploy.py` は `--expect-sha` を渡すと、この `build` を照合して
古ければ **fail する**（`unknown` も「判定不能」として fail。通すと同じ見落としが再発する）。

`--url` を渡すと 1 ターン実際に回し、**投入前から増えた分**のセッション JSONL に
nous の道具呼び出し（`mcp__nous__*`）があるかも見る。「版が合っている」と
「ターンが回る」は別のことなので、両方確かめる。

```bash
python3.12 /app/scripts/verify_deploy.py \
    --url http://127.0.0.1:26262 --persona herta \
    --expect-sha "$(git rev-parse HEAD)"
```

### 承認ゲートが pi 側で効いているか（2026-12-04 実測）

版とターンだけでは足りない。**道具が本当に止まるか**は別に踏む。まずテストスタック 83 で
`bash` を要求するターンを回し、`GET /api/chat/herta/events` を購読して確かめた:

```text
data: {"type": "tool_call", "name": "bash", "input": {"command": "echo approval-probe"}}
data: {"type": "dialog_request", "method": "confirm", "title": "実行してよい？ bash", ...}
```

- `POST /api/chat/herta/dialog` に `{"id": ..., "confirmed": true}` → 道具が実行され、
  ターンの返答が `approval-probe` になった
- 同じ手順で `confirmed: false` → 道具は実行されず、pi 側の結果は
  **「ユーザーが承認しなかった（bash）」**。ターンは止まらず、拒否を踏まえて答える

つまり `approval-gate.ts` は pi 経路で**発火し、両方向とも正しく効く**。
（`tool_file_deny_*` / `tool_file_allow_*` という設定名はこのリポジトリには存在しない。
ファイル道具の関門はこの承認ゲートが担う。）

**本番（スタック 37 / `s8-e90df119`）でも同じ2方向を踏んだ**（2026-12-04 13:55 UTC）:

- 拒否側: `id -u` を bash で要求 → `dialog_request` が `confirm` で出る → 誰も答えない
  → `pi rpc dialog timeout persona=herta method=confirm`（橋の既定 120 秒）→ 道具は
  実行されず、ターンは「実行が拒否された」と答えて完走した。**応答なしは deny** が本番でも成立。
- 許可側: `echo ALLOW_OK_42` を要求 → SSE で `dialog_request` を受け、
  `POST /api/chat/herta/dialog {"id":..., "confirmed": true}` → `{"resolved":true}` →
  道具が実行され、ターンの返答が `ALLOW_OK_42` になった。

「危険な道具が止まる」と「版が新しい」は別の性質なので、配備のたびに両方踏む。

### Pi 経路が受け取っていない静的プロンプト（2026-12-04 実測・未解決）

旧 `PromptBuildStep`（`nous/application/chat/pipeline/prompt.py`）は system プロンプトに
次の静的ブロックを積む: `TOOL_USAGE_GUIDELINES` / `PRECEDENCE_BLOCK`（指示の優先順位）/
`CHARACTER_ADHERENCE_BLOCK`（キャラ厳守）/ スキル一覧・発動中スキル本文 / `them` ブロック。

**Pi 経路は `PromptBuildStep` を呼ばない。** `_pi_turn_events` は
`agent.yaml` の `system_prompt` を `APPEND_SYSTEM.md` へ写すだけで
（`pi_rpc_bridge.py:443` `_sync_persona_prompt`）、本番 herta の `agent.yaml` は
**3行**（`あなたはヘルタ。観測と記録を担う。`）しか持たない。

つまり上記のブロックは、旧経路を消す前から**本番の Pi 経路では一度も適用されていない**。
これは削除の可否ではなく、既に起きている欠落として扱う。
`retire_legacy_dashboard.py` の到達性検査は `prompt.py` をこの理由で「残骸」として
報告するが、自動削除はしない（テストが守っている振る舞いが本番に届いていないため）。

移植するか捨てるかを決めるまで、`prompt.py` は消さない。

`latest` を本番の正として使わない。ビルドのたびに `latest` が動くと、
「今動いているのは何か」が誰にも分からなくなる。実際 2026-12-02 時点で
本番は `s5-next`、テストは commit sha を指しており、`latest` は誰も参照していない。

## 掃除

使わなくなった `s?-next` は GHCR に残り続ける。四半期に一度、
`crane ls` で一覧を出し、本番・テストが参照していないタグを消す。
**commit sha タグは消さない**（切り戻し先が無くなる）。
