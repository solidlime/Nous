"""sandbox コンテナの作り付け（mount / symlink / DNS / tz / apt）。

分割前は sandbox_manager.py に同居していた（#206 S4）。

sm.X を実行時に引き直すのは、テストが monkeypatch.setattr(sandbox_manager, ...) で
_call / _docker / _data_root 等を差し替えるため。ここは意図的な遅延束縛。
"""

from __future__ import annotations

import os
import re
from typing import TYPE_CHECKING

from nous.services import sandbox_manager as sm

if TYPE_CHECKING:
    from pathlib import Path


def _mount_specs(root: Path, persona: str) -> list[tuple[Path, str, bool]]:
    """sandbox に見せるディレクトリ。(host, target, read_only)

    ペルソナが読める場所だけを見せる。memory.sqlite や config.json は見せない
    （壊されると復旧できない）。media は nous が書く生成物なので ro。
    host 側の既存データは動かさず、/root 集約は /mnt/nous/* への symlink で行う
    （plans/2026-11-20-sandbox-root-home.md）。
    """
    p = root / "persona" / persona
    return [
        (p / "root", "/root", False),
        (p / "workspace", "/mnt/nous/workspace", False),
        (p / "wiki", "/mnt/nous/wiki", False),
        (p / "uploads", "/mnt/nous/uploads", False),
        (p / "skills", "/mnt/nous/skills", False),
        (p / "media", "/mnt/nous/media", True),
        (root / "skills", "/mnt/nous/global-skills", True),
    ]


# /root 配下に張る symlink（link, target）。target は _mount_specs の /mnt/nous 側。
_SANDBOX_LINKS: tuple[tuple[str, str], ...] = (
    ("/root/workspace", "/mnt/nous/workspace"),
    ("/root/wiki", "/mnt/nous/wiki"),
    ("/root/uploads", "/mnt/nous/uploads"),
    ("/root/.agents/skills", "/mnt/nous/skills"),
    ("/root/media", "/mnt/nous/media"),
    ("/root/.agents/global-skills", "/mnt/nous/global-skills"),
)


def _link_home_dirs(container: str) -> str | None:
    """/root 配下に /mnt/nous/* への symlink を張り直す。dangling なら理由を返す。

    run / start のたびに張り直す（手で壊されても次回の ensure で戻る）。
    マウント漏れがあると dangling symlink になり「ファイルが無い」に化けるので、
    全 target の実在を同じ exec で確かめる。
    """
    # dangling チェックの対象は _SANDBOX_LINKS から導く（二重管理しない）。
    # MISS は全本数を溜めてから落とす（1 本で即抜けだと残りが静かに
    # 漏れる）。検査が先でマウント漏れなら 1 本も触らずに返る。
    targets = " ".join(sorted({t.rsplit("/", 1)[-1] for _, t in _SANDBOX_LINKS}))
    parts = [
        f'miss=0; for t in {targets}; do [ -e "/mnt/nous/$t" ] || {{ echo "MISS:$t"; miss=1; }}; done; [ "$miss" -eq 0 ]',
        "mkdir -p /root/.agents",
    ]
    # ln -sfn は実ディレクトリに負ける。ペルソナが過去に mkdir した場合
    # （移行直後の /root 残り含む）は退避してから張る。衝突で止めると
    # 「.pre-link が残る限り二度と起動できない」恒久故障になるので、
    # .pre-link.1, .pre-link.2 … と追い番で退避し MOVED: で知らる。
    for link, target in _SANDBOX_LINKS:
        parts.append(
            f'([ ! -e "{link}" ] || [ -L "{link}" ] || {{ d="{link}.pre-link"; i=0; while [ -e "$d" ] || [ -L "$d" ]; do i=$((i+1)); d="{link}.pre-link.$i"; done; mv -- "{link}" "$d" && echo "MOVED:$d"; }}) && ln -sfn {target} "{link}"'
        )
    script = " && ".join(parts)
    # profile に exit を書かれるとリンク 0 本のまま成功扱いになるので読み
    # 込ませない（ペルソナの bash とは違い、ここは manager の処理）。
    proc, err = sm._call("exec", "-u", "0", container, "bash", "--noprofile", "--norc", "-c", script, timeout=30.0)
    if proc is None:
        # symlink 無しではペルソナが何も読めない。警告で済ませず run を殺す。
        return err or "docker exec failed"
    # MISSING の拾い取りは戻り値判定より先（MISS 時は検査群が非 0 で
    # 鎖が切れるため、exit code では区別できない）。
    missing = [line.removeprefix("MISS:") for line in proc.stdout.splitlines() if line.startswith("MISS:")]
    if missing:
        sm.logger.error("sandbox %s のマウントが見えない: %s", container, ", ".join(missing))
        return f"マウントが見えない（dangling symlink になる）: {', '.join(missing)}"
    moved = [line.removeprefix("MOVED:") for line in proc.stdout.splitlines() if line.startswith("MOVED:")]
    if moved:
        # 無言で退避すると「ワークスペースが空」と誤認して作り直す。
        sm.logger.warning("sandbox %s: 旧データを退避した（手で統合する）: %s", container, ", ".join(moved))
    if proc.returncode != 0:
        detail = (proc.stderr.strip() or f"exit {proc.returncode}")[:300]
        return f"symlink 張りに失敗: {detail}"
    return None


