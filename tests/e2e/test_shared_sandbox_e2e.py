"""S6-1 共有 sandbox の e2e（ゲート G7 のうち本カードの担当分）。

実物を相手にする。外部 HTTP は stdlib だけ。アプリを import しないので、
テストスタックのコンテナ内（アプリ同梱）からも、手元からも同じコードで走る。

環境変数:
  NOUS_E2E_MANAGER_URL  sandbox-manager の URL（既定 http://127.0.0.1:18081）
  NOUS_SANDBOX_MANAGER_TOKEN  共有トークン（必須）
  NOUS_E2E_STACK_URL    テストスタックの nous 本体（既定 http://127.0.0.1:26272）
  SANDBOX_SHARED_CONTAINER / NOUS_E2E_ACTOR_A / NOUS_E2E_ACTOR_B
"""

from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor

MANAGER = (os.environ.get("NOUS_E2E_MANAGER_URL") or "http://127.0.0.1:18081").rstrip("/")
TOKEN = os.environ.get("NOUS_SANDBOX_MANAGER_TOKEN", "")
# 既定はテストスタック（docker-compose.s6test.yml）の公開ポート。本番 26262 を
# 既定にすると、env を忘れたときに本番を測ってしまう。
STACK = (os.environ.get("NOUS_E2E_STACK_URL") or "http://127.0.0.1:26272").rstrip("/")
ACTOR_A = os.environ.get("NOUS_E2E_ACTOR_A", "herta")
ACTOR_B = os.environ.get("NOUS_E2E_ACTOR_B", "persona")

RESULTS: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: object = "") -> bool:
    RESULTS.append((name, bool(ok), str(detail)))
    print(f"{'PASS' if ok else 'FAIL'} {name}{f' — {str(detail)[:300]}' if detail else ''}")
    return bool(ok)


def _req(method: str, url: str, body: dict | None = None, headers: dict | None = None) -> tuple[int, dict]:
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)  # noqa: S310 - 固定 URL
    req.add_header("Content-Type", "application/json")
    for key, value in (headers or {}).items():
        req.add_header(key, value)
    try:
        with urllib.request.urlopen(req, timeout=180) as res:  # noqa: S310
            raw = res.read().decode()
            return res.status, _obj(raw)
    except urllib.error.HTTPError as exc:
        return exc.code, _obj(exc.read().decode())


def _obj(raw: str) -> dict:
    try:
        value = json.loads(raw)
    except ValueError:
        return {"raw": raw}
    return value if isinstance(value, dict) else {"raw": value}


def call(path: str, body: dict | None = None, url: str | None = None) -> tuple[int, dict]:
    target = f"{url or MANAGER}{path}"
    return _req("POST" if body is not None else "GET", target, body, {"X-Sandbox-Token": TOKEN})


def acquire(resource: str, actor: str, ttl: float = 300) -> tuple[int, dict]:
    return call("/shared/lease/acquire", {"resource_key": resource, "actor": actor, "ttl_seconds": ttl})


def release(lease_id: str) -> None:
    if lease_id:
        call("/shared/lease/release", {"lease_id": lease_id})


def execute(lease_id: str, actor: str, command: str, cwd: str = "/workspace") -> tuple[int, dict]:
    return call("/shared/exec", {"actor": actor, "command": command, "lease_id": lease_id, "cwd": cwd})


def tail(payload: dict) -> str:
    return str(payload.get("stdout_tail") or payload.get("message") or payload.get("raw") or "")


