/* 設定タブ。7セクション（一般/モデル/Wiki/チャット/スキル/プラグイン/システム）。
 * 正本は /api/settings（読み取り）と PUT /api/settings（書き込み）。
 * ペルソナ別のチャット設定だけは別系統（/api/personas/{persona}/config）。
 *
 * 形: { <section>: { <key>: {value, default_value, source, hot_reload, description} } }
 * セクション名をタブへ寄せる。未知のセクションは「システム」に入れる（取りこぼさない）。
 * 表示名・説明は lib/settings-ja.js が持つ（API は英語の description しか返さない）。
 *
 * S8 で書き込みを足した（#219）。以前は表示だけで、値を変える口が新画面に無かった。
 * 保存は 1 フィールド単位。フォーム全体を送ると、触っていない項目まで
 * 巻き戻す事故が起きるため。
 */
import { openAgentSettings } from "../lib/agent-settings.js";
import { mcpSection } from "../lib/mcp-servers.js";
import { mainName, roleSuffix } from "../lib/chatmsg.js";
import { confirmAction } from "../lib/confirm.js";
import { del, el, get, post, put, render, state } from "../lib/core.js";
import { attachTablist } from "../lib/tablist.js";
import { SETTING_CHOICES, SOURCE_LABELS, chatDesc, chatLabel, sectionLabel, settingDesc, settingLabel } from "../lib/settings-ja.js";

const SECTIONS = [
  { id: "general", label: "一般", groups: ["general", "server", "cors", "mcp_security"] },
  { id: "approval", label: "承認", groups: [] },
  { id: "model", label: "モデル", groups: ["embedding", "reranker", "qdrant", "api_keys", "memory_enrichment", "search", "memory"] },
  { id: "wiki", label: "Wiki", groups: ["wiki"] },
  { id: "chat", label: "チャット", groups: [] },
  { id: "agents", label: "エージェント", groups: [] },
  { id: "skills", label: "スキル", groups: [] },
  { id: "mcp", label: "MCP", groups: [] },
  { id: "plugins", label: "プラグイン", groups: ["plugin"] },
  { id: "system", label: "システム", groups: ["irodori", "workers"] },
];

function groupOf(section) {
  const hit = SECTIONS.find((s) => s.groups.includes(section));
  return hit ? hit.id : "system";
}

/** 入力の生値を、サーバーが期待する型へ寄せる。 */
export function coerce(ctl, value) {
  if (ctl.type === "checkbox") return ctl.checked;
  if (ctl.type === "number") {
    const n = Number(value);
    return Number.isFinite(n) ? n : value;
  }
  // 壊れた JSON は例外にする。サーバーはリスト設定に文字列が来るとカンマ区切り
  // として受理するので、原文を送ると壊れた値が通ってしまう。
  if (ctl.dataset.json === "1") return JSON.parse(value);
  return value;
}

/** マスクが残っているか。object/array は再帰で見る。
 * 実 API のマスクは2形だけ: ルート設定の "***"（runtime_config.py）と、
 * チャット/ヘッダーの 頭4文字 + "****"（chat_config.py の _mask_secret_str）。
 * "***" 以外の形を足すと cors.allowed_origins の ["*"] のような正当値を巻き込む。 */
export function isMaskValue(v) {
  if (typeof v === "string") return v === "***" || /\*{4}$/.test(v);
  if (Array.isArray(v)) return v.some(isMaskValue);
  if (v && typeof v === "object") return Object.values(v).some(isMaskValue);
  return false;
}

/** 元の JSON のマスク葉が保存後も同じ位置・同じ値で残っているか。
 * 消えた/星を削った値を送ると、サーバーは **** 終わりしか復元しないので鍵が壊れる。 */
function masksLost(orig, next) {
  if (typeof orig === "string") return isMaskValue(orig) && next !== orig;
  if (Array.isArray(orig)) return !Array.isArray(next) || orig.some((v, i) => masksLost(v, next[i]));
  if (orig && typeof orig === "object")
    return !next || typeof next !== "object" || Object.entries(orig).some(([k, v]) => masksLost(v, next[k]));
  return false;
}

/** サーバーの is_secret_field と同じ規則（chat_config.py）。 */
function isSecretKey(k) {
  return k === "api_key" || k.endsWith("_api_key");
}

/** 元の値と保存しようとした値の形が揃っているか。list 注釈のフィールドに文字列を
 * 送るとサーバーがカンマ区切りで受理し、["[]"] のような壊れた値が残る。 */
