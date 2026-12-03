"""sandbox manager の HTTP ルート。

分割前は sandbox_manager.py に同居していた（#206 S4）。

sm.X を実行時に引き直すのは、テストが monkeypatch.setattr(sandbox_manager, ...) で
_call / _docker / _data_root 等を差し替えるため。ここは意図的な遅延束縛。
"""

from __future__ import annotations

import time
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, FastAPI, HTTPException
from pydantic import BaseModel

from nous.services import sandbox_manager as sm

router = APIRouter()


class ExecRequest(BaseModel):
    persona: str
    command: str
    cwd: str | None = None
    timeout_seconds: float | None = None
    image: str | None = None
    network: str | None = None
    memory: str | None = None
    idle_minutes: float | None = None


class PersonaRequest(BaseModel):
    persona: str
    image: str | None = None
    network: str | None = None
    memory: str | None = None
    idle_minutes: float | None = None


class RestoreRequest(BaseModel):
    persona: str
    # 必須にすると FastAPI が 422 を返し {status:"error"} 契約を破る。空は _IMAGE_RE が弾く。
    image: str = ""
    # 消す前の network/memory を引き継がないと、復元直後に既定値で run し直すことになる。
    network: str | None = None
    memory: str | None = None


@router.post("/exec", dependencies=[Depends(sm._auth)])
def exec_in_sandbox(req: ExecRequest) -> dict:
    persona = sm._persona(req.persona)
    if not req.command.strip():
        raise HTTPException(status_code=400, detail="command が空")
    # 実行中に idle 掃除が SIGTERM を打たないよう、ensure より先に印を付ける。
    if req.idle_minutes and req.idle_minutes > 0:
        sm._idle_override[persona] = max(1.0, min(600.0, req.idle_minutes))
    mine = time.time()
    sm._last_used[persona] = mine
    sm._enter(persona)
    try:
        err = sm._ensure(persona, image=req.image, network=req.network, memory=req.memory)
        if err:
            # 記録は消さず期限切れ扱いにする。消すと stop と交差した際に、
            # start で戻したコンテナが idle 判定から外れる（次スイープが stop → pop）。
            # 0.0 は mine がまだ現値のときだけ書く。ensure の遅い間に並行 exec が
            # 新しい時刻を書いていたら、そちらを壊さない。
            # shortcut: compare と代入は不可分でない。潰れるのは並行 exec の新値だが、
            # stop/start 1回で済むので全永続運用では無害。厳密に守るなら全 writer を lock する。
            if sm._last_used.get(persona) == mine:
                sm._last_used[persona] = 0.0
            return sm._failure(err)
        args = ["exec"]
        if req.cwd:
            args += ["-w", req.cwd]
        limit = sm._exec_timeout(req.timeout_seconds, sm._idle_override.get(persona, sm._idle_minutes()))
        # 外側の subprocess timeout だけだとコンテナ内のプロセスが残る。
        # 内側で timeout(1) を噛ませ、打ち切ったら exit 124 で返す。
        args += [
            sm._container(persona),
            "timeout",
            "-k",
            "5",
            str(max(1, int(limit))),
            "bash",
            "-lc",
            req.command,
        ]
        proc, err = sm._call(*args, timeout=limit + 10.0)
    finally:
        sm._leave(persona)
    if proc is None:
        return sm._failure(f"{err or 'docker exec failed'}（コンテナ内では継続中の可能性がある）")

    stdout_tail, out_cut = sm._tail(proc.stdout, sm.TAIL_LINES)
    stderr_tail, err_cut = sm._tail(proc.stderr, sm.TAIL_LINES)
    sm._last_used[persona] = time.time()
    return {
        "status": "ok" if proc.returncode == 0 else "error",
        "exit_code": proc.returncode,
        "stdout_tail": stdout_tail,
        "stderr_tail": stderr_tail,
        "truncated": out_cut or err_cut,
        "log_path": sm._write_log(persona, req.command, proc.stdout, proc.stderr),
    }


SNAPSHOT_TIMEOUT_SECONDS = 300.0


@router.post("/snapshot", dependencies=[Depends(sm._auth)])
def snapshot_sandbox(req: PersonaRequest) -> dict:
    persona = sm._persona(req.persona)
    name = sm._container(persona)
    cid, err = sm._container_id(name)
    if err:
        return sm._failure(err)
    if cid is None:
        # snapshot は「実在するマシンの状態保存」。無ければ作らない。
        return sm._failure(f"{name} が無い（snapshot は実在するコンテナにだけ取れる）")
    base = req.image or sm._env("SANDBOX_IMAGE", "ubuntu:24.04")
    if not sm._IMAGE_RE.fullmatch(base):
        return sm._failure(f"image {base!r} が不正")
    repo = sm._image_repo(base)
    # repo が空・末尾 / だと commit は失敗する方向にしか倒れないので、ここで止める。
    if not repo or repo.endswith("/"):
        return sm._failure(f"image {base!r} の repository 部が不正")
    image = f"{repo}:{persona}-snap-{datetime.now(UTC).strftime('%Y%m%d-%H%M%S-%f')}"
    # --pause=false: commit 中も exec を止めない。瞬間の整合性は保証しない（docs 参照）。
    proc, err = sm._call("commit", "--pause=false", cid, image, timeout=SNAPSHOT_TIMEOUT_SECONDS)
    if proc is None:
        return sm._failure(err or "docker commit failed")
    if proc.returncode != 0:
        return sm._failure(proc.stderr.strip() or "docker commit failed")
    return {"status": "ok", "image": image}


