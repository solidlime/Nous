"""設定タブの実ブラウザ確認（実サーバー + 実 Chromium / jsdom + stub では見えない層）。

使い方:
    NOUS_DATA_ROOT=/tmp/nousui NOUS_SERVER__PORT=8811 NOUS_SERVER__HOST=127.0.0.1 \
        .venv/bin/python -m nous.main &          # ペルソナを2つ作り、秘匿ヘッダー入りの
                                                # mcp_servers を1つ保存しておく
    .venv/bin/python scripts/verify_settings_ui.py [--base http://127.0.0.1:8811]
"""

import argparse
import glob
import json
import os
import re

from playwright.sync_api import sync_playwright

ap = argparse.ArgumentParser()
ap.add_argument("--base", default=os.environ.get("NOUS_UI_BASE", "http://127.0.0.1:8811"))
ap.add_argument("--out", default="docs/evidence/settings-tab")
BASE = ap.parse_args().base
CH = (glob.glob("/root/.cache/ms-playwright/chromium-*/chrome-linux*/chrome") or ["/usr/bin/chromium"])[0]
OUT = ap.parse_args().out
try:
    os.makedirs(OUT, exist_ok=True)
except OSError as e:
    raise SystemExit(f"出力先を作れない: {OUT}: {e}") from e
result = {}


def click_text(pg, text):
    """メインナビ（先頭一致）を押す。サブタブは click_sub を使う。"""
    return pg.evaluate(
        """(t) => {const e=[...document.querySelectorAll('button,[role=tab]')]
             .find(x=>x.textContent.trim()===t); if(!e) return false; e.click(); return true;}""",
        text,
    )


def click_sub(pg, text):
    """設定ペイン内のサブタブだけを押す（メインナビの同名タブと混同しない）。"""
    return pg.evaluate(
        """(t) => {
            const hosts=[...document.querySelectorAll('div,section,nav,ul')].filter(e=>{
              const texts=[...e.querySelectorAll(':scope > button,:scope > li > button,:scope > a')]
                .map(b=>b.textContent.trim());
              return texts.includes('一般') && texts.includes('プラグイン');
            });
            const host=hosts[hosts.length-1]; if(!host) return false;
            const b=[...host.querySelectorAll('button')].find(x=>x.textContent.trim()===t);
            if(!b) return false; b.click(); return true;
        }""",
        text,
    )


def row_ctl(pg, key):
    return pg.locator(f'[data-key="{key}"]').first


def click_row_save(pg, key):
    return pg.evaluate(
        """(k) => {const c=document.querySelector(`[data-key="${k}"]`);
             let e=c; for(let i=0;i<6&&e;i++,e=e.parentElement){
               const b=[...e.querySelectorAll('button')].find(x=>x.textContent.trim()==='保存');
               if(b){b.click(); return true;}}
             return false;}""",
        key,
    )


def row_status(pg, key):
    return pg.evaluate(
        """(k) => {const c=document.querySelector(`[data-key="${k}"]`);
             let e=c; for(let i=0;i<6&&e;i++,e=e.parentElement){
               const s=[...e.querySelectorAll('span')].map(x=>x.textContent.trim()).filter(Boolean);
               if(s.length) return s.join(' | ');}
             return '';}""",
        key,
    )


