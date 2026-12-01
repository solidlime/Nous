"""SessionManager: チャット会話ウィンドウ管理 + SQLite永続化。

各クラスは分割モジュールから再エクスポート:
  - session_window  → _expand_segments
  - tree_session    → TreeSessionWindow
  - session_manager → SessionManager, _CHAT_SESSIONS_SCHEMA, _cleanup_expired_sessions

`X as X` で書くのは pyright に「再エクスポート」と認識させるため（素の import だと
未使用 import として捨てられ、呼び出し側で session_store.SessionManager が
unknown symbol になる。#210 で実測）。
"""

from .session_manager import (  # noqa: F401
    _CHAT_SESSIONS_SCHEMA as _CHAT_SESSIONS_SCHEMA,
)
from .session_manager import (
    SessionManager as SessionManager,
)
from .session_manager import (
    _cleanup_expired_sessions as _cleanup_expired_sessions,
)
from .session_window import _expand_segments  # noqa: F401
from .tree_session import TreeSessionWindow as TreeSessionWindow