function sameShape(orig, next) {
  if (Array.isArray(orig)) return Array.isArray(next);
  return typeof next === "object" && next !== null && !Array.isArray(next);
}

const SAME = (a, b) => JSON.stringify(a) === JSON.stringify(b);

/* 進行中の保存の台帳（uid -> { promise, result }）。保存の応答が返る前に画面を往復すると、
 * サーバーは保存前の値を返すので、鍵の無い古い配列から行が作り直され、次の保存で
 * 鍵が消える。読む側は保存が片付くのを待ち、行を作り直す側は同じ uid の保存が終わるまで
 * 保存ボタンを無効にする。result は応答後にその行の入力欄を権威値へ同期するために運ぶ。 */
const inflight = new Map();

/** 進行中の保存が片付くまで待つ。 */
function settleSaves() {
  return Promise.allSettled([...inflight.values()].map((e) => e.promise));
}

/* ルート設定の保存世代。入り直す前に投げた GET が後から届くと保存済みの値を旧値で
 * 上書きし、次の保存で直前の変更が消える。GET の前後で世代が変わっていたら描かない。 */
let settingsStamp = 0;

const MASKED_MSG = "マスク済みの値を含む項目はこの画面から保存できない（実値を入力して置き換えるか、据え置く）";

function fieldRow(section, key, meta, read, write, onSave, scope = "") {
  // 進行中の保存の識別子。宛先（ペルソナ）を跨いで同じ項目を同一視しない。
  const uid = `${scope}|${section}|${key}`;
  // 初期値も比較元も呼び出し側の正本（Map）から読む。描画時のコピーを閉包に持つと、
  // 保存でサーバーの権威値（マスク済み）が返っても古い値に戻り、鍵が消える。
  const value = read();
  const isBool = typeof value === "boolean";
  const isObj = Array.isArray(value) || (typeof value === "object" && value !== null);
  // 秘匿判定はメタデータが正。実 API は SETTINGS_META の masked: true を entry に載せる。
  // チャット行は masked メタデータを返さないので、呼び出し側が isSecretKey で渡す。
  const isSecret = meta?.masked === true || meta?.source === "masked" || value === "***";
  // 表示名は表（lib/settings-ja.js）が正。空ならキーを出す（対応漏れを隠さない）。
  // チャット設定はキーがフラットで category を持たないので、呼び出し側が meta.label で渡す。
  const label = meta?.label || settingLabel(section, key);
  const desc = meta?.desc ?? settingDesc(section, key);
  const source = meta?.source || "default";
  // 既知の選択肢がある項目は select にする（自由入力だと誤値が保存される）。
  const choices = !isBool && !isObj && !isSecret ? (SETTING_CHOICES[key] ?? SETTING_CHOICES[section + "." + key]) : null;
  let ctl;

  if (isBool) {
    ctl = el("input", { type: "checkbox", "data-key": `${section}.${key}` });
    ctl.checked = value;
  } else if (isObj) {
    ctl = el("textarea", { rows: "2", "data-key": `${section}.${key}`, "data-json": "1" }, JSON.stringify(value));
  } else if (isSecret) {
    // 表示用マスクを入力値に入れない。入れると1文字消しただけで "****" 終わりでなくなり、
    // サーバーがマスク文字列を鍵として保存する（chat_management.py の据え置き判定）。
    ctl = el("input", {
      type: "password",
      value: "",
      autocomplete: "off",
      placeholder: "変更する場合のみ入力（空のままなら据え置き）",
      "data-key": `${section}.${key}`,
    });
  } else if (choices) {
    ctl = el(
      "select",
      { class: "txt", "data-key": `${section}.${key}` },
      choices.map(([v, l]) => el("option", { value: v }, l)),
    );
    ctl.value = value ?? "";
  } else {
    ctl = el("input", {
      type: typeof value === "number" ? "number" : "text",
      value: value ?? "",
      "data-key": `${section}.${key}`,
    });
  }

  const status = el("span", { class: "muted" }, "");
  const save = el("button", { class: "btn ghost small", type: "button" }, "保存");
  // 入力欄を権威値へ寄せる。実鍵は残さない（秘匿行は空欄のまま）。
  const syncCtl = (authority) => {
    if (isBool) {
      // checkbox は checked が値。同期しないと作り直された行が保存前の
      // true のまま残り、未編集の保存で外したチェックが戻る。
      if (authority !== undefined) ctl.checked = Boolean(authority);
      return;
    }
    if (isSecret) ctl.value = "";
    else if (authority !== undefined)
      ctl.value = typeof authority === "string" ? authority : JSON.stringify(authority);
  };
  // 保存中に行が作り直されても、正本に入っていない旧値を押し直させない。
  // 応答が返ったら権威値へ同期してから解除する（旧配列のまま押されると追加分が消える）。
  const running = inflight.get(uid);
  if (running) {
    save.disabled = true;
    running.promise.then(
      () => {
        if (running.result?.ok) syncCtl(running.result.authority);
        save.disabled = false;
      },
      () => {
        save.disabled = false;
      },
    );
  }
  save.addEventListener("click", async () => {
    save.disabled = true;
    status.className = "muted";
    let newVal;
    if (!isObj && isSecret) {
      newVal = ctl.value;
      if (!newVal) {
        save.disabled = false;
        status.textContent = "変更なし（秘匿値は据え置き）";
        return;
      }
      // マスクを貼られた場合も送らない（据え置き判定が崩れて鍵を潰す）。
      if (isMaskValue(newVal)) {
        save.disabled = false;
        status.className = "err";
        status.textContent = "マスクは送れない（変更なし・据え置き）";
        return;
      }
    } else {
      try {
        newVal = coerce(ctl, ctl.value);
      } catch {
        // 読めない JSON を送ると、サーバーが文字列として受理して壊れた値が残る。
        save.disabled = false;
        status.className = "err";
        status.textContent = "JSON として読めない";
        return;
      }
      if (isObj) {
        // ガードはすべて正本の現在値に対して行う。描画時のコピーだと、鍵を足して保存した
        // 直後に同じ行で鍵を消す編集を素通りさせ、鍵の無い配列を送ってしまう。
        const orig = read();
        if (isMaskValue(newVal)) {
          save.disabled = false;
          status.textContent = MASKED_MSG;
          return;
        }
        if (!sameShape(orig, newVal)) {
          save.disabled = false;
          status.className = "err";
          status.textContent = "配列/オブジェクトの形が違う";
          return;
        }
        // マスクが消える/変質する編集は isMaskValue を素通りする（鍵を潰す）。
        // 元にマスクが1つも無ければ失うものが無い（要素を消すだけの編集を拒否しない）。
        if (isMaskValue(orig) && masksLost(orig, newVal)) {
          save.disabled = false;
          status.className = "err";
          status.textContent = "マスク済みの値は削除・変更できない（API で更新）";
          return;
        }
        // 触っていないオブジェクトを送ると、サーバー側のマスク復元に頼ることになる。
        if (SAME(newVal, orig)) {
          save.disabled = false;
          status.textContent = "変更なし";
          return;
        }
      }
    }
    status.textContent = "保存中…";
    // onSave は boolean か { ok, value }。value はサーバーが返した権威値（マスク済み）。
    // 台帳に載せておく（この間に画面を往復されても、読む側が保存前の値を掴まない）。
    // 応答を待つ行（作り直された側）が権威値を拾えるよう、結果も台帳に載せる。
    const entry = { promise: null, result: null };
    const pending = Promise.resolve(onSave(section, key, newVal));
    entry.promise = pending;
    inflight.set(uid, entry);
    let res;
    try {
      res = await pending;
    } finally {
      entry.result = { ok: typeof res === "boolean" ? res : res?.ok === true, authority: res?.value };
      inflight.delete(uid);
    }
    const ok = entry.result.ok;
    const authority = entry.result.authority;
    save.disabled = false;
    status.className = ok ? "muted" : "err";
    status.textContent = ok ? "保存した" : "失敗した";
    if (!ok) return;
    // 権威値が返らない経路で、送った値にマスクが混ざっていたら正本にしない
    // （マスクを正本にすると、そのまま鍵として送り直す）。判断は利用者に返す。
    if (authority === undefined && isMaskValue(newVal)) {
      status.className = "err";
      status.textContent = "保存したが権威値が返らない（再読込してください）";
      return;
    }
    // 送った値ではなく権威値を正本へ戻す（送った値で比べると、マスクの落ちた配列を
    // 再保存して鍵が消える）。値を返さない古い経路は送った値で代替する。
    write(authority ?? newVal);
    // 送った値は入力欄に残さない（残すと次のクリックで同じ鍵を送り直す）。
    // 権威値が返ったなら入力欄もそれで置き換える（実鍵を平文で残さない）。
    syncCtl(authority);
  });

  return el(
    "div",
    { class: "frow" },
    el(
      "label",
      { title: desc || meta?.description || `${section}.${key}` },
      label,
      el("small", { class: "muted" }, `${section}.${key}`),
    ),
    el(
      "div",
      { class: "ctl" },
      ctl,
      desc ? el("span", { class: "desc muted" }, desc) : null,
      // source が masked の行は .src も「秘匿」を出すので、バッジと合わせて2個並ぶ。
      // 秘匿は .badge 側に1回だけ出す（#303）。
      source === "masked" ? null : el("span", { class: `src ${source}` }, SOURCE_LABELS[source] || source),
      meta?.hot_reload ? el("span", { class: "badge g" }, "即時反映") : null,
      isSecret ? el("span", { class: "badge" }, "秘匿") : null,
      save,
      status,
    ),
  );
}

