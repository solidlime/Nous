/* SSE hub の購読。接続が切れたら指数バックオフで繋ぎ直す。
 * id は `<epoch>:<seq>` で、サーバー再起動（seq 巻き戻り）を epoch で検出する。
 * 旧 turn.js と同じ規則をそのまま踏襲する。既存の API 仕様なので変えない。
 */
export function subscribeEvents(persona, onEvent, onStatus) {
  let es = null;
  let retry = 500;
  let stopped = false;
  let epoch = null;
  let lastId = null;

  const connect = () => {
    if (stopped) return;
    const q = lastId ? `?last_seq=${encodeURIComponent(lastId)}` : "";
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
          lastId = null;
          onStatus?.("epoch-changed");
          return;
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
