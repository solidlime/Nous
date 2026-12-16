/* エージェント固有設定モーダル — モック index.html 1127–1163 行と同じ器・同じ行構成。
 *
 * 正本は `<data_root>/config/agents/<id>/agent.yaml`。ここは読み書きの導線で、
 * 画面に写しを持たない（API: GET/PUT /api/agents/{id}/settings）。
 * モックの選択肢はデモ用の固定値だったので、実データから作る。リスト2つは
 * モックに合わせて select で代表値を選び、カスタムのときだけ textarea を出す。
 */
import { FACES, displayName } from "./chatmsg.js";
import { el, get, put, upload } from "./core.js";
import { trapFocus } from "./focus-trap.js";

const MODAL_CSS = { fontSize: "11.5px", marginBottom: "10px" };

const ALL_TOOLS = "全ツール（既定）";
const READ_ONLY = "read のみ（読取専用）";
const READ_ONLY_TOOLS = ["bash", "edit", "write"];

const CUSTOM = "カスタム（個別指定）";
const ALL_SKILLS = "すべて";
const NO_SKILLS = "なし";

const asList = (v) => (Array.isArray(v) ? v : String(v || "").split(/[\s,]+/)).map((s) => String(s).trim()).filter(Boolean);

/** select: 現在値が候補に無ければ先頭に足す（保存で値を落とさない）。 */
function select(name, options, current, blankLabel = "（未設定）") {
  const sel = el("select", { class: "txt", name });
  // 空の値は選択肢に無いので、未設定であることが見えるよう先頭に置く（空文字のまま保存される）。
  const blank = current === "" || current == null;
  sel.append(el("option", { value: "", ...(blank ? { selected: "selected" } : {}) }, blankLabel));
  // 候補に無い現在値だけ先頭に足す（候補にある値は候補の並びを保つ——顔は FACES の順で出す）。
  const known = options.includes(current) ? options : [current, ...options];
  const opts = [...new Set(known.filter((o) => o !== "" && o != null))];
  for (const o of opts) sel.append(el("option", { value: o, ...(o === current ? { selected: "selected" } : {}) }, o));
  return sel;
}

