/* 承認応答の取りこぼし防止。改訂23 / #194 の削除ゲート 1群。
 * 旧画面 turn.js:181-205 が持っていた2つの規則（replay を弾く・期限切れ404を想定内にする）を固定する。
 */
import { createApprovalGate, sendApproval } from "./approval.js";

test("同じ approval_id は2度目から弾く（epoch 全量再生・再送）", () => {
  const gate = createApprovalGate();
  expect(gate.isNew("a1")).toBe(true);
  expect(gate.isNew("a1")).toBe(false);
  expect(gate.isNew("a2")).toBe(true);
});

test("id が空なら出さない（サーバーが id を付け忘れたイベントで空カードを積まない）", () => {
  const gate = createApprovalGate();
  expect(gate.isNew("")).toBe(false);
  expect(gate.isNew(undefined)).toBe(false);
});

test("allow/deny を POST /approval に送る形", async () => {
  const sent = [];
  const post = async (path, body) => {
    sent.push({ path, body });
    return { ok: true };
  };
  await sendApproval(post, "herta", "a1", true);
  await sendApproval(post, "herta", "a2", false);
  expect(sent[0].path).toBe("/api/chat/herta/approval");
  expect(sent[0].body).toEqual({ approval_id: "a1", decision: "allow" });
  expect(sent[1].body).toEqual({ approval_id: "a2", decision: "deny" });
});

test("期限切れ(404)は成功扱い、それ以外の失敗は失敗として返す", async () => {
  const gone = async () => ({ ok: false, status: 404 });
  const broken = async () => ({ ok: false, status: 500 });
  expect(await sendApproval(gone, "herta", "a1", true)).toBe(true);
  expect(await sendApproval(broken, "herta", "a1", true)).toBe(false);
});