/** ルート設定の1項目を書く。成功で true。 */
async function saveSetting(section, key, value) {
  // 保存を始めた時点で世代を進める（これより前に投げた GET の応答は古い）。
  // 成功時まで待つと、応答が返る前に届いた GET が新しい世代を取ってしまい、
  // settleSaves 明けに保存前の値で画面を描き直す。
  settingsStamp += 1;
  const res = await put("/api/settings", { category: section, key, value });
  if (!res.ok) return { ok: false };
  // 応答に権威値が載っていれば次の比較元に使う（載らない実装なら送った値のまま）。
  return { ok: true, value: res.data?.value };
}

/* ペルソナ別チャット設定。149 項目あるので接頭辞で束ねる。並びは固定
 * （キー順で見出しが揺れると目当ての項目を探せない）。 */
const CHAT_GROUPS = [
  ["記憶グラフ", ["brain_"]],
  ["アイテム", ["item_llm_", "item_"]],
  ["音声", ["voice_", "irodori_"]],
  ["画像生成", ["image_"]],
  ["サンドボックス", ["sandbox_"]],
  ["シェル", ["shell_"]],
  ["想起と記憶", ["retrieval_", "memory_", "episode_", "mental_", "reflection_"]],
  ["自律行動", ["autonomy_", "proactive_", "activity_", "fill_silence_hours"]],
  ["文脈と圧縮", ["context_", "compress", "summarize_", "max_stored_messages"]],
  ["ツール", ["mcp_servers", "enabled_skills", "disabled_tools", "enable_", "dynamic_", "schedule_"]],
  ["モデル接続", ["price_", "reasoning_", "provider", "model", "api_key", "base_url"]],
];
const CHAT_OTHER = "基本";
// サーバーが返す派生値。保存しても意味が無いので行にしない。
const CHAT_DERIVED = new Set(["is_configured", "effective_model", "effective_base_url", "persona", "updated_at"]);
// MCP/スキルわりあては専用セクションが正本。二重編集口を残すとどちらが正本か分からなくなる。
const CHAT_HIDDEN = new Set(["mcp_servers", "mcp_enabled"]);

