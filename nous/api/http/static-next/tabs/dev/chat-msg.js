/* 会話の吹き出しと履歴。旧 tabs/dev.js のモジュール直下関数をそのまま移した。
 * sessionId は sessions.js と loadDev も使うので、ここが持ち主。
 */
import { messageNode } from "../../lib/chatmsg.js";
import { get, state } from "../../lib/core.js";

function sessionId() {
  return state.session || "main";
}

function bubbleSpeaker(persona) {
  const hit = (state.personas || []).find((p) => (typeof p === "string" ? p === persona : p.id === persona));
  return { persona, role_: (hit && typeof hit === "object" ? hit.role : "") || "" };
}

function bubble(msg, persona) {
  return messageNode(msg, bubbleSpeaker(persona));
}

async function loadHistory(persona) {
  const res = await get(
    `/api/chat/${encodeURIComponent(persona)}/sessions/${encodeURIComponent(sessionId())}`,
  );
  return res.ok ? res.data.messages || [] : [];
}

export { bubble, bubbleSpeaker, loadHistory, sessionId };