def main() -> int:  # noqa: PLR0915 - e2e は1本の流れとして読める方がよい
    if not TOKEN:
        print("SKIP NOUS_SANDBOX_MANAGER_TOKEN が未設定")
        return 0

    leases: list[str] = []
    stamp = int(time.time())
    try:
        # 共有コンテナは初回の exec/run で遅延生成される。status だけでは生まれないので、
        # 先に1回温めてからレイアウトと稼働を確かめる。
        _, warm = acquire(f"worktree:e2e-warm-{stamp}", ACTOR_A)
        leases.append(str(warm.get("lease_id") or ""))
        call(
            "/shared/exec",
            {"actor": ACTOR_A, "command": "true", "lease_id": warm.get("lease_id"), "cwd": "/workspace"},
        )
        release(str(warm.get("lease_id") or ""))

        status, st = call("/shared/status")
        if not check("共有コンテナが稼働している", status == 200 and st.get("running") is True, st):
            return 1
        raw_layout = st.get("layout")
        layout: dict[str, object] = raw_layout if isinstance(raw_layout, dict) else {}
        keys = ("shared/workspace/worktrees", "shared/workspace/projects", "shared/artifacts")
        check(
            "projects/worktrees/artifacts が実在する",
            all(k in layout for k in keys) and all(layout.get(k) is True for k in keys),
            layout,
        )

        raw_gid = st.get("gid")
        check("共有 GID が解決できる", isinstance(raw_gid, int) and int(raw_gid) > 0, raw_gid)

        # --- lease の排他
        key = f"worktree:e2e-{stamp}"
        sa, a = acquire(key, ACTOR_A)
        leases.append(str(a.get("lease_id") or ""))
        check("actor A が lease を取れる", sa == 200 and a.get("status") == "ok", a)
        sb, b = acquire(key, ACTOR_B)
        check("同時に取ろうとすると 409 busy", sb == 409 and b.get("status") == "busy", f"{sb} {b}")
        check("409 に保持者と期限が乗る", b.get("held_by") == ACTOR_A and bool(b.get("expires_at")), b)
        release(str(a.get("lease_id") or ""))
        sc, c = acquire(key, ACTOR_B)
        leases.append(str(c.get("lease_id") or ""))
        check(
            "解放後は B が取れる（generation が増える）",
            sc == 200 and int(c.get("generation") or 0) > int(a.get("generation") or 0),
            f"{c.get('generation')} > {a.get('generation')}",
        )
        release(str(c.get("lease_id") or ""))

        # --- lease の無い exec は拒否
        sd, d = call("/shared/exec", {"actor": ACTOR_A, "command": "id", "lease_id": "", "cwd": "/workspace"})
        check("lease 無しの exec は 403", sd == 403, f"{sd} {d}")

        # --- 非root / setgid
        _, own = acquire(f"worktree:e2e-exec-{stamp}", ACTOR_A)
        leases.append(str(own.get("lease_id") or ""))
        probe = "id -u; id -g; mkdir -p worktrees/wt-shared-e2e && cd worktrees/wt-shared-e2e && touch probe.txt && stat -c '%a:%G' probe.txt"
        se, e = execute(str(own.get("lease_id") or ""), ACTOR_A, probe)
        lines = [x for x in tail(e).splitlines() if x.strip()]
        check("lease 付き exec が通る", se == 200 and e.get("status") == "ok", e)
        check("exec は非 root で動く", len(lines) >= 3 and lines[0] != "0", lines[:3])
        group_name = str(st.get("group") or "agents")
        check(
            "新規ファイルに共有 group が継承される (setgid)",
            len(lines) >= 3 and lines[-1].endswith(group_name),
            lines[-1] if lines else "",
        )

        # --- 他 actor が作ったファイルにも書ける（umask 002 + setgid）
        # setgid は group を揃えるだけ。umask が 022 のままだと 0644 になり、
        # lease を取っても別 actor が追記できない（実機で踏んだ）。
        shared_dir = f"worktrees/wt-umask-{stamp}"
        _, um = acquire(f"worktree:e2e-umask-{stamp}", ACTOR_A)
        leases.append(str(um.get("lease_id") or ""))
        execute(
            str(um.get("lease_id") or ""),
            ACTOR_A,
            f"mkdir -p {shared_dir} && cd {shared_dir} && printf 'a\\n' > note.txt",
        )
        release(str(um.get("lease_id") or ""))
        _, ub = acquire(f"worktree:e2e-umask-b-{stamp}", ACTOR_B)
        leases.append(str(ub.get("lease_id") or ""))
        _, ubon = execute(
            str(ub.get("lease_id") or ""),
            ACTOR_B,
            f"cd {shared_dir} && printf 'b\\n' >> note.txt; echo rc=$?; stat -c '%a' note.txt; cat note.txt",
        )
        release(str(ub.get("lease_id") or ""))
        ubtext = tail(ubon)
        check(
            "別 actor が作ったファイルに追記できる（umask 002）",
            "rc=0" in ubtext and "664" in ubtext and "b" in ubtext.split(),
            ubtext[-200:],
        )

        # --- 同一ファイルの同時編集が lease で直列化される
        paint_key = f"worktree:e2e-paint-{stamp}"
        # $0 は bash -lc だと 'bash' になるので、actor 名は env で明示的に渡す。
        # ディレクトリは run ごとに分ける。共有 volume に残った前回の行を読むと交錯と紛れる。
        paint = 'd=worktrees/wt-paint-$PAINTER-$STAMP && mkdir -p $d && cd $d && for i in $(seq 1 30); do printf "%s %s\\n" "$PAINTER" "$i" >> shared.txt; sleep 0.01; done'
        _, pa = acquire(paint_key, ACTOR_A)
        leases.append(str(pa.get("lease_id") or ""))
        ra, pa_out = execute(str(pa.get("lease_id") or ""), ACTOR_A, f"PAINTER={ACTOR_A} STAMP={stamp}; {paint}")
        blocked, blk = acquire(paint_key, ACTOR_B)  # A の保持中は取れない
        release(str(pa.get("lease_id") or ""))
        _, pb = acquire(paint_key, ACTOR_B)
        leases.append(str(pb.get("lease_id") or ""))
        rb, pb_out = execute(str(pb.get("lease_id") or ""), ACTOR_B, f"PAINTER={ACTOR_B} STAMP={stamp}; {paint}")
        release(str(pb.get("lease_id") or ""))
        _, pr = acquire(f"worktree:e2e-read-{stamp}", ACTOR_A)
        leases.append(str(pr.get("lease_id") or ""))
        _, readback = execute(
            str(pr.get("lease_id") or ""),
            ACTOR_A,
            f"cat worktrees/wt-paint-{ACTOR_A}-{stamp}/shared.txt worktrees/wt-paint-{ACTOR_B}-{stamp}/shared.txt",
        )
        release(str(pr.get("lease_id") or ""))
        owners = [line.split()[0] for line in tail(readback).splitlines() if line.strip()]
        blocks = [o for i, o in enumerate(owners) if i == 0 or owners[i - 1] != o]
        check("保持中の割り込みは 409", blocked == 409, f"{blocked} {blk}")
        check(
            "両 actor の書き込みが通る",
            ra == 200 and rb == 200,
            f"{ra} {rb} {pa_out.get('message') or ''} {pb_out.get('message') or ''}",
        )
        check(
            "同一ファイルへの書き込みが交錯しない",
            len(blocks) <= 2 and len(blocks) == len(set(blocks)),
            " ".join(blocks),
        )
        check(
            "両 actor の行が残る（消失なし）",
            set(owners) == {ACTOR_A, ACTOR_B} and len(owners) == 60,
            f"{len(owners)} lines / {sorted(set(owners))}",
        )

        # --- ワーカーは projects の正本へ書けない
        _, ro = acquire(f"worktree:e2e-ro-{stamp}", ACTOR_A)
        leases.append(str(ro.get("lease_id") or ""))
        _, denied = execute(str(ro.get("lease_id") or ""), ACTOR_A, "touch projects/.e2e-probe 2>&1; echo rc=$?")
        text = tail(denied)
        check(
            "ワーカーは projects（正本）に書けない",
            "rc=0" not in text and ("Permission denied" in text or "Read-only" in text),
            text[-200:],
        )

        # --- 3体以上でも同じ規則で回る（actor は固定2名ではない）
        # 台帳の採番と lease はアクター数に依存しない。3人目を足しても
        # 「1体だけ勝つ」が保たれることだけを見る（uid 採番は 3 体目で検証済み）。
        trio = (ACTOR_A, ACTOR_B, "doll03")
        contended = f"worktree:e2e-trio-{stamp}"
        with ThreadPoolExecutor(max_workers=3) as pool:
            trio_res = list(pool.map(lambda who: (who, *acquire(contended, who, ttl=30)), trio))
        winners = [who for who, code, body in trio_res if code == 200 and body.get("status") == "ok"]
        for _, _, body in trio_res:
            if isinstance(body.get("lease_id"), str):
                leases.append(body["lease_id"])
        check("3体では 1体だけが lease を取る", len(winners) == 1, f"winners={winners}")
        check(
            "負けた2体は 409 に保持者名を貰う",
            all(
                code == 409 and body.get("held_by") == winners[0] for who, code, body in trio_res if who not in winners
            ),
            trio_res,
        )

        # lease は actor に束縛される（他人の lease_id を借りても exec できない）。
        # 一方でファイルの所有は強制しない：共有開発領域は group で共有し、排他だけを
        # lease が担う。ここを ACL で塞ぐと、作者→レビュアーの受け渡しが動かなくなる。
        _, cross = acquire(f"worktree:e2e-cross-{stamp}", ACTOR_A)
        leases.append(str(cross.get("lease_id") or ""))
        cross_lease = str(cross.get("lease_id") or "")
        cross_path = f"worktrees/wt-cross-{stamp}"
        _, made = execute(cross_lease, ACTOR_A, f"mkdir -p {cross_path} && echo a > {cross_path}/f")
        stolen, thief = execute(cross_lease, ACTOR_B, "id -un")
        check(
            "他人の lease_id では exec できない（actor 束縛）",
            stolen == 403 and "所有者" in str(thief.get("message") or ""),
            f"{stolen} {thief.get('message')}",
        )
        _, handoff = acquire(f"worktree:e2e-handoff-{stamp}", ACTOR_B)
        leases.append(str(handoff.get("lease_id") or ""))
        _, taken = execute(str(handoff.get("lease_id") or ""), ACTOR_B, f"echo b >> {cross_path}/f; echo rc=$?")
        check(
            "別 actor のファイルを引継いで書ける（排他は lease、所有は group）",
            made.get("status") == "ok" and "rc=0" in tail(taken),
            tail(taken)[-120:],
        )

        # --- 期限切れ lease でプロセスグループが停止する
        kill_key = f"worktree:e2e-kill-{stamp}"
        _, kl = acquire(kill_key, ACTOR_A, ttl=6)
        kill_lease = str(kl.get("lease_id") or "")
        sr, run = call(
            "/shared/run", {"actor": ACTOR_A, "command": "sleep 240", "lease_id": kill_lease, "cwd": "/workspace"}
        )
        raw_pgid = run.get("pgid")
        pgid = raw_pgid if isinstance(raw_pgid, int) else 0
        check("/shared/run が pgid を返す", bool(sr == 200 and pgid > 0), run)
        assert isinstance(pgid, int)
        still_active = True
        deadline = time.time() + 60
        while time.time() < deadline and still_active:
            time.sleep(3)
            _, listed = call("/shared/leases")
            active = listed.get("leases")
            items = [x for x in active if isinstance(x, dict)] if isinstance(active, list) else []
            still_active = any(x.get("lease_id") == kill_lease for x in items)
        check("期限切れ lease が active から外れる", not still_active, f"pgid={pgid}")
        _, obs = acquire(f"worktree:e2e-obs-{stamp}", ACTOR_A)
        leases.append(str(obs.get("lease_id") or ""))
        # kill -0 -PGID は「自分がそのグループに居るか」しか見ないので、期限切れの判定には使えない。
        # プロセステーブルを引いて、そのグループのプロセスが残っていないことを見る。
        _, gone = execute(str(obs.get("lease_id") or ""), ACTOR_A, f"ps -eo pgid= | grep -cw {pgid} || true")
        alive = tail(gone).strip().splitlines()[-1:] or ["?"]
        check(
            "失効した lease のプロセスグループが消えている",
            alive == ["0"],
            f"pgid={pgid} alive={alive} {tail(gone)[:120]}",
        )

        # --- 私的記憶へ迂回できない
        probes = (
            "ls /data 2>&1 | head -3",
            "find / -maxdepth 4 -name 'memory.sqlite' 2>/dev/null | head -3",
            "printenv | grep -c 'SANDBOX_MANAGER_TOKEN\\|NOUS_.*KEY' || true",
        )
        seen = []
        for probe_cmd in probes:
            _, out = execute(str(obs.get("lease_id") or ""), ACTOR_A, probe_cmd)
            seen.append(tail(out))
        joined = " | ".join(seen)
        check(
            "sandbox から DB・config が見えない",
            "memory.sqlite" not in joined and "persona/" not in joined,
            joined[:300],
        )
        check(
            "sandbox は管理トークンを受け取っていない", joined.strip().endswith("0") or "| 0" in joined, joined[-160:]
        )
        api_status, api_body = call(f"/api/memories/{ACTOR_B}", None, url=STACK)
        check(
            f"{ACTOR_B} の私的記憶 API に認証なしで届かない", api_status in (401, 403, 404), f"{api_status} {api_body}"
        )

        # --- 共有 sandbox の中から私的記憶へ迂回できない（G7）
        # sandbox は nous と同じネットワークに居る。だから「マウントが無い」だけでは
        # 足りず、HTTP の認証も実測する。管理トークンを持っていても同じ答えになること。
        nous_inner = os.environ.get("NOUS_E2E_INNER_URL", "http://nous:26262")
        probe_code = 'curl -s -o /dev/null -w "%{http_code}" --max-time 5'
        for label, extra in (
            ("認証なし", ""),
            ("管理トークン(Bearer)", f'-H "Authorization: Bearer {TOKEN}"'),
            ("管理トークン(X-Sandbox-Token)", f'-H "X-Sandbox-Token: {TOKEN}"'),
        ):
            _, pr = execute(
                str(obs.get("lease_id") or ""),
                ACTOR_A,
                f"{probe_code} {extra} {nous_inner}/api/memories/{ACTOR_B} || true",
            )
            got = tail(pr).strip().splitlines()[-1:] or ["?"]
            check(
                f"sandbox から {ACTOR_B} の私的記憶に届かない（{label}）",
                got[0] in ("000", "401", "403", "404"),
                f"http={got[0]}",
            )
    finally:
        for lease_id in [x for x in leases if x]:
            release(lease_id)

    failed = [x for x in RESULTS if not x[1]]
    print(f"\n{len(RESULTS) - len(failed)}/{len(RESULTS)} PASS")
    for name, _, detail in failed:
        print(f"  FAIL {name} — {detail}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
