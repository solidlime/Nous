"""TTS の音声キャッシュ（キー・探索・WAV 連結・SSE 中継・配信）。

`tts.py` から切り出した互換モジュール。公開名は `tts.py` が再輸出する。
"""

from __future__ import annotations

import base64
import hashlib
import json
import logging
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from nous.config.settings import IrodoriConfig

# 分割前と同じロガー名にしてログ経路を変えない
logger = logging.getLogger("nous.api.http.routers.media.tts")


def _find_cache_file(cache_dir: Path, cache_key: str) -> tuple[Path | None, str]:
    """フルハッシュ一致のキャッシュ探索。旧12文字globはstem完全一致のみ救済。戻り値(path|None, url用filename)。"""
    new_path = cache_dir / f"{cache_key}.wav"
    if new_path.exists():
        return new_path, new_path.name
    for p in sorted(cache_dir.glob(f"{cache_key[:12]}*.wav")):
        if p.stem == cache_key:
            logger.warning("TTS legacy cache hit (migrating): %s", p.name)
            return p, p.name
    return None, new_path.name


def _tts_cache_key(
    *,
    text: str,
    emotion: str,
    caption: str | None,
    voice_speed: float,
    voice_override: str | None,
    voice_resolved: str = "",
    model: str = "irodori-tts",
    seed: int | None = 0,
    num_steps: int = 30,
    cfg_text: float = 3.2,
    cfg_speaker: float = 5.0,
    cfg_caption: float = 4.2,
    chunk_min_chars: int = 85,
) -> str:
    """TTS音声キャッシュのキー。解決済みvoice・model・advanced全値を含める。区切り衝突回避のためjson結合。"""
    # "v2": ペイロード配置修正（extra_body→top-level irodori）以前の旧エントリは
    # 指定無視の既定音で作られているため、接頭辞で衝突させず孤児化する（削除はしない）。
    material = json.dumps(
        [
            "v2",
            text,
            emotion,
            caption or "",
            voice_speed,
            voice_override or "",
            voice_resolved,
            model,
            seed or 0,
            num_steps,
            cfg_text,
            cfg_speaker,
            cfg_caption,
            chunk_min_chars,
        ],
        ensure_ascii=False,
        separators=(",", ":"),
    )
    return hashlib.sha256(material.encode()).hexdigest()


def _concat_wav(files: list[Path]) -> tuple[bytes, dict]:
    """標準waveでparams検証後にフレーム連結する。params不一致はValueError。"""
    import io
    import wave

    if not files:
        raise ValueError("no files")
    if len(files) > 50:
        raise ValueError("too many files")
    base_params = None
    chunks: list[bytes] = []
    for p in files:
        with wave.open(str(p), "rb") as w:
            params = (w.getnchannels(), w.getsampwidth(), w.getframerate(), w.getcomptype(), w.getcompname())
            frames = w.readframes(w.getnframes())
        if base_params is None:
            base_params = params
        elif params != base_params:
            raise ValueError(f"wav params mismatch: {p.name}")
        chunks.append(frames)
    nchannels, sampwidth, framerate, comptype, compname = base_params  # type: ignore[misc]
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(nchannels)
        w.setsampwidth(sampwidth)
        w.setframerate(framerate)
        w.setcomptype(comptype, compname)
        for c in chunks:
            w.writeframes(c)
    return buf.getvalue(), {"nchannels": nchannels, "sampwidth": sampwidth, "framerate": framerate}


async def _relay_tts_stream(engine, *, text, emotion, caption, speed_arg, cache_path, audio_url) -> AsyncIterator[str]:
    """irodori SSEを中継しつつ蓄積→完了時に結合・保存。途中失敗はcache書込なし・doneなし。"""
    import tempfile

    chunks: list[bytes] = []
    seq = 0
    try:
        async for wav in engine.stream_speech(text=text, emotion=emotion, caption=caption, speed=speed_arg):
            chunks.append(wav)
            yield f"data: {json.dumps({'type': 'tts_chunk', 'seq': seq, 'audio_base64': base64.b64encode(wav).decode('ascii')}, separators=(',', ':'))}\n\n"
            seq += 1
    except Exception:
        logger.exception("TTS stream relay failed")
        yield f"data: {json.dumps({'type': 'tts_error', 'message': 'stream interrupted'}, separators=(',', ':'))}\n\n"
        return
    if not chunks:
        yield f"data: {json.dumps({'type': 'tts_error', 'message': 'no audio chunks'}, separators=(',', ':'))}\n\n"
        return
    try:
        with tempfile.TemporaryDirectory() as tmp:
            paths = []
            for i, blob in enumerate(chunks):
                p = Path(tmp) / f"chunk{i:03d}.wav"
                p.write_bytes(blob)
                paths.append(p)
            combined, _params = _concat_wav(paths)
    except ValueError:
        logger.exception("TTS stream combine failed")
        yield f"data: {json.dumps({'type': 'tts_error', 'message': 'combine failed'}, separators=(',', ':'))}\n\n"
        return
    cache_path.write_bytes(combined)
    yield f"data: {json.dumps({'type': 'tts_done', 'audio_url': audio_url}, separators=(',', ':'))}\n\n"


def _tts_cache_dir(persona: str) -> Path:
    """personaのTTSキャッシュディレクトリ（無ければ作成）。"""
    from nous.config.settings import get_settings
    from nous.infrastructure.persona_layout import persona_media_dir

    cache_dir = Path(persona_media_dir(get_settings().data_root, persona)) / "tts_cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    return cache_dir


def _tts_cache_key_for(
    *,
    text: str,
    emotion: str,
    caption: str | None,
    voice_speed: float,
    voice_override: str | None,
    voice_resolved: str,
    irodori_config: IrodoriConfig,
) -> str:
    """irodori_config 込みのキャッシュキー。synthesize/stream共用。"""
    adv = irodori_config.advanced
    return _tts_cache_key(
        text=text,
        emotion=emotion,
        caption=caption,
        voice_speed=voice_speed,
        voice_override=voice_override,
        voice_resolved=voice_resolved,
        model=irodori_config.model,
        seed=adv.seed,
        num_steps=adv.num_steps,
        cfg_text=adv.cfg_scale_text,
        cfg_speaker=adv.cfg_scale_speaker,
        cfg_caption=adv.cfg_scale_caption,
        chunk_min_chars=adv.chunk_min_chars,
    )


def _sanitize_cache_filename(filename: object) -> str | None:
    """cache filenameのサニタイズ（serve/delete共用15行重複の統合）。
    basename化＋".."除去。空・wav以外は None。"""
    import os

    safe_name = os.path.basename(str(filename)).replace("..", "").strip()
    if not safe_name or not safe_name.lower().endswith(".wav"):
        return None
    return safe_name


def _do_serve_tts_cache(persona: str, safe_name: str) -> dict | None:
    """cacheファイルの解決。不在は None（応答組み立ては呼び出し側）。"""
    file_path = _tts_cache_dir(persona) / safe_name
    if not file_path.exists():
        return None
    import mimetypes

    mime_type, _ = mimetypes.guess_type(safe_name)
    return {"file_path": str(file_path), "mime_type": mime_type or "audio/wav"}


def _do_delete_tts_cache(persona: str, safe_name: str) -> bool:
    """cacheファイルの削除。冪等 — 不在は False。"""
    file_path = _tts_cache_dir(persona) / safe_name
    if not file_path.exists():
        return False
    file_path.unlink()
    return True
