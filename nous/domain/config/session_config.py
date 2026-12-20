"""セッション管理設定 — SessionConfig.

ChatConfig から分割された、セッション管理・リフレクション・メモリ拡張・
音声・忘却に関する設定を保持する。
"""

from __future__ import annotations

import logging
import re
from datetime import time

from pydantic import BaseModel, Field, field_validator, model_validator

from nous.domain.value_objects import normalize_importance

logger = logging.getLogger(__name__)

VOICE_EMOTION_MODES = ("off", "anchor", "llm")
VOICE_ENGINES = ("chibi", "irodori")

DEFAULT_QUIET_HOURS = "01:00-08:00"
_QUIET_HOURS_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)-([01]\d|2[0-3]):([0-5]\d)$")


def parse_quiet_hours(text: str) -> tuple[time, time] | None:
    """``"HH:MM-HH:MM"`` を (開始, 終了) に。空文字・不正値は None（= 無効）。

    日跨ぎ（開始 > 終了）は許す。開始 == 終了は 24 時間ずっと停止とみなす
    （「無効」は空文字なので、同じ時刻 2 つは全時間帯の意図と読む）。
    """
    m = _QUIET_HOURS_RE.match(text.strip())
    if m is None:
        return None
    start = time(int(m.group(1)), int(m.group(2)))
    end = time(int(m.group(3)), int(m.group(4)))
    return start, end