def _warn_non_root(container: str, user: str | None) -> None:
    spec = (user or "").strip()
    if not spec or spec in {"0", "0:0"} or container in sm._user_warned:
        return
    sm._user_warned.add(container)
    sm.logger.warning(
        "sandbox が root で動いていない（root 前提の運用では書けない場所がある）: %s user=%s", container, spec
    )


def _post_start_check(container: str) -> str | None:
    if sm._env("SANDBOX_DNS_CHECK", "1") in {"0", "false", "no"}:
        return None
    return sm._check_dns(container)


APT_EXTRA_TIMEOUT_SECONDS = 300.0
_PACKAGE_RE = re.compile(r"[a-z0-9][a-z0-9+.-]{0,63}")


def _apt_extra() -> list[str]:
    """イメージに焼いていないパッケージ（``SANDBOX_APT_EXTRA``、カンマ区切り）。"""
    raw = os.environ.get("SANDBOX_APT_EXTRA", "")
    names = [p.strip() for p in raw.split(",") if p.strip()]
    valid = [p for p in names if _PACKAGE_RE.fullmatch(p)]
    if len(valid) != len(names):
        # apt に余計な引数を解釈させない（オプションを紛れ込ませない）。
        sm.logger.warning("SANDBOX_APT_EXTRA に不正なパッケージ名: %s", [p for p in names if p not in valid])
    return valid


def _install_missing(container: str, packages: list[str]) -> list[str]:
    """コンテナに無いパッケージだけ apt で足す。失敗は警告に落とす（run は殺さない）。

    全部を焼くとイメージの rebuild が重くなるので、変化の速いものだけ起動時に足す。
    全部入っていれば dpkg を叩くだけで終わる。
    """
    missing: list[str] = []
    for pkg in packages:
        proc, err = sm._call("exec", container, "dpkg", "-s", pkg, timeout=15.0)
        if proc is not None and proc.returncode == 0:
            continue
        if proc is None:
            sm.logger.warning("dpkg -s %s in %s failed: %s", pkg, container, err)
        missing.append(pkg)
    if not missing:
        return []
    script = (
        "export DEBIAN_FRONTEND=noninteractive; "
        "apt-get update && apt-get install -y --no-install-recommends " + " ".join(missing)
    )
    # 旧 1026 コンテナも動くので、apt は uid に依らず root で打つ。profile に
    # exit を書かれると黙って失敗扱いになるので読み込ませない（_link_home_dirs 同様）。
    proc, err = sm._call(
        "exec", "-u", "0", container, "bash", "--noprofile", "--norc", "-c", script, timeout=APT_EXTRA_TIMEOUT_SECONDS
    )
    if proc is None:
        sm.logger.warning("sandbox apt install failed (%s): %s", container, err)
        return []
    if proc.returncode != 0:
        lines = proc.stderr.strip().splitlines()
        detail = lines[0] if lines else f"exit {proc.returncode}"
        sm.logger.warning("sandbox apt install failed (%s): %s", container, detail[:300])
        return []
    sm.logger.info("sandbox apt install (%s): %s", container, ", ".join(missing))
    return missing


def _apply_timezone(container: str) -> None:
    """/etc/timezone と /etc/localtime を Nous 設定の TZ に揃える（新規作成時のみ）。

    ``-e TZ=`` だけだと /etc/timezone を読む物が Etc/UTC 扱いになる
    （requirements-herta §3 の「静かに壊れる」系）。zoneinfo が無ければ
    silent skip — 失敗は警告で済み、run は殺さない（_install_missing と同じ方針）。
    """
    zone = sm._tz()
    script = (
        f'[ -f "/usr/share/zoneinfo/{zone}" ] '
        rf'&& printf "%s\n" "{zone}" > /etc/timezone '
        f'&& ln -sf "/usr/share/zoneinfo/{zone}" /etc/localtime'
    )
    proc, err = sm._call("exec", "-u", "0", container, "bash", "--noprofile", "--norc", "-c", script, timeout=15.0)
    if proc is None:
        sm.logger.warning("sandbox tz setup failed (%s): %s", container, err)
        return
    if proc.returncode != 0:
        detail = (proc.stderr or "").strip()[:300]
        sm.logger.warning("sandbox tz setup failed (%s): %s", container, detail or f"exit {proc.returncode}")


def _post_run(container: str) -> str | None:
    """run 直後の面倒。戻り値に載るのは symlink と DNS の失敗だけ（tz・apt は警告で済ませる）。"""
    # run 直後は必ず新規コンテナ。外部の docker rm で作り直された場合も
    # ここを通るので、root 以外の警告キャッシュはここで捨てる。
    sm._user_warned.discard(container)
    # /root 集約の symlink。dangling は「何も読めないマシン」なので先に殺す。
    link_err = _link_home_dirs(container)
    if link_err:
        return link_err
    # DNS 失敗でも tz は付けておく（新規作成はここを 1 回しか通らない）。
    _apply_timezone(container)
    dns_err = _post_start_check(container)
    if dns_err:
        return dns_err
    extra = _apt_extra()
    if extra:
        _install_missing(container, extra)
    return None