export async function openAgentSettings(id, { onOpenSettingsTab } = {}) {
  const persona = String(id || "");
  const res = await get(`/api/agents/${encodeURIComponent(persona)}/settings`);
  const cur = (res.ok && res.data) || {};
  const people = await get("/api/personas");
  const models = [...new Set(Object.values((people.ok && people.data?.models) || {}))].filter(Boolean);
  const roles = [...new Set(Object.values((people.ok && people.data?.roles) || {}))].filter(Boolean);
  const skills = await get("/api/skills");
  const raw = skills.ok ? (Array.isArray(skills.data) ? skills.data : skills.data?.skills || []) : [];
  const skillNames = raw.map((s) => s.name || s).filter(Boolean);
  const mcpRes = await get("/api/mcp/servers");
  const mcpServers = mcpRes.ok ? mcpRes.data?.servers || [] : [];
  const mcpMine = new Set((mcpRes.ok && mcpRes.data?.assignments?.[persona]) || []);
  const mcpChecks = new Map(
    mcpServers.map((s) => {
      const cb = el("input", { type: "checkbox" });
      cb.checked = mcpMine.has(s.id);
      return [s.id, cb];
    }),
  );

  const tools = asList(cur.disabled_tools);
  const enabled = asList(cur.enabled_skills);

  // 使用可能ツール: 無効リストが空＝全ツール、既定の読取専用と一致＝read のみ、他＝カスタム。
  const isReadOnly = tools.length > 0 && READ_ONLY_TOOLS.every((t) => tools.includes(t)) && tools.length === READ_ONLY_TOOLS.length;
  const toolsPreset = tools.length === 0 ? ALL_TOOLS : isReadOnly ? READ_ONLY : CUSTOM;
  const skillsPreset = enabled.length === 0 ? ALL_SKILLS : CUSTOM;

  const toolsSel = select("tools", [ALL_TOOLS, READ_ONLY, CUSTOM], toolsPreset);
  const toolsCustom = el("textarea", { class: "txt", rows: "2", hidden: toolsPreset !== CUSTOM }, tools.join("\n"));
  toolsSel.addEventListener("change", () => {
    toolsCustom.hidden = !toolsSel.value.startsWith("カスタム");
  });

  const skillsSel = select("skills", [ALL_SKILLS, NO_SKILLS, CUSTOM], skillsPreset);
  const skillsCustom = el("textarea", { class: "txt", rows: "3", hidden: skillsPreset !== CUSTOM }, enabled.join("\n"));
  skillsSel.addEventListener("change", () => {
    skillsCustom.hidden = !skillsSel.value.startsWith("カスタム");
  });
  const skillsHint = el("span", { class: "muted", style: "font-size:11px" }, skillNames.slice(0, 6).join(" / "));

  // 名前・ロール・モデルは自由入力。候補は datalist に出すだけ（既存の値も選べる）。
  const nameInput = el("input", { class: "txt", name: "name", placeholder: displayName(persona) });
  nameInput.value = cur.name || "";
  const roleInput = el("input", { class: "txt", name: "role", list: "agent-role-list" });
  roleInput.value = cur.role || "";
  const modelInput = el("input", { class: "txt", name: "model", list: "agent-model-list" });
  modelInput.value = cur.model || "";
  // 顔は assets/char-*.webp の名前そのもの。空は自動割り当て（chatmsg の faceFor）。
  const faceSel = select("face", FACES, cur.face || "", "（自動）");
  // 画像は選んだ時点で投稿する（保存を待たない）。API 側で WebP・最長辺512px に変換され、
  // 新しい face 名（up-<persona>-<hash>）が返る。select に足して選んだ状態にする。
  const faceFile = el("input", {
    type: "file",
    name: "face-file",
    accept: "image/png,image/jpeg,image/webp",
    hidden: true,
    "aria-label": "キャラチップ画像をアップロード",
  });
  const facePick = el("label", { class: "btn ghost small" }, "画像を選ぶ", faceFile);
  const faceHint = el("span", { class: "muted", style: "font-size:11px" }, "PNG / JPEG / WebP を 512px の WebP に変換して置く");
  const faceStatus = el("span", { class: "muted", "data-role": "face-upload-status" });
  faceFile.addEventListener("change", async () => {
    const file = faceFile.files && faceFile.files[0];
    if (!file) return;
    faceStatus.className = "muted";
    faceStatus.textContent = "アップロード中…";
    const r = await upload(`/api/agents/${encodeURIComponent(persona)}/face-upload`, file);
    if (!r.ok) {
      faceStatus.className = "err";
      faceStatus.textContent = r.error || `アップロードできなかった（HTTP ${r.status}）`;
      return;
    }
    const face = r.data && r.data.face;
    if (![...faceSel.options].some((o) => o.value === face)) faceSel.append(el("option", { value: face }, face));
    faceSel.value = face;
    faceStatus.textContent = "アップロードした（保存でこの人に効く）";
  });
  const roleList = el("datalist", { id: "agent-role-list" }, roles.map((r) => el("option", { value: r })));
  const modelList = el("datalist", { id: "agent-model-list" }, models.map((m) => el("option", { value: m })));

  const status = el("span", { class: "muted" });
  const modal = el("div", { class: "modal-back open" });
  const box = el(
    "div",
    { class: "modal", role: "dialog", "aria-modal": "true", "aria-labelledby": "modal-title" },
    el(
      "div",
      { class: "modal-head" },
      el("span", { id: "modal-title" }, `設定 — ${cur.name || displayName(persona)}`),
      el("button", { class: "btn ghost", type: "button", onclick: close }, "閉じる"),
    ),
    el(
      "div",
      { class: "modal-body" },
      el(
        "div",
        { class: "muted", style: `${MODAL_CSS.fontSize};margin-bottom:${MODAL_CSS.marginBottom}` },
        `正本は config/agents/${persona}/agent.yaml。ここは読み書きの導線で、二重管理しない。書けるのは人間と管理側だけ。`,
      ),
      res.ok ? null : el("p", { class: "err" }, `設定を読めなかった（HTTP ${res.status}）。保存すると新しく作られる。`),
      row("名前", el("div", { class: "ctl" }, nameInput)),
      row("モデル", el("div", { class: "ctl" }, modelInput, modelList)),
      row("ロール", el("div", { class: "ctl" }, roleInput, roleList)),
      row("キャラチップ", el("div", { class: "ctl" }, faceSel, facePick, faceHint, faceStatus)),
      row("使用可能ツール", el("div", { class: "ctl" }, toolsSel, toolsCustom)),
      row("スキル", el("div", { class: "ctl" }, skillsSel, skillsCustom, skillsHint)),
      row(
        "MCPサーバ",
        el(
          "div",
          { class: "ctl" },
          !mcpRes.ok
            ? el("span", { class: "err" }, "MCP一覧を読めなかったため、MCPわりあては保存しない。")
            : mcpServers.length
              ? mcpServers.map((s) => el("label", { class: "muted" }, mcpChecks.get(s.id), ` ${s.name}`))
              : el("span", { class: "muted" }, "登録なし（設定タブのMCPで登録）"),
          el("span", { class: "muted", style: "font-size:11px" }, "このペルソナにわりあてるMCP"),
        ),
      ),
      row(
        "プロンプト（核人格・本人と人間のみ）",
        el("div", { class: "ctl" }, el("textarea", { class: "txt", rows: "5", name: "prompt" }, cur.system_prompt || "")),
      ),
      el(
        "div",
        { class: "actions" },
        el("button", { class: "btn", type: "button", onclick: save }, "保存"),
        onOpenSettingsTab ? el("button", { class: "btn ghost", type: "button", onclick: () => (close(), onOpenSettingsTab()) }, "設定タブを開く") : null,
        status,
      ),
    ),
  );
  modal.append(box);
  modal.addEventListener("click", (e) => {
    if (e.target === modal) close();
  });
  // Escape・Tab の閉じ込め・開き元への復帰は trapFocus が持つ（二重登録しない）。
  // close が先に呼ばれても TDZ で落ちないよう、trap は宣言だけ先に置く。
  let trap = null;
  function close() {
    trap?.release();
    modal.remove();
  }

  async function save() {
    const q = (n) => box.querySelector(`[name="${n}"]`);
    let disabled;
    if (toolsSel.value === ALL_TOOLS) disabled = [];
    else if (toolsSel.value === READ_ONLY) disabled = [...READ_ONLY_TOOLS];
    else disabled = asList(toolsCustom.value);

    const body = {
      name: q("name").value.trim(),
      model: q("model").value,
      role: q("role").value,
      face: q("face").value,
      disabled_tools: disabled,
      enabled_skills: skillsSel.value === ALL_SKILLS ? [] : skillsSel.value === NO_SKILLS ? [] : asList(skillsCustom.value),
      system_prompt: q("prompt").value,
    };
    status.className = "muted";
    status.textContent = "保存中…";
    const r = await put(`/api/agents/${encodeURIComponent(persona)}/settings`, body);
    if (!r.ok) {
      status.className = "err";
      status.textContent = (r.data && (r.data.detail || r.data.error)) || `保存できなかった（HTTP ${r.status}）`;
      return;
    }
    if (mcpRes.ok) {
      const mcpIds = mcpServers.filter((s) => mcpChecks.get(s.id)?.checked).map((s) => s.id);
      const mr = await put(`/api/mcp/assignments/${encodeURIComponent(persona)}`, { servers: mcpIds });
      if (!mr.ok) {
        status.className = "err";
        status.textContent = `設定は保存したがMCPわりあてに失敗した: ${mr.error || mr.status}`;
        return;
      }
    }
    status.textContent = "保存した（次のターンから効く）";
  }

  document.body.append(modal);
  trap = trapFocus(box, { onEscape: close, initial: box.querySelector('[name="name"]') });
  return true;
}

/** モックの div.frow > label + div.ctl をそのまま作る。 */
function row(labelText, ctl) {
  return el("div", { class: "frow" }, el("label", {}, labelText), ctl);
}