@router.post("/restore", dependencies=[Depends(sm._auth)])
def restore_sandbox(req: RestoreRequest) -> dict:
    persona = sm._persona(req.persona)
    if not sm._IMAGE_RE.fullmatch(req.image or ""):
        return sm._failure(f"image {req.image!r} が不正")
    name = sm._container(persona)
    # idle 掃除が復元途中のコンテナを stop しに来ないよう、先に利用時刻を入れる。
    sm._last_used[persona] = time.time()
    # restore は rm と run をまたぐので、exec のような並行実行を原子に拒否する必要がある。
    if not sm._enter_exclusive(persona):
        return sm._failure(f"{persona} は実行中（exec の終了後に restore する）")
    try:
        with sm._ensure_lock(persona):
            cid, err = sm._container_id(name)
            if err:
                return sm._failure(err)
            if cid is not None:
                # 名前でなく ID で消す（inspect と rm の間に同名で作り直されても消さない）。
                proc_rm, rerr = sm._call("rm", "-f", cid)
                if proc_rm is None:
                    return sm._failure(rerr or "docker rm failed")
                if proc_rm.returncode != 0 and not sm._missing(proc_rm.stderr):
                    return sm._failure(proc_rm.stderr.strip() or "docker rm failed")
            # _ensure だとロックを二重取得するので _ensure_inner を直に呼ぶ。
            eerr = sm._ensure_inner(persona, image=req.image, network=req.network, memory=req.memory)
            if eerr:
                return sm._failure(eerr)
            # 事後検証: 実際に要求イメージで動いているか（既存 running を掴む競合の保険）。
            state, ierr = sm._call(
                "inspect",
                "--format",
                '{{.Config.Image}} {{index .Config.Labels "com.nous.sandbox"}}',
                name,
                timeout=30.0,
            )
            if state is None:
                return sm._failure(ierr or "docker inspect failed")
            if state.returncode != 0:
                # コンテナ消滅 / sock の権限エラーを「ラベルが無い」と誤診しない。
                return sm._failure(f"inspect 失敗: {state.stderr.strip()[:200]}")
            actual, _, label = state.stdout.strip().partition(" ")
            if label.strip() != "1":
                return sm._failure(f"{name} は nous の sandbox ではない（com.nous.sandbox ラベルが無い）")
            if actual != req.image:
                return sm._failure(f"復元できなかった（{actual} で稼働中）")
        sm._last_used[persona] = time.time()
        return {"status": "ok"}
    finally:
        sm._leave(persona)


@router.get("/list", dependencies=[Depends(sm._auth)])
def list_sandboxes() -> dict:
    proc, err = sm._call("ps", "-a", "--filter", "label=com.nous.sandbox=1", "--format", "{{.Names}}\t{{.State}}")
    if proc is None or proc.returncode != 0:
        return {"sandboxes": [], "error": err or (proc.stderr.strip() if proc else "docker ps failed")}
    sandboxes = []
    for line in proc.stdout.splitlines():
        name, _, state = line.partition("\t")
        if not name.endswith("-sandbox"):
            continue
        persona = name[: -len("-sandbox")]
        sandboxes.append(
            {
                "persona": persona,
                "container": name,
                "running": state.strip() == "running",
                "last_used": sm._iso(sm._last_used.get(persona)),
            }
        )
    return {"sandboxes": sandboxes}


@router.post("/touch", dependencies=[Depends(sm._auth)])
def touch_sandbox(req: PersonaRequest) -> dict:
    sm._last_used[sm._persona(req.persona)] = time.time()
    return {"status": "ok"}


@router.get("/health")
def health() -> dict:
    # HTTP が上がっているだけでは意味がない。sock が死んでいれば degraded を返す。
    proc, err = sm._call("version", "--format", "{{.Server.Version}}", timeout=5.0)
    if proc is None or proc.returncode != 0:
        return {"status": "degraded", "docker": err or (proc.stderr.strip() if proc else "unavailable")}
    return {"status": "ok", "docker": proc.stdout.strip()}


def register_routes(app: FastAPI) -> None:
    app.include_router(router)
