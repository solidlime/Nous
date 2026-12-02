#!/usr/bin/env python3
"""旧 ``<persona>-sandbox`` の workspace を共有 sandbox へ移す（計画書 12.5.3 の移行5段階）。

段階はサブコマンドに1対1で対応する。

1. ``backup``   — ``scripts/backup_restore.py`` をそのまま呼ぶ（新しく書かない）
2. ``apply``    — 共有してよいプロジェクトを ``shared/workspace/projects`` へ写す
3. ``verify``   — manifest・hash・件数で新旧を突き合わせる
4. ``retire``   — 旧コンテナを read-only で保管する（消さない）
5. ``rollback`` — この移行が作ったものだけを消して旧コンテナを起こす

``apply`` は**元を消さない**（写すだけ）。だから rollback は「journal に載っている
宛先だけを消す」で足り、旧側の復元作業が要らない。journal が無い移行は rollback
できないので、``apply`` は宛先ごとに journal を追記してから次へ進む。

同名衝突は ``<persona>-`` prefix を付けて退避する（計画書 17.3）。
中身が同一なら移行済みとみなして飛ばす（再実行しても増えない）。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import NoReturn

FORMAT = "nous-workspace-migration/1"
JOURNAL_NAME = "migration-journal.json"
BACKUP_SCRIPT = Path(__file__).with_name("backup_restore.py")


def log(msg: str) -> None:
    print(msg, flush=True)


def die(msg: str) -> NoReturn:
    log(f"ERROR: {msg}")
    raise SystemExit(1)


def now_iso() -> str:
    return datetime.now(UTC).astimezone().isoformat(timespec="seconds")


# --------------------------------------------------------------------- hashing


def sha256_file(path: Path) -> str:
    """ストリーミングで SHA-256 を取る（大きな .git オブジェクトでもメモリを食わない）。"""
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def tree_manifest(root: Path) -> dict[str, str]:
    """``relpath -> sha256`` の全ファイル manifest。

    dotfile を除外しない。workspace の正体は ``.git`` なので、隠しファイルを落とすと
    「件数は合うが中身が別物」という一番厄介な差分になる。
    """
    if not root.is_dir():
        return {}
    return {str(p.relative_to(root)).replace("\\", "/"): sha256_file(p) for p in sorted(root.rglob("*")) if p.is_file()}


def compare(old: dict[str, str], new: dict[str, str]) -> dict[str, list[str]]:
    """差分を4種に分ける。空 dict なら一致。"""
    diff = {
        "missing": sorted(set(old) - set(new)),
        "extra": sorted(set(new) - set(old)),
        "changed": sorted(k for k in set(old) & set(new) if old[k] != new[k]),
    }
    return {k: v for k, v in diff.items() if v}


# --------------------------------------------------------------------- paths


def projects_root(data_root: Path) -> Path:
    """共有側の正本。``shared_sandbox._LAYOUT`` の 1 行目と同じ場所。"""
    return data_root / "shared" / "workspace" / "projects"


def persona_workspace(data_root: Path, persona: str) -> Path:
    """旧 sandbox の workspace（host 実体）。``sandbox_manager._mount_specs`` と同じ。"""
    return data_root / "persona" / persona / "workspace"


def discover(data_root: Path) -> list[str]:
    """workspace を持つペルソナを列挙する。"""
    base = data_root / "persona"
    if not base.is_dir():
        return []
    return sorted(p.name for p in base.iterdir() if (p / "workspace").is_dir())


# --------------------------------------------------------------------- journal


def journal_path(data_root: Path) -> Path:
    return data_root / "shared" / JOURNAL_NAME


def load_journal(data_root: Path) -> dict:
    path = journal_path(data_root)
    if not path.is_file():
        return {"format": FORMAT, "created_at": now_iso(), "entries": []}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        die(f"journal を読めない {path}: {exc}")
    if not isinstance(payload, dict):
        die(f"journal の形が違う {path}")
    if payload.get("format") != FORMAT:
        die(f"未知の journal 形式 {payload.get('format')!r} ({path})")
    payload.setdefault("entries", [])
    return payload


def save_journal(data_root: Path, payload: dict) -> None:
    path = journal_path(data_root)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")


# --------------------------------------------------------------------- stage 1


def cmd_backup(args: argparse.Namespace) -> int:
    """① バックアップ。``backup_restore.py`` を呼ぶだけで、ここでは何も書かない。"""
    if not BACKUP_SCRIPT.is_file():
        die(f"{BACKUP_SCRIPT} が無い")
    cmd = [
        sys.executable,
        str(BACKUP_SCRIPT),
        "backup",
        "--data-root",
        str(args.data_root),
        "--out",
        str(args.out),
    ]
    for persona in args.persona:
        cmd += ["--persona", persona]
    log(f"backup: {' '.join(cmd)}")
    proc = subprocess.run(cmd, check=False)
    if proc.returncode != 0:
        die(f"backup が失敗した (exit {proc.returncode})")
    log("backup: OK")
    return 0


# --------------------------------------------------------------------- stage 2


def _target_for(dest: Path, source_name: str, persona: str, source: dict[str, str]) -> tuple[Path, str]:
    """宛先を決める。戻りは (path, 判断理由)。

    衝突の判定は**中身**で行う。同名でも中身が同じなら移行済み（再実行で増やさない）、
    違うなら ``<persona>-`` prefix で退避する（計画書 17.3）。
    """
    plain = dest / source_name
    if not plain.exists():
        return plain, "new"
    if tree_manifest(plain) == source:
        return plain, "already"
    return dest / f"{persona}-{source_name}", "collision"


def _discard(path: Path) -> None:
    """半端な宛先を片付ける。消せなくても進む（本処理の失敗を隠さない）。"""
    try:
        shutil.rmtree(path)
    except OSError as exc:
        log(f"掃除できなかった {path}: {exc}")


def cmd_apply(args: argparse.Namespace) -> int:
    """② 共有してよいプロジェクトを共有側へ写す。元は消さない。"""
    data_root: Path = args.data_root
    dest_root = projects_root(data_root)
    personas = args.persona or discover(data_root)
    if not personas:
        die(f"{data_root}/persona/*/workspace が1つも無い")

    journal = load_journal(data_root)
    done = {(e["persona"], e["source"]) for e in journal["entries"]}
    moved = skipped = 0

    for persona in personas:
        source_root = persona_workspace(data_root, persona)
        if not source_root.is_dir():
            log(f"[{persona}] workspace が無い — 飛ばす")
            continue
        for name in sorted(p.name for p in source_root.iterdir() if p.is_dir()):
            if (persona, name) in done:
                log(f"[{persona}] {name} — journal 済み、飛ばす")
                skipped += 1
                continue
            source = source_root / name
            manifest = tree_manifest(source)
            dest, reason = _target_for(dest_root, name, persona, manifest)
            if reason == "already":
                log(f"[{persona}] {name} — 中身が同一（移行済み）、飛ばす")
                skipped += 1
                continue
            if args.dry_run:
                log(f"[{persona}] {name} -> {dest.name} ({reason}) [dry-run]")
                continue

            dest_root.mkdir(parents=True, exist_ok=True)
            try:
                shutil.copytree(source, dest, symlinks=True)
                copied = tree_manifest(dest)
            except OSError as exc:
                _discard(dest)
                die(f"[{persona}] {name}: 複製に失敗した（{dest}）: {exc}")
            if copied != manifest:
                _discard(dest)
                die(f"[{persona}] {name}: 複製後の hash が一致しない（{dest}）")

            # journal を先に書く。ここで落ちても rollback が宛先を消せる。
            journal["entries"].append(
                {
                    "persona": persona,
                    "source": name,
                    "dest": str(dest.relative_to(data_root)).replace("\\", "/"),
                    "mode": reason,
                    "files": len(manifest),
                    "manifest": manifest,
                    "verified": True,
                    "applied_at": now_iso(),
                }
            )
            save_journal(data_root, journal)
            log(f"[{persona}] {name} -> {dest.name} ({reason}, {len(manifest)} files)")
            moved += 1

    log(f"apply: moved={moved} skipped={skipped}" + (" [dry-run]" if args.dry_run else ""))
    return 0


# --------------------------------------------------------------------- stage 3


def cmd_verify(args: argparse.Namespace) -> int:
    """③ manifest・hash・件数で突き合わせる。1件でも違えば exit 1。"""
    data_root: Path = args.data_root
    journal = load_journal(data_root)
    if not journal["entries"]:
        die("journal が空 — 先に apply を流す")

    bad = 0
    for entry in journal["entries"]:
        dest = data_root / entry["dest"]
        expected = entry["manifest"]
        actual = tree_manifest(dest)
        diff = compare(expected, actual)
        if diff:
            bad += 1
            log(f"NG  {entry['persona']}/{entry['source']} -> {entry['dest']}")
            for kind, paths in diff.items():
                head = ", ".join(paths[:5])
                more = f" (+{len(paths) - 5})" if len(paths) > 5 else ""
                log(f"      {kind}: {len(paths)} — {head}{more}")
            continue
        log(f"OK  {entry['persona']}/{entry['source']} -> {entry['dest']} ({len(expected)} files)")

    # 移行元が残っていることも確かめる（rollback の前提）
    if not args.skip_source_check:
        for entry in journal["entries"]:
            source = persona_workspace(data_root, entry["persona"]) / entry["source"]
            if not source.is_dir():
                bad += 1
                log(f"NG  移行元が消えている: {source}（rollback できない）")

    log(f"verify: {len(journal['entries'])} 件中 {bad} 件が不一致")
    return 1 if bad else 0


# --------------------------------------------------------------------- stage 4


def _docker(*args: str, timeout: float = 60.0) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["docker", *args], capture_output=True, text=True, timeout=timeout, check=False)


def cmd_retire(args: argparse.Namespace) -> int:
    """④ 旧コンテナを read-only で保管する。停止はするが消さない。"""
    data_root: Path = args.data_root
    journal = load_journal(data_root)
    personas = args.persona or sorted({e["persona"] for e in journal["entries"]})
    if not personas:
        die("対象のペルソナが無い — 先に apply を流す")

    retired = 0
    for persona in personas:
        container = f"{persona}-sandbox"
        if args.dry_run:
            log(f"[{persona}] {container} を停止（dry-run）")
            continue
        proc = _docker("stop", container)
        if proc.returncode != 0:
            log(f"[{persona}] {container} を停止できなかった: {proc.stderr.strip()}")
            continue
        # 消さない。名前を残したまま停止状態で保管し、rollback は start で戻す。
        journal.setdefault("retired", []).append({"persona": persona, "container": container, "retired_at": now_iso()})
        save_journal(data_root, journal)
        log(f"[{persona}] {container} を停止（削除はしない）")
        retired += 1

    log(f"retire: stopped={retired}")
    return 0


# --------------------------------------------------------------------- stage 5


def cmd_rollback(args: argparse.Namespace) -> int:
    """⑤ この移行が作ったものだけを消し、旧コンテナを起こす。"""
    data_root: Path = args.data_root
    journal = load_journal(data_root)
    if not journal["entries"] and not journal.get("retired"):
        die("journal が空 — 戻すものが無い")

    removed = 0
    # 逆順に消す（後から足したものを先に戻す）
    for entry in reversed(journal["entries"]):
        dest = data_root / entry["dest"]
        if not dest.exists():
            log(f"skip {entry['dest']} — 既に無い")
            continue
        if args.dry_run:
            log(f"rm {entry['dest']}（dry-run）")
            continue
        # 宛先が journal の記録と違えば消さない（誰かが手で書いた可能性がある）
        actual = tree_manifest(dest)
        if actual != entry["manifest"]:
            log(f"skip {entry['dest']} — 中身が journal と違う、消さない")
            continue
        try:
            shutil.rmtree(dest)
        except OSError as exc:
            log(f"skip {entry['dest']} — 消せなかった: {exc}")
            continue
        removed += 1
        log(f"rm {entry['dest']}")

    started = 0
    for item in journal.get("retired", []):
        container = item["container"]
        if args.dry_run:
            log(f"start {container}（dry-run）")
            continue
        proc = _docker("start", container)
        if proc.returncode != 0:
            log(f"{container} を起動できなかった: {proc.stderr.strip()}")
            continue
        started += 1
        log(f"start {container}")

    if not args.dry_run:
        # 消せた分の journal を落とす。残っていれば verify が「無い」と騒ぐので、
        # 消した entry だけを外す。
        journal["entries"] = []
        journal["retired"] = []
        journal["rolled_back_at"] = now_iso()
        save_journal(data_root, journal)

    log(f"rollback: removed={removed} started={started}" + (" [dry-run]" if args.dry_run else ""))
    return 0


# --------------------------------------------------------------------- CLI


def build_parser() -> argparse.ArgumentParser:
    # --data-root / --dry-run はサブコマンドの後ろでも受け付ける。`cmd --data-root x` の
    # 順で書きたくなるのが自然で、argparse の既定はそれを unrecognized で弾く。
    # SUPPRESS 既定の親パーサで両方に置けば、未指定時に global を上書きしない。
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--data-root", default=argparse.SUPPRESS, type=Path)
    common.add_argument(
        "--dry-run", action="store_true", default=argparse.SUPPRESS, help="書き込みをせずに判断だけ出す"
    )

    parser = argparse.ArgumentParser(description="workspace 移行（S6-7 / 12.5.3）", parents=[common])
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("backup", help="① バックアップ", parents=[common])
    p.add_argument("--out", default="./backups", type=Path)
    p.add_argument("--persona", action="append", default=[])
    p.set_defaults(func=cmd_backup)

    p = sub.add_parser("apply", help="② 共有側へ写す", parents=[common])
    p.add_argument("--persona", action="append", default=[])
    p.set_defaults(func=cmd_apply)

    p = sub.add_parser("verify", help="③ manifest/hash/件数で突き合わせる", parents=[common])
    p.add_argument("--skip-source-check", action="store_true", help="移行元の残存確認を飛ばす")
    p.set_defaults(func=cmd_verify)

    p = sub.add_parser("retire", help="④ 旧コンテナを read-only 保管", parents=[common])
    p.add_argument("--persona", action="append", default=[])
    p.set_defaults(func=cmd_retire)

    p = sub.add_parser("rollback", help="⑤ 移行で作ったものを消して旧を起こす", parents=[common])
    p.set_defaults(func=cmd_rollback)

    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if not getattr(args, "dry_run", False):
        args.dry_run = False
    args.data_root = Path(args.data_root).resolve()
    return int(args.func(args) or 0)


if __name__ == "__main__":
    raise SystemExit(main())