function chatGroup(key) {
  const hit = CHAT_GROUPS.find(([, prefixes]) => prefixes.some((p) => key.startsWith(p)));
  return hit ? hit[0] : CHAT_OTHER;
}

async function chatSection(host, isCurrent = () => true) {
  // 一覧は読むだけ。ensurePersona() は共有 state.persona を書き換えるので使わない。
  let personas = state.personas.length ? [...state.personas] : [];
  if (!personas.length) {
    const list = await get("/api/personas");
    if (!isCurrent()) return;
    if (list.ok) personas = list.data?.personas || [];
  }
  if (!isCurrent()) return;
  if (!personas.length) {
    host.append(el("p", { class: "muted" }, "ペルソナがまだ居ない。"));
    return;
  }
  // 初期選択は state.persona が一覧に居ればそれ、居なければ先頭。書き換えはしない
  // （他タブの選択が動く）。選択はこのペインのローカルに持つ。
  let picked = personas.includes(state.persona) ? state.persona : personas[0];
  // ペルソナ切替の連番。遅れて届いた応答は自分が最新でなければ描かない。
  let seq = 0;
  const pane = el("div", {});
  const sel = el("select", { class: "txt", "aria-label": "ペルソナ" }, personas.map((p) => el("option", { value: p }, mainName(p))));
  sel.value = picked;

  const draw = async () => {
    // 可変の picked を閉包に残さない。宛先は取得のたびに固定する。
    const target = picked;
    const mine = ++seq;
    render(pane, el("div", { class: "sk" }));
    // 保存中なら片付くまで読まない。保存前の設定で行を作ると鍵が落ちる。
    await settleSaves();
    if (mine !== seq || !isCurrent()) return;
    const res = await get(`/api/personas/${encodeURIComponent(target)}/config`);
    // alpha の応答が beta の後に届くと、beta の画面に alpha の値が並ぶ。捨てる。
    if (mine !== seq || !isCurrent()) return;
    if (!res.ok) return render(pane, el("p", { class: "err" }, `チャット設定の取得に失敗した: ${res.error}`));

    // キー -> 生きた値。オブジェクト/配列も落とさない（fieldRow が JSON textarea にする）。
    // paint のたびにここから初期値を取るので、保存後の権威値で古くならない。
    const store = new Map(Object.entries(res.data || {}).filter(([k]) => !CHAT_DERIVED.has(k) && !CHAT_HIDDEN.has(k)));
    const q = el("input", { type: "text", placeholder: "項目名で絞る（例: temperature）", "aria-label": "項目名で絞る" });
    const rows = el("div", {});

    const paint = () => {
      const needle = q.value.trim().toLowerCase();
      const hits = [...store.keys()].filter(
        (k) => !needle || k.toLowerCase().includes(needle) || chatLabel(k).toLowerCase().includes(needle),
      );
      const out = [];
      for (const title of [...CHAT_GROUPS.map(([t]) => t), CHAT_OTHER]) {
        const group = hits.filter((k) => chatGroup(k) === title);
        if (!group.length) continue;
        out.push(el("h3", {}, title));
        for (const k of group) {
          out.push(
            fieldRow(
              "chat",
              k,
              { source: "file", masked: isSecretKey(k), label: chatLabel(k), desc: chatDesc(k) },
              () => store.get(k),
              (v) => store.set(k, v),
              async (_s, key, val) => {
                const r = await post(`/api/personas/${encodeURIComponent(target)}/config`, { [key]: val });
                if (!r.ok) return { ok: false };
                // サーバーはマスク済みの安全な dict を返す。正本もこれで採り直さないと、
                // 再 paint で鍵の無い古い配列が出て、次の保存で鍵が消える。
                return { ok: true, value: r.data?.[key] };
              },
              target,
            ),
          );
        }
      }
      rows.replaceChildren(...out);
    };
    q.addEventListener("input", paint);

    render(
      pane,
      el("div", { class: "frow" }, el("label", {}, "絞り込み"), el("div", { class: "ctl" }, q)),
      rows,
    );
    paint();
  };

  sel.addEventListener("change", () => {
    picked = sel.value;
    seq += 1; // 前の描画を捨てる（draw がさらに進める）
    draw();
  });
  host.append(
    el("div", { class: "frow" }, el("label", {}, "ペルソナ"), el("div", { class: "ctl" }, sel)),
    el("p", { class: "muted" }, "ペルソナ別の設定。秘匿項目は空欄で出る（空のままなら据え置き、入力した時だけ送る）。"),
    pane,
  );
  await draw();
}

