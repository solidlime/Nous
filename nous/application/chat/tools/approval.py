"""ワークスペースツールの承認ポリシー（auto / allowlist / ask）。

`ChatConfig.shell_approval_mode` の解釈はここ 1 箇所だけに置く。
inference は「承認が要るか」を聞くだけで、モードの意味を知らない。
"""

from __future__ import annotations


# 承認ダイアログの待ち上限は Settings.approval_timeout_seconds。
# inference.py が import する定数名は維持しつつ、実値を設定から遅延解決する。
def __getattr__(name: str) -> float:
    if name == "APPROVAL_TIMEOUT_SECONDS":
        from nous.config.settings import get_settings

        return float(get_settings().approval_timeout_seconds)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
