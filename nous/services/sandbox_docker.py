"""docker CLI の薄いラッパ。

分割前は sandbox_manager.py に同居していた（#206 S4）。

sm.X を実行時に引き直すのは、テストが monkeypatch.setattr(sandbox_manager, ...) で
_call / _docker / _data_root 等を差し替えるため。ここは意図的な遅延束縛。
"""

from __future__ import annotations

import subprocess

from nous.services import sandbox_manager as sm


def _container(persona: str) -> str:
    return f"{persona}-sandbox"


# shell.py と同じ切り詰め。あちらの _tail を import すると chat ツール一式
# （builtin/definitions 経由で約 2.6 秒）をこのサービスに引き込むので写している。
def _tail(text: str, limit: int) -> tuple[str, bool]:
    lines = text.splitlines()
    if len(lines) <= limit:
        return text, False
    return "\n".join(lines[-limit:]), True


def _docker(*args: str, timeout: float = 60.0) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["docker", *args], capture_output=True, text=True, timeout=timeout, check=False)


def _call(*args: str, timeout: float = 60.0) -> tuple[subprocess.CompletedProcess[str] | None, str | None]:
    """_docker を包んで、docker 未導入 / タイムアウトをエラーメッセージに落とす。"""
    try:
        return sm._docker(*args, timeout=timeout), None
    except FileNotFoundError:
        return None, "docker が見つからない（未導入、または PATH に無い）"
    except OSError as exc:
        return None, f"docker を実行できない: {exc}"
    except subprocess.TimeoutExpired:
        return None, f"docker {args[0]} が {timeout:.0f} 秒でタイムアウトした"


def _missing(stderr: str) -> bool:
    """docker が「そのコンテナは無い」と言っているか（権限エラーと混ぜない）。"""
    text = stderr.lower()
    return "no such object" in text or "no such container" in text


DNS_CHECK_TIMEOUT_SECONDS = 10.0


def _check_dns(container: str, timeout: float = DNS_CHECK_TIMEOUT_SECONDS) -> str | None:
    """コンテナ内から nous を名前解決できるか。できなければ理由を返す。

    既定 bridge では Docker の埋め込み DNS が効かず、nous は引けない。
    引けないまま exec を返すと「繋がらない」だけの静かな壊れ方になるので、
    ensure の段階で理由を返す（``SANDBOX_DNS_CHECK=0`` で skip）。
    """
    proc, err = sm._call("exec", container, "getent", "hosts", "nous", timeout=timeout)
    if proc is None:
        return err or "docker exec failed"
    if proc.returncode == 0:
        return None
    detail = (proc.stderr.strip() or proc.stdout.strip() or f"exit {proc.returncode}").splitlines()[0]
    return f"{container} から nous を名前解決できない（SANDBOX_NETWORK を確認する）: {detail}"