async function approvalSection(host, isCurrent = () => true) {
  const res = await get("/api/approval/policy");
  if (!isCurrent()) return;
  if (!res.ok) {
    host.append(el("p", { class: "err" }, `承認ポリシーの取得に失敗した: ${res.error}`));
    return;
  }
  let policy = { allowAll: !!res.data?.allowAll, allowDirs: [...(res.data?.allowDirs || [])] };
  let saving = false;
  const status = el("span", { class: "muted" });
  const rows = el("div", {});
  const input = el("input", { type: "text", class: "txt", placeholder: "/data/pi" });
  const cb = el("input", { type: "checkbox" });
  const addBtn = el("button", { class: "btn", type: "button" }, "追加");
  const syncDisabled = () => {
    cb.disabled = saving;
    addBtn.disabled = saving;
    for (const b of rows.querySelectorAll("button")) b.disabled = saving;
  };
  const save = async (next) => {
    if (saving) return false;
    saving = true;
    syncDisabled();
    try {
      const r = await put("/api/approval/policy", next);
      if (r.ok) {
        policy = { allowAll: !!r.data?.allowAll, allowDirs: [...(r.data?.allowDirs || [])] };
        status.className = "muted";
        status.textContent = "保存した。";
      } else {
        status.className = "err";
        status.textContent = `保存に失敗した: ${r.error}`;
      }
      return r.ok;
    } finally {
      saving = false;
      syncDisabled();
    }
  };
  const paint = () => {
    render(
      rows,
      ...policy.allowDirs.map((d) =>
        el(
          "div",
          { class: "skillrow" },
          el("b", {}, d),
          el(
            "button",
            {
              class: "btn ghost",
              type: "button",
              onclick: async () => {
                await save({ allowAll: policy.allowAll, allowDirs: policy.allowDirs.filter((x) => x !== d) });
                paint();
              },
            },
            "削除",
          ),
        ),
      ),
    );
    syncDisabled();
  };
  cb.checked = policy.allowAll;
  cb.addEventListener("change", async () => {
    await save({ allowAll: cb.checked, allowDirs: policy.allowDirs });
    cb.checked = policy.allowAll;
    paint();
  });
  const add = async () => {
    const dir = input.value.trim();
    if (!dir.startsWith("/")) {
      status.className = "err";
      status.textContent = "絶対パスで入力すること（例: /data/pi）";
      return;
    }
    if (await save({ allowAll: policy.allowAll, allowDirs: [...policy.allowDirs, dir] })) input.value = "";
    paint();
  };
  addBtn.addEventListener("click", add);
  host.append(
    el(
      "p",
      { class: "muted" },
      "ディレクトリを登録すると、そのディレクトリ配下を対象にしたファイル書き込み（write/edit）と、そのディレクトリを作業場所にした bash・delegate が承認なしになります。bash はコマンド内容を検査しないので、コマンド次第ではディレクトリ外にも触れます。",
    ),
    el(
      "div",
      { class: "frow" },
      el("label", {}, "全許可"),
      el("div", { class: "ctl" }, cb, " 全コマンド・全操作を承認なしで許可する（allowAll）"),
    ),
    el("h3", {}, "ディレクトリ単位の許可"),
    rows,
    el("div", { class: "frow" }, el("label", {}, "ディレクトリ"), el("div", { class: "ctl" }, input)),
    addBtn,
    el("div", {}, status),
  );
  paint();
}

