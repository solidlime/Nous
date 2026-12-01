/* 承認イベント（approval_requested）の取りこぼし防止。改訂23 / #194 の削除ゲート 1群。
 *
 * サーバー（turn_hub.request_approval）は応答しないまま 120 秒待ち、そのまま deny に落ちる。
 * 画面側が受け取って捨てると「人間が答えたつもりで、実は拒否されていた」になるので、
 * 受信・回答済み判定という一番壊れやすい2点だけ関数に切り出して固定する。
 */
export function createApprovalGate() {
  const seen = new Set();
  return {
    // epoch 切替の全量再生・SSE の取りこぼし再送で同じ id が来る。2度目は出さない。
    isNew(approvalId) {
      const id = String(approvalId ?? "");
      if (!id || seen.has(id)) return false;
      seen.add(id);
      return true;
    },
  };
}

// 回答。期限切れは 404 が返る（サーバー側で既に deny 済み）ので、握りつぶしてよい。
export async function sendApproval(post, persona, approvalId, allow) {
  const res = await post(`/api/chat/${encodeURIComponent(persona)}/approval`, {
    approval_id: approvalId,
    decision: allow ? "allow" : "deny",
  });
  return res.ok || res.status === 404;
}
