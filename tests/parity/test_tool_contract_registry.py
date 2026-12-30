"""Tool contract registry vs live surfaces (audit C1 / v4.0).

The MCP face (``nous/api/mcp/tools.py``) declares tools by hand.
``nous/domain/tools/registry.py`` is the single source of truth for those
declarations; this module fails the build whenever the live face drifts away
from it. (The chat/builtin surface was removed with the chat feature.)

Design decision (#003): the registry is *not* used to generate the faces.
Generation would have to encode per-face logic (envelope wrapping, alias
handling, builtin DSL mapping) and would silently "fix" intentional
asymmetry. Instead every intentional asymmetry must carry a ``divergence``
reason in the registry, and ``test_divergence_documents_exactly_the_real_differences``
proves that the reason is present iff the contracts actually differ.
"""

from __future__ import annotations

import inspect
from unittest.mock import MagicMock, patch

import pytest

from nous.domain.tools.registry import (
    HTTP,
    INTERNAL_ONLY,
    MCP,
    TOOL_SPECS,
    VALID_SURFACES,
    specs_for_surface,
    tool_names,
)


@pytest.fixture(scope="module")
def live_mcp_tools() -> dict[str, object]:
    """register_tools をモック FastMCP に通して、登録された関数を名前で捕まえる。"""
    tools: dict[str, object] = {}

    def mock_tool_decorator(*args, **kwargs):
        def decorator(func):
            tools[func.__name__] = func
            return func

        return decorator

    mock_mcp = MagicMock()
    mock_mcp.tool = mock_tool_decorator
    with patch("nous.api.mcp.tools.get_current_persona", return_value="test_persona"):
        from nous.api.mcp.tools import register_tools

        register_tools(mock_mcp)
    return tools


def _mcp_contract(func: object) -> tuple[frozenset[str], frozenset[str]]:
    names: set[str] = set()
    required: set[str] = set()
    for param in inspect.signature(func).parameters.values():  # type: ignore[arg-type]
        if param.kind in (param.VAR_KEYWORD, param.VAR_POSITIONAL):
            continue
        names.add(param.name)
        if param.default is param.empty:
            required.add(param.name)
    return frozenset(names), frozenset(required)


# ---------------------------------------------------------------------------
# 1. 宣言そのものの健全性
# ---------------------------------------------------------------------------


def test_registry_declaration_is_well_formed() -> None:
    assert TOOL_SPECS, "registry must not be empty"
    for name, spec in TOOL_SPECS.items():
        assert spec.name == name, f"{name}: spec.name mismatch"
        assert spec.summary, f"{name}: summary must not be empty"
        assert spec.surfaces, f"{name}: surfaces must not be empty"
        unknown = spec.surfaces - VALID_SURFACES
        assert not unknown, f"{name}: unknown surface(s) {sorted(unknown)}"
        declared = set(spec.params)
        assert declared == set(spec.surfaces), (
            f"{name}: params must be declared for exactly the declared surfaces "
            f"(surfaces={sorted(spec.surfaces)}, params={sorted(declared)})"
        )
        for surface, params in spec.params.items():
            names = [p.name for p in params]
            assert len(names) == len(set(names)), f"{name}/{surface}: duplicate param name"
            assert all(p.type for p in params), f"{name}/{surface}: param type must not be empty"


# ---------------------------------------------------------------------------
# 2. MCP 面
# ---------------------------------------------------------------------------


def test_mcp_surface_matches_dispatch_table() -> None:
    """MCP 面と dispatch は一致する。dispatch だけに残るものは INTERNAL_ONLY で理由を宣言する。"""
    from nous.api.mcp.tools import TOOL_DISPATCH

    # dispatch に実体を残す（内部経路専用）と宣言された名前
    declared_dispatch_only = frozenset(name for name, entry in INTERNAL_ONLY.items() if entry.dispatch)

    registry_only = tool_names(MCP) - frozenset(TOOL_DISPATCH)
    act_dispatch_only = frozenset(TOOL_DISPATCH) - tool_names(MCP)
    assert not registry_only, f"MCP registry にあるのに dispatch に実体が無い: {sorted(registry_only)}"
    assert act_dispatch_only == declared_dispatch_only, (
        f"MCP registry/dispatch drift: "
        f"宣言外の dispatch-only={sorted(act_dispatch_only - declared_dispatch_only)}, "
        f"宣言はあるが実体なし={sorted(declared_dispatch_only - act_dispatch_only)}"
    )


def test_internal_only_tools_are_documented_and_off_the_mcp_face() -> None:
    """外部非公開にしたツールは理由必須。MCP 面に戻したら落ちる（握り潰し防止）。"""
    assert INTERNAL_ONLY, "内部専用の宣言が空（このテストが無条件に緑になる）"
    on_face = tool_names(MCP) & set(INTERNAL_ONLY)
    assert not on_face, f"INTERNAL_ONLY なのに MCP 面に公開されている: {sorted(on_face)}"

    from nous.api.mcp.tools import TOOL_DISPATCH

    for name, entry in INTERNAL_ONLY.items():
        assert entry.reason.strip(), f"{name}: INTERNAL_ONLY には理由が要る"
        spec = TOOL_SPECS.get(name)
        if spec is not None:
            assert MCP not in spec.surfaces, f"{name}: registry が MCP 面を宣言している"
        else:
            # 他の面も持たない名前は、dispatch に実体が残っているかだけが生存条件
            assert entry.dispatch == (name in TOOL_DISPATCH), (
                f"{name}: dispatch の実体と宣言が食い違う（dispatch_kept={entry.dispatch}, "
                f"in_dispatch={name in TOOL_DISPATCH}）"
            )


def test_mcp_surface_params_match_live_signatures(live_mcp_tools) -> None:
    assert frozenset(live_mcp_tools) == tool_names(MCP)
    for spec in specs_for_surface(MCP):
        live_names, live_required = _mcp_contract(live_mcp_tools[spec.name])
        assert spec.param_names(MCP) == live_names, (
            f"{spec.name} (mcp): param drift registry={sorted(spec.param_names(MCP))} live={sorted(live_names)}"
        )
        assert spec.required_names(MCP) == live_required, (
            f"{spec.name} (mcp): required drift registry={sorted(spec.required_names(MCP))} "
            f"live={sorted(live_required)}"
        )


# ---------------------------------------------------------------------------
# 3. 組込(chat) 面
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# 5. 面間ドリフトの差別化（本命）
# ---------------------------------------------------------------------------


def test_divergence_documents_exactly_the_real_differences() -> None:
    """面間で契約が違うなら理由が書かれていること。同じなら理由は空であること。"""
    for spec in TOOL_SPECS.values():
        api_surfaces = sorted(s for s in spec.surfaces if s != HTTP)
        if len(api_surfaces) < 2:
            assert not spec.divergence, f"{spec.name}: 単一面なのに divergence が書かれている: {spec.divergence!r}"
            continue

        contracts = {(spec.param_names(s), spec.required_names(s)) for s in api_surfaces}
        differs = len(contracts) > 1
        if differs:
            assert spec.divergence, (
                f"{spec.name}: {api_surfaces} の契約が異なるのに divergence が空。"
                f"面ごとの契約: "
                + ", ".join(
                    f"{s}=({sorted(spec.param_names(s))}, req={sorted(spec.required_names(s))})" for s in api_surfaces
                )
            )
        else:
            assert not spec.divergence, (
                f"{spec.name}: 契約は全面同一なのに divergence が書かれている: {spec.divergence!r}"
            )