// ---- システム: 診断と再読込状態 ----
async function systemExtras() {
  const box = el("div", {});
  const [diag, status] = await Promise.all([
    get("/api/settings/diagnostics"),
    get("/api/settings/status"),
  ]);

  box.append(el("h3", {}, "診断"), diagBlock(diag));
  box.append(el("h3", {}, "再読込の状態"), reloadBlock(status));
  return box;
}

function diagBlock(diag) {
  if (!diag.ok) return el("p", { class: "err" }, `診断に失敗した: ${diag.error}`);
  const warn = diag.data || {};
  const warnings = warn.warnings || [];
  if (!warnings.length) return el("p", { class: "muted" }, "警告なし。");
  return el(
    "div",
    { class: "cards tight" },
    warnings.map((w) =>
      el(
        "div",
        { class: "card" },
        el("strong", {}, w.code || "警告"),
        el("p", { class: "muted" }, w.message || ""),
      ),
    ),
  );
}

function reloadBlock(status) {
  if (!status.ok) return el("p", { class: "err" }, `状態の取得に失敗した: ${status.error}`);
  const reloads = Object.entries(status.data?.reload_status || {});
  if (!reloads.length) return el("p", { class: "muted" }, "再読込待ちは無い。");
  return el(
    "div",
    { class: "cards tight" },
    reloads.map(([k, v]) =>
      el("div", { class: "card" }, el("strong", {}, k), el("p", { class: "muted" }, JSON.stringify(v))),
    ),
  );
}

