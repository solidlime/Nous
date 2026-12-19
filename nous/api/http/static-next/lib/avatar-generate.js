/* 1枚絵 → アバター生成（M2）。
 *
 * バックエンドの生成ジョブをキックし、進捗をポーリングするだけの薄い UI。
 * キー未設定（available:false）なら何も出さない（画面を汚さない）。
 */
import { get as coreGet, upload as coreUpload } from "./core.js";

export function createAvatarGenerator(container, opts = {}) {
  const {
    persona = "",
    get = coreGet,
    upload = coreUpload,
    pollMs = 2000,
    wait = (ms) => new Promise((r) => setTimeout(r, ms)),
    onDone = () => {},
    doc = typeof document !== "undefined" ? document : undefined,
  } = opts;

  const base = `/api/chat/${encodeURIComponent(persona)}/avatar/generate`;
  let disposed = false;
  let busy = false;
  let disposeHook = null;

  const mount = async () => {
    let res;
    try {
      res = await get(base);
    } catch {
      return;
    }
    if (disposed || !res?.ok || res.data?.available !== true) return;

    const details = doc.createElement("details");
    details.className = "avatar-generate";
    const summary = doc.createElement("summary");
    summary.textContent = "1枚絵からアバターを生成";
    const input = doc.createElement("input");
    input.type = "file";
    input.accept = "image/png,image/jpeg,image/webp";
    const btn = doc.createElement("button");
    btn.className = "btn small";
    btn.type = "button";
    btn.textContent = "生成";
    const status = doc.createElement("p");
    status.className = "muted";
    status.setAttribute("aria-live", "polite");
    details.append(summary, input, btn, status);
    container.append(details);

    const setStatus = (text, isErr = false) => {
      status.textContent = text;
      status.className = isErr ? "err" : "muted";
    };
    const setBusy = (value) => {
      busy = value;
      btn.disabled = value;
      input.disabled = value;
    };

    const onClick = async () => {
      if (disposed || busy) return;
      const file = input.files?.[0];
      if (!file) {
        setStatus("画像を選んで");
        return;
      }
      setBusy(true);
      setStatus("生成中… (0/6)");
      let res;
      try {
        res = await upload(base, file);
      } catch (err) {
        res = { ok: false, error: err?.message };
      }
      if (disposed) return;
      if (!res?.ok) {
        setStatus(res?.error || "生成を開始できなかった", true);
        setBusy(false);
        return;
      }
      const jobId = res.data?.job_id;
      let total = 6;
      while (!disposed) {
        await wait(pollMs);
        if (disposed) return;
        let r;
        try {
          r = await get(`${base}/${encodeURIComponent(jobId)}`);
        } catch {
          r = { ok: false, status: 0 };
        }
        if (disposed) return;
        if (!r?.ok) {
          setStatus(
            r?.status === 404
              ? "生成ジョブが見つからない（サーバが再起動した？）"
              : r?.error || "生成状況を取得できなかった",
            true,
          );
          setBusy(false);
          return;
        }
        const data = r.data || {};
        total = Number(data.total) || total;
        if (data.status === "done") {
          setStatus("アバターを更新した");
          setBusy(false);
          onDone();
          return;
        }
        if (data.status === "failed") {
          setStatus(data.error || "生成に失敗した", true);
          setBusy(false);
          return;
        }
        setStatus(`生成中… (${Number(data.step) || 0}/${total})`);
      }
    };

    btn.addEventListener("click", onClick);
    disposeHook = () => btn.removeEventListener("click", onClick);
  };

  const ready = mount();

  return {
    ready,
    dispose() {
      if (disposed) return;
      disposed = true;
      disposeHook?.();
      disposeHook = null;
    },
  };
}
