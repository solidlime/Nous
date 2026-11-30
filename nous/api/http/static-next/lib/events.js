/* SSE hub の購読。接続が切れたら指数バックオフで繋ぎ直す。
 * id は `<epoch>:<seq>` で、サーバー再起動（seq 巻き戻り）を epoch で検出する。
 * 旧 turn.js と同じ規則をそのまま踏襲する。既存の API 仕様なので変えない。
 */
import { apiToken } from "./core.js";

export function subscribeEvents(persona, onEvent, onStatus) {
  let es = null;
  let retry = 500;
  let stopped = false;
  let epoch = null;
  let lastId = null;

  const connect = () => {
    if (stopped) return;
    // EventSource はヘッダを送れないので、strict モード用の鍵は ?token= で渡す。
    const p = new URLSearchParams();
    if (lastId) p.set("last_seq", lastId);
    const token = apiToken();
    if (token) p.set("token", token);
    const q = p.toString() ? `?${p}` : "";
    es = new EventSource(`/api/chat/${encodeURIComponent(persona)}/events${q}`);

    es.onopen = () => {
      retry = 500;
      onStatus?.("open");
    };

    es.onmessage = (msg) => {
      // id の seq だけ覚える。epoch が変わったら基線を戻す（全再生）。
      const id = msg.lastEventId || "";
      if (id.includes(":")) {
        const [ep, seq] = id.split(":");
        if (epoch && ep !== epoch) {
          // 基線を新 epoch に移す。移さずに抜けると、以後の全イベントが
          // 「epoch 不一致」で黙って捨てられ、再起動のたびに画面が沈黙する。
          // 旧 turn.js:263-266 と同じく seq 基線だけ戻して、このイベントは通す。
          epoch = ep;
          lastId = null;
          onStatus?.("epoch-changed");
        }
        epoch = ep;
        lastId = `${ep}:${seq}`;
      }
      try {
        onEvent(JSON.parse(msg.data));
      } catch {
        onEvent({ type: "raw", text: msg.data });
      }
    };

    es.onerror = () => {
      es?.close();
      es = null;
      onStatus?.("closed");
      if (stopped) return;
      setTimeout(connect, retry);
      retry = Math.min(retry * 2, 15000);
    };
  };

  connect();
  return {
    close() {
      stopped = true;
      es?.close();
      es = null;
    },
    get lastId() {
      return lastId;
    },
  };
}
