"""MCP 秘匿ヘッダーのマスク保持解決（chat_management から移設）。

省略/null＝保持・文字列＝交換・{"$set": ...}＝明示交換。マスク文字列で
実鍵を潰す保存を MaskedHeaderError で弾く契約は移設前と同一。
"""

from __future__ import annotations

from typing import Any

from nous.domain.config.chat_config import ChatConfig


class MaskedHeaderError(ValueError):
    """マスク済みヘッダーを復元できない、または既存の秘匿ヘッダーが消える保存。

    どちらも保存すると鍵が ``****`` の文字列で潰れる（＝元に戻せない）ので、
    保存前に弾く。UI 側の masksLost と同じ規則を API にも置く。
    """



_MASKED_SUFFIX = "****"


def _is_mask_shaped(value: Any) -> bool:
    """ChatConfig._mask_secret_str の出力形（頭 4 文字以内 + ****）か。"""
    return isinstance(value, str) and value.endswith(_MASKED_SUFFIX) and len(value) <= 8


def find_masked_header_value(headers: Any) -> str | None:
    """マスク形の値を持つヘッダー名があれば返す（新規登録時の混入防止）。"""
    if not isinstance(headers, dict):
        return None
    for k, v in headers.items():
        if ChatConfig.is_secret_header_name(str(k)) and _is_mask_shaped(v):
            return str(k)
    return None


def _index_existing_headers(existing_servers: list[dict]) -> list[tuple[str, str, dict[str, Any]]]:
    """既存サーバーを (name, url, 実ヘッダー) の行として並べる。"""
    return [
        (str(s.get("name") or ""), str(s.get("url") or ""), dict(s["headers"]))
        for s in existing_servers
        if isinstance(s, dict) and isinstance(s.get("headers"), dict)
    ]


def _prev_candidates(rows: list[tuple[str, str, dict[str, Any]]], name: str, url: str) -> list[dict[str, Any]]:
    """保存されるサーバーの復元元候補（同名優先、無ければ同 url）。2 件以上は曖昧。"""
    same_name = [r[2] for r in rows if name and r[0] == name and r[1] == url]
    if same_name:
        return same_name
    if any(name and r[0] == name for r in rows):
        # 同名で url が違う＝改名ではなく別サーバー（旧鍵を引き継がない）
        return []
    return [r[2] for r in rows if url and r[1] == url]


def _needs_prev(headers: dict, candidates: list[dict[str, Any]]) -> bool:
    """保持（省略・null・マスク）を要求していて、復元元を一意に決める必要があるか。"""
    lows = {str(k).lower() for k in headers}
    for hk, hv in headers.items():
        if ChatConfig.is_secret_header_name(str(hk)) and (hv is None or _is_mask_shaped(hv)):
            return True
    return any(
        isinstance(v, str) and v and str(k).lower() not in lows and ChatConfig.is_secret_header_name(str(k))
        for cand in candidates
        for k, v in cand.items()
    )


def _resolve_secret_value(label: str, hk: Any, hv: Any, prev_val: str) -> str | None:
    """秘匿ヘッダーの送信値を実値へ解決する。None はキーを落とす（保持先が無い null）。"""
    if isinstance(hv, dict):
        set_val = hv.get("$set")
        if not isinstance(set_val, str) or not set_val:
            raise MaskedHeaderError(f"{label}: ヘッダー {hk!r} の $set には空でない文字列を書く")
        if prev_val and set_val == ChatConfig._mask_secret_str(prev_val):
            raise MaskedHeaderError(
                f"{label}: ヘッダー {hk!r} の $set が現在のマスクそのもの"
                "（旧い GET のマスクで実鍵を潰すことになる。保持なら省略か null で送る)"
            )
        return set_val
    if hv is None:
        return prev_val or None
    if not isinstance(hv, str) or not hv:
        raise MaskedHeaderError(f"{label}: ヘッダー {hk!r} は保持なら省略か null、交換なら実値の文字列を送る")
    if prev_val and hv == ChatConfig._mask_secret_str(prev_val):
        return prev_val
    if _is_mask_shaped(hv):
        raise MaskedHeaderError(
            f"{label}: ヘッダー {hk!r} の {hv!r} は現在のマスクと一致せず、古いマスクか実鍵か判別できない"
            '（実値として保存するなら {"$set": "<実値>"} で送る）'
        )
    return hv


def _merge_headers(label: str, headers: dict, prev: dict[str, Any] | None) -> dict:
    """秘匿ヘッダーを「省略/null＝保持・文字列＝交換・$set＝明示交換」で解決する。"""
    lows = [str(k).lower() for k in headers]
    if len(set(lows)) != len(lows):
        raise MaskedHeaderError(f"{label}: 大文字小文字だけ違うヘッダーが重複している {sorted(set(lows))}")
    prev_low = {str(k).lower(): v for k, v in (prev or {}).items()}
    merged = dict(headers)
    for hk, hv in headers.items():
        if not ChatConfig.is_secret_header_name(str(hk)):
            continue
        raw_prev = prev_low.get(str(hk).lower())
        value = _resolve_secret_value(label, hk, hv, raw_prev if isinstance(raw_prev, str) else "")
        if value is None:
            del merged[hk]
        else:
            merged[hk] = value
    for pk, pv in (prev or {}).items():
        if isinstance(pv, str) and pv and str(pk).lower() not in lows and ChatConfig.is_secret_header_name(str(pk)):
            merged[pk] = pv
    return merged


def _preserve_masked_mcp_headers(incoming_servers: Any, existing_servers: list[dict]) -> Any:
    """mcp_servers の秘匿ヘッダーを既存サーバーの実値で解決する（省略＝保持・文字列＝交換）。

    Raises:
        MaskedHeaderError: 曖昧な復元元で保持を要求された、古いマスクか実鍵か判別できない値、
            大小文字だけ違う重複キー。どれも保存すると実トークンがマスク文字列で潰れるか別サーバーの鍵に化ける。
    """
    if not isinstance(incoming_servers, list):
        return incoming_servers
    rows = _index_existing_headers(existing_servers)
    out: list[Any] = []
    for srv in incoming_servers:
        if not isinstance(srv, dict):
            out.append(srv)
            continue
        label = f"mcp_servers[{srv.get('name')!r}]"
        raw_headers = srv.get("headers")
        headers = raw_headers if isinstance(raw_headers, dict) else {}
        candidates = _prev_candidates(rows, str(srv.get("name") or ""), str(srv.get("url") or ""))
        if len(candidates) > 1 and _needs_prev(headers, candidates):
            raise MaskedHeaderError(
                f"{label}: 同名・同 URL の既存サーバーが複数あり、どの鍵を保持するか決められない"
                "（省略・null・マスクを送らず実値を送る）"
            )
        srv_copy = dict(srv)
        srv_copy["headers"] = _merge_headers(label, headers, candidates[0] if len(candidates) == 1 else None)
        out.append(srv_copy)
    return out