class SessionConfig(BaseModel):
    """セッション管理・メモリ設定。"""

    # 基本設定
    system_prompt: str = Field(
        default="", description="LLMに常に与えるシステムプロンプト。空欄でペルソナ既定を使います。"
    )
    language: str = Field(default="ja", description="応答の表示言語。")  # "ja" | "en" | "zh" | "ko" | "auto"
    debug_mode: bool = Field(default=False, description="詳細ログを出力するデバッグモード。")
    show_message_timestamps: bool = Field(
        default=False, description="チャットメッセージにタイムスタンプを表示します。"
    )  # チャットメッセージにタイムスタンプを表示
    session_summarize: bool = Field(default=True, description="セッション終了時に会話を要約して保存します。")
    # 静寂補完（session_notes.fill_silence）: この時間以上ユーザーが沈黙していたら
    # 「何をしていたか」を推定して記憶する。Settings の session_silence_hours
    # （セッション終了判定）とは別物。
    fill_silence_hours: float = Field(
        default=6.0, gt=0.0, description="静寂補完を発動するユーザー不在時間（時間単位）。"
    )
    episode_search_enabled: bool = Field(default=True, description="過去の会話エピソードも検索対象に含めます。")

    # Mental Model abstraction
    mental_model_enabled: bool = Field(default=True, description="ユーザーの性格・好みのモデルを自動構築します。")
    mental_model_min_samples: int = Field(default=3, description="モデル更新に必要な最小サンプル数。")

    # Retrieval composite scoring weights
    retrieval_recency_weight: float = Field(default=0.3, description="記憶検索で新しさを重視する重み。")
    retrieval_importance_weight: float = Field(default=0.3, description="記憶検索で重要度を重視する重み。")
    retrieval_relevance_weight: float = Field(default=0.4, description="記憶検索で関連性を重視する重み。")
    retrieval_structural_weight: float = Field(
        default=0.15, description="記憶検索で構造シグナル（topic/人物/時刻）を加算する重み（0で無効）。"
    )
    retrieval_fragment_penalty: float = Field(
        default=0.1, description="低 importance（0.35 未満）の断片記憶を減点する量（0で無効）。"
    )
    retrieval_drop_state_markers: bool = Field(
        default=True,
        description="mental_state:/physical_state: の一時状態記憶を想起候補から外す（現在値は別経路で注入する）。",
    )
    # graph 信号（entity match + PPR spreading activation）の複合スコア加算上限。
    # 0 で無効化（H6 修正のロールバック）。
    retrieval_graph_boost_weight: float = Field(
        default=0.1, description="記憶検索で graph 信号（entity/PPR）を加算する重み（0で無効）。"
    )
    # リフレクション記憶の無関係想起対策 (MemGPT archival 分離相当):
    # 検索複合スコアの降格係数 (1.0 で無効) と無条件注入のベクトル類似閾値 (0.0 で無効)
    reflection_retrieval_penalty: float = Field(
        default=0.5, description="リフレクション記憶を通常想起で降格する係数（1.0で無効）。"
    )
    reflection_injection_min_similarity: float = Field(
        default=0.45, description="リフレクションを無条件注入する最低類似度。"
    )
    # 注入候補の相対閾値マージン: sim >= (max_sim - margin) AND sim >= floor
    # (絶対閾値では関連/無関内省のコサイン分布が重なるため、集合内の相対選択で分離)
    reflection_injection_margin: float = Field(default=0.08, description="注入候補を選ぶ相対マージン。")

    # 自立活動（kanban #152）: 自発発言（#44）と自発活動（#47）を 1 本のフラグに統合。
    # 旧 proactive_enabled / activity_enabled は削除（未知キーは pydantic が捨てる）。
    autonomy_enabled: bool = Field(default=False, description="一定時間話していない時、自分から発言・行動します。")
    # 体調・時間帯の停止条件（nous/application/workers/autonomy.py の quiet_reason）。
    # ユーザー発言への応答は止めない（自発だけ止める）。
    autonomy_quiet_hours: str = Field(
        default="01:00-08:00", description="自発活動を止める時間帯（HH:MM-HH:MM、日跨ぎ可）。空文字で無効"
    )
    autonomy_fatigue_limit: float = Field(default=0.7, ge=0.0, le=1.0)
    autonomy_pain_limit: float = Field(default=0.5, ge=0.0, le=1.0)
    # 0.0 で arousal 判定を無効化（眠気は疲労と時間帯で見る。平常時の arousal は 0%）。
    autonomy_arousal_floor: float = Field(
        default=0.0, ge=0.0, le=1.0, description="この値以下の覚醒で自発を止める（0.0 で無効）。"
    )

    proactive_idle_minutes: int = Field(default=180, description="自発発言までに必要な無会話の分数。")
    proactive_interval_minutes: int = Field(default=30, description="自発発言を検討する間隔（分）。")
    proactive_cooldown_minutes: int = Field(default=60, description="連続した自発発言を空ける最小間隔（分）。")
    proactive_prompt: str = Field(default="", description="自発発言のプロンプトに足す追加指示（空欄で無し）。")

    # 自発活動の間隔・上限。感情・身体の更新経路とは無関係（状態を読むだけ）。
    activity_idle_minutes: int = Field(default=120, description="自発活動までに必要な無会話の分数。")
    activity_daily_limit: int = Field(default=5, description="1 日に自発活動する回数の上限。")
    activity_prompt: str = Field(default="", description="自発活動のプロンプトに足す追加指示（空欄で無し）。")

    @field_validator("autonomy_quiet_hours")
    @classmethod
    def _validate_quiet_hours(cls, v: str) -> str:
        """``"HH:MM-HH:MM"`` 以外は既定値に戻す（例外で起動を落とさない）。

        空文字は「無効」の明示なので素通し。
        """
        if v == "" or parse_quiet_hours(v) is not None:
            return v
        logger.warning("autonomy_quiet_hours=%r is not HH:MM-HH:MM, falling back to %s", v, DEFAULT_QUIET_HOURS)
        return DEFAULT_QUIET_HOURS

    @field_validator("reflection_retrieval_penalty")
    @classmethod
    def _clamp_reflection_penalty(cls, v: float) -> float:
        return max(0.1, min(1.0, v))

    @field_validator("reflection_injection_min_similarity")
    @classmethod
    def _clamp_reflection_similarity(cls, v: float) -> float:
        return max(0.0, min(1.0, v))

    @field_validator("reflection_injection_margin")
    @classmethod
    def _clamp_reflection_margin(cls, v: float) -> float:
        return max(0.0, min(1.0, v))

    # Voice / TTS settings (TE04)
    voice_engine: str = Field(
        default="chibi",
        description="音声合成エンジン（chibi = ブラウザ内蔵 chibi-tts / irodori = 外部 TTS サーバー）。",
    )
    voice_enabled: bool = Field(default=False, description="音声合成（TTS）を有効にします。")
    voice_auto_play: bool = Field(default=False, description="AIの応答を自動で読み上げます。")
    voice_emotion_link: bool = Field(default=True, description="AIの感情を声に反映します。")
    voice_model: str = Field(default="", description="使用する声質（話者名）。")
    voice_url: str = Field(default="", description="TTSサーバーのURL。")
    voice_volume: float = Field(default=1.0, description="読み上げの音量（0〜1）。")
    voice_speed: float = Field(default=1.0, description="読み上げの速度（0.25〜4.0）。")
    voice_streaming: bool = Field(default=True, description="送信中の応答を文単位で逐次読み上げます。")
    # Irodori advanced TTS parameters
    irodori_num_steps: int = Field(default=30, description="音声生成の推論ステップ数。高いほど高品質・低速。")
    irodori_cfg_scale_text: float = Field(default=3.2, description="テキストへの忠実度（CFGスケール）。")
    irodori_cfg_scale_speaker: float = Field(default=5.0, description="話者への忠実度（CFGスケール）。")
    irodori_cfg_scale_caption: float = Field(default=4.2, description="感情キャプションへの忠実度（CFGスケール）。")
    irodori_chunk_min_chars: int = Field(default=85, description="音声を分割する最小文字数。")
    irodori_seed: int = Field(default=0, description="音声生成の乱数シード。0でランダム。")
    # Irodori LLM emotion caption
    irodori_caption_llm_enabled: bool = Field(default=False, description="感情キャプション生成にLLMを使います。")
    irodori_caption_llm_model: str = Field(
        default="", description="感情キャプション生成に使うモデル。空欄でメインのモデル。"
    )  # empty = use persona's configured model
    # 感情の声への反映モード: "off" | "anchor" | "llm"。
    # 旧2ブール値 (voice_emotion_link / irodori_caption_llm_enabled) の上位概念。
    # 旧設定ファイルには本キーが無いので before-validator で旧値から導出する。
    voice_emotion_mode: str = Field(default="anchor", description="感情の声への反映方法（off / anchor / llm）。")

    # Brain simulation (cross-lane contract: key names / defaults are fixed —
    # lane3 UI consumes them verbatim; see docs/archive/superpowers/plans/2026-09-06-brain-simulation.md)
    # Jev 型判定ゲート / multi-hop 検索 (#011)。REST/MCP 両経路の per-persona 既定値。
    brain_decision_enabled: bool = Field(
        default=False, description="検索結果を LLM で判定し、しきい値未満の候補を除きます。"
    )
    brain_decision_model: str = Field(default="", description="判定に使うモデル。空欄で会話用モデルを使います。")
    brain_decision_threshold: float = Field(default=0.55, description="判定の採択しきい値（0〜1）。")
    brain_decision_max_hops: int = Field(default=1, description="multi-hop 検索の最大ホップ数（1〜5）。")
    brain_decision_time_weight: float = Field(
        default=0.0,
        description=(
            "判定ゲート通過後の並べ替えに時間減衰を掛けます。0 より大きければ値に依らず全て同じ強さ"
            "（=有効）で、0 で無効。採否は変えません（表示される倍率は floor 適用後の実効値）。"
            "判定ゲートと Judge が有効な場合のみ作用します。"
        ),
    )
    brain_link_separation_threshold: float = Field(default=0.75, description="記憶リンクを分離する類似度しきい値。")
    brain_graph_flash_enabled: bool = Field(default=True, description="記憶グラフのシナプス発火を可視化します。")
    # Dedicated LLM for the brain simulator (OFF = reuse the chat 4-piece set)
    brain_llm_dedicated: bool = Field(default=False, description="脳シミュレーション専用のLLMを使います。")
    brain_llm_provider: str = Field(default="", description="脳専用LLMのプロバイダー。")
    brain_llm_model: str = Field(default="", description="脳専用LLMのモデル名。")
    brain_llm_base_url: str = Field(default="", description="脳専用LLMの接続先URL。")
    brain_llm_api_key: str = Field(default="", description="脳専用LLMのAPIキー。")
    # Dedicated LLM for the item (inventory) extractor — split from the context
    # extractor (spec F). OFF = reuse extract_model / the chat 4-piece set.
    item_llm_dedicated: bool = Field(default=False, description="アイテム抽出専用のLLMを使います。")
    item_llm_provider: str = Field(default="", description="アイテム抽出専用LLMのプロバイダー。")
    item_llm_model: str = Field(default="", description="アイテム抽出専用LLMのモデル名。")
    item_llm_base_url: str = Field(default="", description="アイテム抽出専用LLMの接続先URL。")
    item_llm_api_key: str = Field(default="", description="アイテム抽出専用LLMのAPIキー。")
    # 内省エンジン (ターン駆動の単一 LLM 呼び出し: 独り言＋逸脱判定＋反省＋感情/身体)
    # 脳専用 reasoning トグル (chat の reasoning_enabled/effort とは独立)。
    # None で解決済みLLM設定に従う（専用OFFなら会話用）。True で brain_reasoning_effort を
    # 強制使用、False で推論なし (openai_compat が openrouter + effort=None で reasoning を無効化する)。
    brain_reasoning_enabled: bool | None = Field(
        default=None,
        description="脳側呼び出しの推論。None で解決済みLLM設定に従う（専用OFFなら会話用）。True で brain_reasoning_effort を強制使用、False で推論なし。",
    )
    brain_reasoning_effort: str = Field(
        default="medium", description="brain_reasoning_enabled=True 時に使用。脳シミュレーションの推論の深さ。"
    )
    # 脳側呼び出しの共通 max_tokens。0 = 継承（専用OFFなら会話用の値、ONなら脳側既定）。
    # reasoning 有効時（明示 True かつ明示 max_tokens>0）は model_validator が
    # max(max_tokens, max(4096, budget+1024)) に嵩上げ。openai_compat の式と同一。enricher と共有。
    brain_max_tokens: int = Field(
        default=0,
        description="脇側呼び出しの最大トークン数。0 で解決済み LLM 設定に従う（専用 OFF なら会話用の値、ON なら脳側既定）。明示値（256〜32768）は全モードで上書き。",
    )

    @field_validator("brain_reasoning_effort")
    @classmethod
    def _clamp_brain_reasoning_effort(cls, v: str) -> str:
        from nous.domain.config.provider_config import REASONING_EFFORTS

        return v if v in REASONING_EFFORTS else "medium"  # 不正値は既存 clamp と同一形式

    @field_validator("brain_max_tokens")
    @classmethod
    def _clamp_brain_max_tokens(cls, v: int) -> int:
        # 0 は「継承」のセンチネルとして素通し。下限 256: interpretation エラー防止の
        # 実用下限（provider 側 1..32768 と同型）
        return v if v == 0 else max(256, min(32768, v))

    @field_validator("brain_decision_threshold")
    @classmethod
    def _clamp_brain_decision_threshold(cls, v: float) -> float:
        return max(0.0, min(1.0, v))

    @field_validator("brain_decision_max_hops")
    @classmethod
    def _clamp_brain_decision_max_hops(cls, v: int) -> int:
        return max(1, min(5, v))

    @field_validator("brain_decision_time_weight")
    @classmethod
    def _clamp_brain_decision_time_weight(cls, v: float) -> float:
        return max(0.0, min(1.0, v))

    @model_validator(mode="after")
    def _lift_brain_max_tokens_for_reasoning(self):
        """reasoning ON（明示 True）時は thinking budget を賄うよう max_tokens を嵩上げる。

        明示値（>0）は検証時に実効値（floor）へ昇格され、UI 保存時は実効値のまま
        永続化される（保存された実効値は次回ロード時も既に floor 以上なので再昇格は発生しない）。
        0（継承）はセンチネルのまま生の値で保存され、実行時 floor は
        introspection._resolve_brain_llm_params（resolver 集約）が reasoning 有効時に適用する。
        openai_compat の Anthropic 互換分岐 max(max_tokens, budget+1024) と同一の式。
        effort が未定義値なら floor 4096 のみ適用。field_validator(clamp) の後に走る。
        """
        if not self.brain_reasoning_enabled:
            return self  # None（継承）/ False（推論なし）は嵩上げ対象外
        if self.brain_max_tokens == 0:
            # 0 = 継承センチネル。保存値は生のまま保ち、実行時 floor は
            # resolver（introspection._resolve_brain_llm_params）が適用する。
            return self
        from nous.domain.config.provider_config import REASONING_BUDGETS

        budget = REASONING_BUDGETS.get(self.brain_reasoning_effort)
        floor = max(4096, (budget + 1024) if budget is not None else 4096)
        if self.brain_max_tokens < floor:
            logger.info(
                "brain_max_tokens lifted for reasoning: %d -> %d (effort=%s)",
                self.brain_max_tokens,
                floor,
                self.brain_reasoning_effort,
            )
            self.brain_max_tokens = floor
        return self

    @field_validator("voice_emotion_mode")
    @classmethod
    def _clamp_emotion_mode(cls, v: str) -> str:
        return v if v in VOICE_EMOTION_MODES else "anchor"

    @field_validator("voice_engine")
    @classmethod
    def _clamp_voice_engine(cls, v: str) -> str:
        return v if v in VOICE_ENGINES else "chibi"

    @model_validator(mode="before")
    @classmethod
    def _derive_emotion_mode(cls, data):
        """旧2ブール値しかない入力から voice_emotion_mode を導出する (移行用)。"""
        if isinstance(data, dict) and "voice_emotion_mode" not in data:
            data = dict(data)
            link = data.get("voice_emotion_link", True)
            llm = data.get("irodori_caption_llm_enabled", False)
            if llm and link:
                data["voice_emotion_mode"] = "llm"
            elif link:
                data["voice_emotion_mode"] = "anchor"
            else:
                # link OFF + llm ON の死に設定は、実際に聞こえていた通り "off" に倒す
                data["voice_emotion_mode"] = "off"
        return data

    @field_validator("voice_speed")
    @classmethod
    def _clamp_voice_speed(cls, v: float) -> float:
        try:
            f = float(v)
        except (TypeError, ValueError):
            return 1.0
        import math

        if math.isnan(f) or math.isinf(f):
            return 1.0
        return max(0.25, min(4.0, f))

    @field_validator(
        "retrieval_recency_weight",
        "retrieval_importance_weight",
        "retrieval_relevance_weight",
        "retrieval_graph_boost_weight",
    )
    @classmethod
    def _clamp_retrieval_weights(cls, v: float) -> float:
        return normalize_importance(v)