with sync_playwright() as p:
    b = p.chromium.launch(executable_path=CH, args=["--no-sandbox"])
    pg = b.new_page(viewport={"width": 1440, "height": 1100})
    posts = []
    pg.on("request", lambda r: posts.append(r.url) if r.method == "POST" and "/config" in r.url else None)
    pg.goto(BASE, wait_until="domcontentloaded")
    pg.wait_for_timeout(2500)
    assert click_text(pg, "設定")
    pg.wait_for_timeout(2000)

    subs = pg.evaluate("""() => [...document.querySelectorAll('button')]
        .map(e=>e.textContent.trim()).filter(t=>['一般','モデル','Wiki','チャット','スキル','プラグイン','システム'].includes(t))""")
    result["subtab_labels"] = subs
    result["subtab_count_ok"] = len(set(subs)) == 7

    # 1) 各サブタブを開き、表示ラベルが日本語か（CJK を含むか）を数える
    cjk = re.compile(r"[\u3040-\u30ff\u4e00-\u9fff]")
    per_section = {}
    for s in ["一般", "モデル", "Wiki", "チャット", "スキル", "プラグイン", "システム"]:
        click_sub(pg, s)
        pg.wait_for_timeout(1600)
        labels = pg.evaluate(
            """() => [...document.querySelectorAll('label')].map(e=>e.textContent.trim()).filter(Boolean)"""
        )
        eng = [x for x in labels if not cjk.search(x)]
        per_section[s] = {"rows": len(labels), "non_ja": eng[:8]}
        pg.screenshot(path=f"{OUT}/subtab-{len(per_section)}.png", full_page=True)
    result["sections"] = per_section

    # 2) チャット: ペルソナ切替
    click_sub(pg, "チャット")
    pg.wait_for_timeout(1800)
    sel = pg.locator('select[aria-label="ペルソナ"]').first
    result["persona_options"] = sel.evaluate("e => [...e.options].map(o=>o.value)")
    herta_mcp = row_ctl(pg, "chat.mcp_servers").input_value()
    result["herta_mcp"] = herta_mcp
    sel.select_option("rausraus")
    pg.wait_for_timeout(1800)
    result["rausraus_mcp"] = row_ctl(pg, "chat.mcp_servers").input_value()
    sel.select_option("herta")
    pg.wait_for_timeout(1800)
    result["herta_mcp_after_switch_back"] = row_ctl(pg, "chat.mcp_servers").input_value()

    # 3) 秘匿欄
    api = row_ctl(pg, "chat.api_key")
    result["secret_field"] = {"type": api.get_attribute("type"), "value": api.input_value()}

    # 4) マスクを消す編集は保存が止まる（POST が飛ばない）
    before = len(posts)
    row_ctl(pg, "chat.mcp_servers").fill(
        json.dumps([{"name": "hub", "url": "http://hub/mcp", "headers": {"X-Custom": "public-value"}}])
    )
    click_row_save(pg, "chat.mcp_servers")
    pg.wait_for_timeout(1200)
    result["mask_removal"] = {
        "status": row_status(pg, "chat.mcp_servers"),
        "posted": len(posts) - before,
        "still_in_value": "Bear****" in row_ctl(pg, "chat.mcp_servers").input_value(),
    }
    row_ctl(pg, "chat.mcp_servers").fill(herta_mcp)
    click_row_save(pg, "chat.mcp_servers")
    pg.wait_for_timeout(1500)

    # 5) 保存中に絞り込んでも鍵が消えない（POST を 1.5 秒遅らせる）
    def slow(route):
        pg.wait_for_timeout(1500)
        route.continue_()

    pg.route("**/api/personas/*/config", slow)
    row_ctl(pg, "chat.temperature").fill("0.61")
    click_row_save(pg, "chat.temperature")
    pg.wait_for_timeout(300)  # POST は飛んでいる
    pg.locator('input[aria-label="項目名で絞る"]').first.fill("mcp")
    pg.wait_for_timeout(2500)  # 保存完了
    pg.locator('input[aria-label="項目名で絞る"]').first.fill("")
    pg.wait_for_timeout(1200)
    result["filter_during_save"] = {
        "mcp_value": row_ctl(pg, "chat.mcp_servers").input_value(),
        "keeps_mask": "Bear****" in row_ctl(pg, "chat.mcp_servers").input_value(),
    }
    pg.unroute("**/api/personas/*/config")
    pg.screenshot(path=f"{OUT}/chat-section.png", full_page=True)
    b.close()

print(json.dumps(result, ensure_ascii=False, indent=1))
