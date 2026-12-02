/* 住居のエリア割当（12.5.8 段階4 / kanban #202）。
 *
 * 実ブラウザで踏んだ壊れ方を固定する: 初期配置がモジュール定数と同一参照で返ると、
 * ドラッグが定数そのものを書き換え、「初期配置に戻す」がドラッグ後の値を復元する。
 * テストが緑でも画面は壊れていた型なので、ここで参照の独立性を直接見る。
 */
import { defaultAreas, loadAreas } from "./housing.js";

beforeEach(() => localStorage.clear());

test("初期配置は呼ぶたびに別の配列を返す（定数を共有しない）", () => {
  const a = defaultAreas();
  const b = defaultAreas();
  expect(a).not.toBe(b);
  expect(a[0]).not.toBe(b[0]);
});

test("返り値を書き換えても、次に呼んだ初期配置は元のまま", () => {
  const first = defaultAreas();
  const original = { ...first[0] };
  first[0].left = 99;
  first[0].top = 99;

  expect(defaultAreas()[0]).toEqual(original);
});

test("localStorage が空なら初期配置に戻る", () => {
  expect(loadAreas()).toEqual(defaultAreas());
});

test("保存済みの配置を読む", () => {
  localStorage.setItem(
    "nous.housing.areas",
    JSON.stringify([{ name: "自室", left: 11, top: 19, width: 22, height: 34 }]),
  );
  const got = loadAreas();
  expect(got).toHaveLength(1);
  expect(got[0].left).toBe(11);
});

test("壊れた JSON でも初期配置に落ちる（画面を空にしない）", () => {
  localStorage.setItem("nous.housing.areas", "{not json");
  expect(loadAreas()).toEqual(defaultAreas());
});

test("空配列は「保存なし」として初期配置を返す", () => {
  localStorage.setItem("nous.housing.areas", "[]");
  expect(loadAreas()).toEqual(defaultAreas());
});