export async function loadConfig(root) {
  render(root, el("div", { class: "sk" }));
  // 保存中にタブへ入り直すと、PUT の反映前の GET を正本にして次の保存で巻き戻す。
  await settleSaves();
  // 待機より前に投げた GET が後から届くと、保存済みの値を旧値で上書きする。世代で捨てる。
  const stamp = settingsStamp;
  const setRes = await get("/api/settings");
  if (stamp !== settingsStamp) return;
  if (!setRes.ok) return render(root, el("p", { class: "err" }, `設定の取得に失敗した: ${setRes.error}`));

  // セクション -> タブ。未知のセクションもシステムへ寄せて全部出す。
  const buckets = {};
  // セクション -> (key -> 生きた値)。行の初期値と比較元はここだけ。buckets は
  // 表示順とメタデータの供給元で、値は持たせない（保存後に古くなるため）。
  const rootStore = new Map();
  for (const [section, keys] of Object.entries(setRes.data.settings || {})) {
    const id = groupOf(section);
    (buckets[id] ||= []).push([section, keys]);
    rootStore.set(section, new Map(Object.entries(keys).map(([k, meta]) => [k, meta?.value])));
  }

  // モックは .setbody > .setpane。切り替えで消えるのは pane の中だけ。
  const body = el("div", { class: "setpane active" });
  const nav = el("div", { class: "setnav", role: "tablist" });
  attachTablist(nav);

  // サブタブ切替の連番。古い show の非同期の続きが新しい pane に書かないようにする。
  let showSeq = 0;

  const show = async (id) => {
    const myShow = ++showSeq;
    // role="tab" は aria-selected と active を揃える（読み上げが選択済みを出せない）。
    for (const b of nav.querySelectorAll("button")) {
      const on = b.dataset.set === id;
      b.classList.toggle("active", on);
      b.setAttribute("aria-selected", String(on));
    }
    // 描画先は毎回作り直す。古い show は切り離済みの自分の pane にしか書けない。
    const pane = el("div", { class: "setpane active" });
    body.replaceChildren(pane);
    // 保存中にタブを往復されても、保存前の正本で行を作り直さない。
    await settleSaves();
    if (myShow !== showSeq) return;

    if (id === "approval") {
      await approvalSection(pane, () => myShow === showSeq);
      return;
    }
    if (id === "chat") {
      await chatSection(pane, () => myShow === showSeq);
      return;
    }
    if (id === "agents") {
      // エージェント固有設定（agent.yaml）。一覧から1体選んでモーダルで編集する。
      const people = await get("/api/personas");
      if (myShow !== showSeq) return;
      const ids = people.ok ? people.data?.personas || [] : [];
      const roles = people.ok ? people.data?.roles || {} : {};
      const models = people.ok ? people.data?.models || {} : {};
      // 表示名の正本。これを入れないと mainName が生IDに落ちる（#295）。
      if (people.ok) state.personaNames = people.data?.names || {};
      pane.append(
        el("p", { class: "muted" }, `${ids.length} 体。行の「設定」は agent.yaml を直接書き換える。`),
        ...ids.map((pid) =>
          el(
            "div",
            { class: "role-row" },
            // 名前が主、ロールとモデルは従（#295）。生IDは名前の無い相手だけの最後の手段。
            el("b", {}, mainName(pid)),
            el("span", { class: "muted" }, [roleSuffix(pid, roles[pid]), models[pid]].filter(Boolean).join(" / ") || "—"),
            el("button", { class: "btn ghost", type: "button", onclick: () => openAgentSettings(pid) }, "設定"),
          ),
        ),
      );
      return;
    }
    if (id === "mcp") {
      await mcpSection(pane, () => myShow === showSeq);
      return;
    }
    if (id === "skills") {
      const status = el("span", { class: "muted" });
      const listBox = el("div", {});
      const paintSkills = (skills) =>
        render(
          listBox,
          el("p", { class: "muted" }, `${skills.length} 件（グローバル）。ペルソナ別の有効/無効はエージェント設定のスキル欄で。`),
          ...skills.map((s) =>
            el(
              "div",
              { class: "skillrow" },
              el("b", {}, s.name || "—"),
              el("span", { class: "muted" }, (s.description || "").slice(0, 140)),
              el(
                "button",
                {
                  class: "btn ghost",
                  type: "button",
                  onclick: async () => {
                    if (!(await confirmAction(`${s.name} を削除する？全ペルソナから消える。`))) return;
                    const r = await del(`/api/skills/${encodeURIComponent(s.name)}?confirm=1`);
                    status.className = r.ok ? "muted" : "err";
                    status.textContent = r.ok ? `${s.name} を削除した。` : `削除に失敗した: ${r.error}`;
                    if (r.ok) paintSkills(skills.filter((x) => x.name !== s.name));
                  },
                },
                "削除",
              ),
            ),
          ),
        );
      const skillRes = await get("/api/skills");
      if (myShow !== showSeq) return;
      paintSkills(skillRes.ok ? skillRes.data || [] : []);
      const sourceIn = el("input", { type: "text", class: "txt", placeholder: "/absolute/path/to/skill または https://github.com/owner/repo" });
      pane.append(
        listBox,
        el("h3", {}, "スキルを入れる"),
        el("p", { class: "muted" }, "ローカルパス（SKILL.md を持つディレクトリ。同梱ディレクトリなら直下のスキル群をまとめて）か git URL。既存名がある場合は失敗する。"),
        el("div", { class: "frow" }, el("label", {}, "パス / URL"), el("div", { class: "ctl" }, sourceIn)),
        el(
          "button",
          {
            class: "btn",
            type: "button",
            onclick: async () => {
              const r = await post("/api/skills/install", { source: sourceIn.value.trim() });
              status.className = r.ok ? "muted" : "err";
              status.textContent = r.ok ? `入れた: ${(r.data?.installed || []).join("、")}` : `失敗した: ${r.error}`;
              if (r.ok) {
                const again = await get("/api/skills");
                if (again.ok && myShow === showSeq) paintSkills(again.data || []);
              }
            },
          },
          "インストール",
        ),
        el("div", {}, status),
      );
      return;
    }
    if (id === "plugins") {
      const box = el("div", {});
      pane.append(box);
      const paintExt = (items, statusEl) =>
        render(
          box,
          el("h3", {}, "pi 拡張機能"),
          el("p", { class: "muted" }, "バックエンド pi へのインストール/削除。反映には pi-web の再起動が要る場合がある。"),
          ...items.map((x) =>
            el(
              "div",
              { class: "skillrow" },
              el("b", {}, x.source),
              el("span", { class: "muted" }, x.path || ""),
              el(
                "button",
                {
                  class: "btn ghost",
                  type: "button",
                  onclick: async () => {
                    if (!(await confirmAction(`${x.source} を削除する？pi から外れる。`))) return;
                    const r = await del(`/api/pi-extensions?source=${encodeURIComponent(x.source)}&confirm=1`);
                    statusEl.className = r.ok ? "muted" : "err";
                    statusEl.textContent = r.ok ? `${x.source} を削除した。` : `失敗した: ${r.error}`;
                    if (r.ok) paintExt(items.filter((y) => y.source !== x.source), statusEl);
                  },
                },
                "削除",
              ),
            ),
          ),
        );
      const extStatus = el("span", { class: "muted" });
      const extRes = await get("/api/pi-extensions");
      if (myShow !== showSeq) return;
      paintExt(extRes.ok ? extRes.data?.extensions || [] : [], extStatus);
      const srcIn = el("input", { type: "text", class: "txt", placeholder: "npm:@foo/bar / git:github.com/owner/repo / https://... / /abs/path" });
      box.append(
        el("div", { class: "frow" }, el("label", {}, "ソース"), el("div", { class: "ctl" }, srcIn)),
        el(
          "button",
          {
            class: "btn",
            type: "button",
            onclick: async () => {
              const r = await post("/api/pi-extensions/install", { source: srcIn.value.trim() });
              extStatus.className = r.ok ? "muted" : "err";
              extStatus.textContent = r.ok ? `${srcIn.value.trim()} を入れた。${r.data?.note || ""}` : `失敗した: ${r.error}`;
              if (r.ok) {
                const again = await get("/api/pi-extensions");
                if (again.ok && myShow === showSeq) paintExt(again.data?.extensions || [], extStatus);
              }
            },
          },
          "拡張をインストール",
        ),
        el("div", {}, extStatus),
      );
    }
    const groups = buckets[id] || [];
    if (!groups.length) {
      pane.append(el("p", { class: "muted" }, "このセクションに項目は無い。"));
    }
    for (const [section, keys] of groups) {
      pane.append(el("h3", {}, sectionLabel(section)));
      const live = rootStore.get(section);
      for (const [key, meta] of Object.entries(keys)) {
        pane.append(
          fieldRow(
            section,
            key,
            meta,
            () => live.get(key),
            (v) => live.set(key, v),
            saveSetting,
          ),
        );
      }
    }
    if (id === "system") {
      const extras = await systemExtras();
      if (myShow !== showSeq) return;
      pane.append(extras);
    }
  };

  for (const s of SECTIONS) {
    nav.append(el("button", { type: "button", role: "tab", "data-set": s.id, onclick: () => show(s.id) }, s.label));
  }

  render(
    root,
    el("h2", {}, "設定"),
    el(
      "div",
      { class: "card settings-shell" },
      el("div", { class: "settings-layout" }, nav, el("div", { class: "setbody" }, body)),
    ),
  );
  await show(SECTIONS[0].id);
}
