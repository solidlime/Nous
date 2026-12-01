"""Nous v3 Dashboard - Single Page Application.

A modular glassmorphism dashboard for managing persona memories,
analytics, settings, and administration. Each tab is defined in
its own module under ``sections/``.
"""

from .sections.activity import render_activity_tab
from .sections.base import as_sub_panel, render_layout_shell, render_lazy_tab, render_nav, render_subnav
from .sections.chat import render_chat_shell
from .sections.knowledge_graph import render_graph_tab
from .sections.overview import render_overview_tab
from .sections.projects import render_project_tab
from .sections.settings import render_settings_tab
from .sections.timeline import render_timeline_tab
from .sections.wiki import render_wiki_tab


def render_dashboard(persona: str | None = None) -> str:
    """Return the complete HTML string for the SPA dashboard."""
    # Single source of truth for all tab wiring (#93): the nav generator
    # (render_nav), the tab loader (base.js loadTab) and the skeleton switch
    # (skeleton.js show) all read from this list — add a tab here only.
    # 計画書 8章 改訂8: the IA is 5 top-level tabs, not 9. The old views are
    # kept verbatim and become sub-tabs — a parent carries no panel of its own
    # (render_lazy_tab recurses), so nothing was rewritten, only nested.
    tabs: list[dict] = [
        {
            "id": "agents",
            "lucide": "users",
            "label": "エージェント",
            "children": [
                {
                    "id": "overview",
                    "lucide": "layout-dashboard",
                    "label": "概要",
                    "loader": "Nous.Features.Overview.loadOverview",
                },
                {"id": "memories", "lucide": "brain", "label": "記憶", "loader": "Nous.Features.Memories.loadMemories"},
                {
                    "id": "graph",
                    "lucide": "share-2",
                    "label": "関係",
                    "loader": "Nous.Features.Graph.loadGraph",
                    "selfManaged": True,
                },
                {
                    "id": "timeline",
                    "lucide": "clock",
                    "label": "年表",
                    "loader": "Nous.Features.Timeline.loadTimeline",
                    "selfManaged": True,
                },
                {
                    "id": "settings",
                    "lucide": "settings",
                    "label": "設定",
                    "loader": "Nous.Features.Settings.loadSettings",
                },
            ],
        },
        {
            "id": "dev",
            "lucide": "code-2",
            "label": "開発",
            "children": [
                {
                    "id": "chat",
                    "lucide": "message-circle",
                    "label": "チャット",
                    "loader": "Nous.Chat.core.loadChat",
                    "selfManaged": True,
                },
                {
                    "id": "projects",
                    "lucide": "folder-kanban",
                    "label": "カンバン",
                    "loader": "Nous.Features.Projects.loadProject",
                    "selfManaged": True,
                },
                {
                    "id": "activity",
                    "lucide": "activity",
                    "label": "承認・記録",
                    "loader": "Nous.Features.Activity.loadActivity",
                    "loaderArgs": [True],
                    "selfManaged": True,
                },
            ],
        },
        {"id": "housing", "lucide": "home", "label": "住居"},
        {
            "id": "wiki",
            "lucide": "book-open",
            "label": "Wiki",
            "loader": "Nous.Features.Wiki.loadWiki",
            "selfManaged": True,
        },
        {"id": "config", "lucide": "sliders-horizontal", "label": "設定"},
    ]

    nav_html = render_nav(tabs)

    # v4: overview + 6 small tabs are server-rendered (~11KB total markup).
    # Chat ships its shell only (~1KB: wrapper + tab-head + empty #chat-layout);
    # the 75KB inner (memory + main + sidebar) comes from
    # /api/chat/{persona}/layout and is injected by chat.chunk.js BEFORE any
    # chat script runs (innerHTML never executes <script>, and lazy scripts
    # would bind to missing DOM — BLOCK-1/2).
    _ssr_tabs = {
        "overview": render_overview_tab,
        "wiki": render_wiki_tab,
        "projects": render_project_tab,
        "activity": render_activity_tab,
        "settings": render_settings_tab,
        "timeline": render_timeline_tab,
        "graph": render_graph_tab,
        "chat": lambda: render_chat_shell(persona or ""),
    }

    def _panel(t: dict, *, child: bool, active: bool = False) -> str:
        # A child that ships no SSR body still needs its title band and, for
        # lazily loaded views, an id slot — same contract as a top-level tab.
        if fn := _ssr_tabs.get(t["id"]):
            out = fn()
        else:
            # render_lazy_tab emits a top-level wrapper; a child needs only the
            # bare panel (the parent owns the section and the sub-tab strip).
            out = render_lazy_tab({**t, "_child": True}) if child else render_lazy_tab(t)
        if not child:
            return out
        # The SSR sections hard-code their own class (and overview.py an
        # `active`); inside a parent both are wrong — see as_sub_panel().
        return as_sub_panel(out, t["id"]).replace(
            f'id="tab-{t["id"]}" class="sub-panel"',
            f'id="tab-{t["id"]}" class="sub-panel{" active" if active else ""}"',
        )

    # Only the first parent may claim an active sub-tab: render_subnav marks
    # child 0 active, and switchTab() activates exactly one view on load.
    first_parent = next((t["id"] for t in tabs if t.get("children")), None)

    def _top(t: dict) -> str:
        children = t.get("children")
        if not children:
            return _panel(t, child=False)
        is_first = t["id"] == first_parent
        inner = "\n".join(_panel(c, child=True, active=is_first and i == 0) for i, c in enumerate(children))
        active_cls = " active" if is_first else ""
        return (
            f'        <section id="tab-{t["id"]}" class="tab-panel parent-panel{active_cls}" role="tabpanel">\n'
            f"{render_subnav(t, active=t['id'] == first_parent)}\n{inner}\n        </section>"
        )

    tab_contents = "\n".join(_top(t) for t in tabs)

    import re

    html = render_layout_shell(nav_html, tab_contents)
    # Clean lone surrogates that break UTF-8 encoding (U+D800-U+DFFF)
    return re.sub(r"[\ud800-\udfff]", "\ufffd", html)
