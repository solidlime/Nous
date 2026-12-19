"""Avatar pack generation — 1画像から Live2D 風アバターパックを生成する。

Gemini Interactions API (image generation) で 6 レイヤーを生成し、PIL/numpy で
位置補正・左右分割・bounds 計算を行って `avatar/` に rig.json と PNG を書く。
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import json
import logging
import math
import os
import shutil
import time
import uuid
import warnings
from io import BytesIO
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

import httpx
import numpy as np
from PIL import Image, ImageOps, UnidentifiedImageError
from starlette.datastructures import UploadFile as StarletteUploadFile
from starlette.responses import JSONResponse, Response

from nous.api.http.errors import api_error
from nous.api.http.routers.chat.avatar_packs import _avatar_dir
from nous.api.http.routers.chat.chat_stream import _resolve_request
from nous.config.settings import get_settings

if TYPE_CHECKING:
    from starlette.requests import Request

logger = logging.getLogger(__name__)

MODEL = "gemini-nano-banana-3"
DEFAULT_BASE_URL = "https://generativelanguage.googleapis.com"
BASE_URL_ENV = "NOUS_AVATAR_GEMINI_BASE_URL"
API_REVISION = "2026-05-20"
MAX_UPLOAD_BYTES = 10 * 1024 * 1024
MULTIPART_OVERHEAD = 64 * 1024
MIN_EDGE = 256
MAX_EDGE = 1024
JOB_DEADLINE_SECONDS = 600
JOB_TTL_SECONDS = 600
JOB_MAX = 50
CALL_TIMEOUT = 300
CALL_RETRIES = 2
RETRY_BACKOFF = (1.0, 4.0)

_RETRYABLE_STATUS = {429, 500, 502, 503, 504}
_ALLOWED_FORMATS = {"PNG", "JPEG", "WEBP"}
_LAYER_ORDER = ("body", "face_base", "eyes_open", "eyes_closed", "mouth_closed", "mouth_lip_open")
_TOTAL_LAYERS = len(_LAYER_ORDER)

_ASPECT_RATIOS: dict[str, float] = {
    "1:1": 1.0,
    "2:3": 2 / 3,
    "3:4": 3 / 4,
    "4:5": 4 / 5,
    "5:4": 5 / 4,
    "4:3": 4 / 3,
    "3:2": 3 / 2,
    "16:9": 16 / 9,
    "9:16": 9 / 16,
}

_PROMPT_PREFIX = (
    "You are editing the attached anime-style character illustration. Keep the exact same canvas size, "
    "framing, character position, scale and proportions as the input image; do not crop, zoom or shift anything."
)

_LAYER_PROMPTS: dict[str, str] = {
    "body": (
        "Isolate ONLY the character's body — neck, shoulders, arms, hands, torso, clothes and accessories "
        "below the neck — as a cutout on a transparent background. Completely remove the head, all hair "
        "above the neck, and the entire background. Reconstruct the neck and collar area hidden behind "
        "the head. Output PNG with transparency. Nothing else in the image."
    ),
    "face_base": (
        "Isolate ONLY the character's head — face, hair (bangs, side hair and back hair attached to the "
        "head), ears and head accessories — as a cutout on a transparent background. Remove the eyes, "
        "eyebrows and mouth from the face and fill those areas with smooth plain skin of a matching tone "
        "and shading. Keep the head outline, hair, colours and line art. Completely remove the body and "
        "the background. Output PNG with transparency. Nothing else in the image."
    ),
    "eyes_open": (
        "Isolate ONLY the character's two open eyes — eyeballs, irises, highlights, upper and lower lash "
        "lines and eyelid creases — as a cutout on a transparent background, at the exact same positions, "
        "shapes and scale as drawn in the input image. Do not include skin, eyebrows, hair, mouth or "
        "anything else. Output PNG with transparency."
    ),
    "eyes_closed": (
        "Isolate ONLY the character's two closed eyes as they look when gently blinking — closed eyelid "
        "curves with the upper lash lines resting closed, following the same eye shapes, positions and "
        "scale as the input image — as a cutout on a transparent background. Do not include open eyes, "
        "skin, eyebrows, hair, mouth or anything else. Output PNG with transparency."
    ),
    "mouth_closed": (
        "Isolate ONLY the character's closed mouth exactly as drawn in the input image, as a cutout on a "
        "transparent background, at the exact same position and scale. Do not include skin, nose, eyes, "
        "hair or anything else. Output PNG with transparency."
    ),
    "mouth_lip_open": (
        "Isolate ONLY the character's open mouth as if speaking — the mouth opened into a small rounded "
        "shape showing the mouth interior — at the same mouth position and scale as the input image, as a "
        "cutout on a transparent background. Do not include the closed mouth, skin, nose, eyes, hair or "
        "anything else. Output PNG with transparency."
    ),
}

# テストから httpx.MockTransport を差し込むためのフック。
_transport: httpx.AsyncBaseTransport | None = None

_SEMAPHORE = asyncio.Semaphore(2)

_jobs: dict[str, dict[str, Any]] = {}
_active_jobs: dict[str, str] = {}


class _UploadError(Exception):
    def __init__(self, status_code: int, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.message = message


class _GenError(Exception):
    """サニタイズ済みの短文だけを持つ生成失敗。"""


def _release_active(job: dict[str, Any]) -> None:
    persona = job["persona"]
    if _active_jobs.get(persona) == job["job_id"]:
        del _active_jobs[persona]


def _discard_job(job_id: str) -> None:
    job = _jobs.pop(job_id, None)
    if job is not None:
        _release_active(job)


def _purge_jobs(now: float | None = None) -> None:
    current = time.monotonic() if now is None else now
    for job_id, job in list(_jobs.items()):
        if job["status"] not in ("done", "failed"):
            continue
        finished_at = job.get("finished_at")
        if finished_at is not None and current - finished_at > JOB_TTL_SECONDS:
            _jobs.pop(job_id, None)
    if len(_jobs) > JOB_MAX:
        finished = sorted(
            (job.get("finished_at") or 0.0, job_id)
            for job_id, job in _jobs.items()
            if job["status"] in ("done", "failed")
        )
        for _, job_id in finished[: len(_jobs) - JOB_MAX]:
            _jobs.pop(job_id, None)


def _reserve_job(persona: str) -> str | None:
    _purge_jobs()
    if persona in _active_jobs:
        return None
    job_id = uuid.uuid4().hex[:12]
    _jobs[job_id] = {
        "job_id": job_id,
        "persona": persona,
        "status": "queued",
        "step": 0,
        "total": _TOTAL_LAYERS,
        "error": None,
        "created_at": time.monotonic(),
        "finished_at": None,
        "task": None,
    }
    _active_jobs[persona] = job_id
    return job_id


def _bound_receive(request: Request, limit: int) -> None:
    """multipart 解析前に body 総量を制限する（Content-Length 偽装・chunked 対策）。"""
    original = request._receive
    total = 0

    async def receive() -> Any:
        nonlocal total
        message = await original()
        body = message.get("body")
        if body:
            total += len(body)
            if total > limit:
                raise _UploadError(413, "Image too large")
        return message

    request._receive = receive


async def _read_bounded(upload: StarletteUploadFile, limit: int) -> bytes:
    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = await upload.read(64 * 1024)
        if not chunk:
            break
        total += len(chunk)
        if total > limit:
            raise _UploadError(413, "Image too large")
        chunks.append(chunk)
    return b"".join(chunks)


def _prepare_image(raw: bytes) -> Image.Image:
    """入力を検証し、RGB の MAX_EDGE 以下・MIN_EDGE 以上の画像にする。"""
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(BytesIO(raw)) as img:
                if img.format not in _ALLOWED_FORMATS:
                    raise _UploadError(415, "Unsupported image (png/jpeg/webp only)")
                if getattr(img, "n_frames", 1) != 1:
                    raise _UploadError(415, "Unsupported image (png/jpeg/webp only)")
                img.load()
                transposed = ImageOps.exif_transpose(img)
                alpha = transposed.mode in ("RGBA", "LA", "PA") or (
                    transposed.mode == "P" and "transparency" in transposed.info
                )
                if alpha:
                    rgba = transposed.convert("RGBA")
                    background = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
                    background.alpha_composite(rgba)
                    rgb = background.convert("RGB")
                else:
                    rgb = transposed.convert("RGB")
    except _UploadError:
        raise
    except (Image.DecompressionBombError, Image.DecompressionBombWarning):
        raise _UploadError(400, "Image too large") from None
    except (UnidentifiedImageError, OSError, ValueError, SyntaxError):
        raise _UploadError(415, "Unsupported image (png/jpeg/webp only)") from None

    width, height = rgb.size
    if min(width, height) < MIN_EDGE:
        raise _UploadError(400, "Image too small")
    if max(width, height) > MAX_EDGE:
        scale = MAX_EDGE / max(width, height)
        size = (max(1, round(width * scale)), max(1, round(height * scale)))
        rgb = rgb.resize(size, Image.Resampling.LANCZOS)
    return rgb


def _crop_to_aspect(img: Image.Image) -> tuple[str, Image.Image]:
    width, height = img.size
    ar = width / height
    name = min(_ASPECT_RATIOS, key=lambda key: abs(math.log(ar / _ASPECT_RATIOS[key])))
    target = _ASPECT_RATIOS[name]
    if ar > target:
        new_width = max(1, min(width, round(height * target)))
        left = (width - new_width) // 2
        box = (left, 0, left + new_width, height)
    else:
        new_height = max(1, min(height, round(width / target)))
        top = (height - new_height) // 2
        box = (0, top, width, top + new_height)
    return name, img.crop(box)


def _encode_png(img: Image.Image) -> bytes:
    out = BytesIO()
    img.save(out, format="PNG")
    return out.getvalue()


def _validated_base_url() -> str:
    raw = os.environ.get(BASE_URL_ENV, "").strip() or DEFAULT_BASE_URL
    parts = urlsplit(raw)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        raise _GenError("invalid gemini base url")
    return raw.rstrip("/")


def _extract_image_data(payload: Any) -> str:
    if isinstance(payload, dict):
        data = payload.get("data")
        if payload.get("type") == "image" and isinstance(data, str):
            return data
        for value in payload.values():
            found = _extract_image_data(value)
            if found:
                return found
    elif isinstance(payload, list):
        for item in payload:
            found = _extract_image_data(item)
            if found:
                return found
    return ""


async def _generate_layer(
    name: str,
    input_b64: str,
    aspect_ratio: str,
    base_url: str,
    api_key: str,
    deadline: float,
) -> bytes:
    url = f"{base_url}/v1beta/interactions"
    headers = {
        "x-goog-api-key": api_key,
        "Api-Revision": API_REVISION,
        "Content-Type": "application/json",
    }
    body = {
        "model": MODEL,
        "input": [
            {"type": "image", "mime_type": "image/png", "data": input_b64},
            {"type": "text", "text": f"{_PROMPT_PREFIX} {_LAYER_PROMPTS[name]}"},
        ],
        "generation_config": {"thinking_level": "high"},
        "response_format": {
            "type": "image",
            "mime_type": "image/png",
            "aspect_ratio": aspect_ratio,
            "image_size": "1K",
            "background": "transparent",
        },
    }
    last_error = "gemini request failed"
    for attempt in range(CALL_RETRIES + 1):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise _GenError("generation timed out")
        timeout = min(CALL_TIMEOUT, remaining)
        try:
            async with httpx.AsyncClient(timeout=timeout, transport=_transport) as client:
                response = await client.post(url, headers=headers, json=body)
        except httpx.TimeoutException:
            last_error = "gemini timeout"
            logger.warning("avatar generation: %s (layer=%s attempt=%d)", last_error, name, attempt + 1)
        except httpx.TransportError:
            last_error = "gemini transport error"
            logger.warning("avatar generation: %s (layer=%s attempt=%d)", last_error, name, attempt + 1)
        else:
            if response.status_code == 200:
                try:
                    payload = response.json()
                except ValueError:
                    raise _GenError("gemini invalid response") from None
                data = _extract_image_data(payload)
                if not data:
                    raise _GenError("gemini returned no image")
                try:
                    return base64.b64decode(data, validate=True)
                except ValueError:
                    raise _GenError("gemini returned invalid image") from None
            if response.status_code not in _RETRYABLE_STATUS:
                raise _GenError(f"gemini status {response.status_code}")
            last_error = f"gemini status {response.status_code}"
            logger.warning("avatar generation: %s (layer=%s attempt=%d)", last_error, name, attempt + 1)
        if attempt < CALL_RETRIES:
            await asyncio.sleep(RETRY_BACKOFF[min(attempt, len(RETRY_BACKOFF) - 1)])
    raise _GenError(last_error)


def _shift_layer(arr: np.ndarray, sx: int, sy: int) -> np.ndarray:
    """内容を (sx, sy) だけ移動し、はみ出しはゼロ埋めする。"""
    height, width = arr.shape[:2]
    out = np.zeros_like(arr)
    if abs(sx) >= width or abs(sy) >= height:
        return out
    if sy >= 0:
        dst_y, src_y = slice(sy, height), slice(0, height - sy)
    else:
        dst_y, src_y = slice(0, height + sy), slice(-sy, height)
    if sx >= 0:
        dst_x, src_x = slice(sx, width), slice(0, width - sx)
    else:
        dst_x, src_x = slice(0, width + sx), slice(-sx, width)
    out[dst_y, dst_x] = arr[src_y, src_x]
    return out


def _estimate_shift(input_fft: np.ndarray, input2_fft: np.ndarray, arr: np.ndarray) -> tuple[int, int]:
    """レイヤーを入力に重ねるための補正シフト (sx, sy) をマスク付き FFT 相互相関で推定する。"""
    height, width = arr.shape[:2]
    weight = arr[..., 3].astype(np.float64) / 255.0
    total = float(weight.sum())
    if total <= 0:
        return 0, 0
    gray = np.asarray(Image.fromarray(arr).convert("L"), dtype=np.float64)
    weighted_gray = weight * gray
    weight_fft = np.fft.rfft2(weight)
    sum_i = np.fft.irfft2(input_fft * np.conj(weight_fft), s=(height, width))
    sum_i2 = np.fft.irfft2(input2_fft * np.conj(weight_fft), s=(height, width))
    sum_il = np.fft.irfft2(input_fft * np.conj(np.fft.rfft2(weighted_gray)), s=(height, width))
    sum_l = float(weighted_gray.sum())
    sum_l2 = float((weighted_gray * gray).sum())
    var_l = sum_l2 - sum_l * sum_l / total
    if var_l <= 1e-6:
        return 0, 0
    var_i = sum_i2 - sum_i * sum_i / total
    numerator = sum_il - sum_i * sum_l / total
    denominator = np.sqrt(np.maximum(var_i, 0.0) * var_l)
    with np.errstate(divide="ignore", invalid="ignore"):
        score = np.where(denominator > 1e-6, numerator / denominator, -np.inf)
    index = int(np.argmax(score))
    sy, sx = divmod(index, width)
    if sy > height // 2:
        sy -= height
    if sx > width // 2:
        sx -= width
    # 相関ピーク (sx, sy) はそのまま戻し量になる。
    return sx, sy


def _coverage(arr: np.ndarray) -> tuple[float, float]:
    mask = arr[..., 3] > 16
    covered = float(mask.mean())
    return covered, 1.0 - covered


def _centroid(arr: np.ndarray) -> tuple[float, float]:
    alpha = arr[..., 3].astype(np.float64)
    total = float(alpha.sum())
    if total <= 0:
        raise _GenError("layer empty")
    height, width = arr.shape[:2]
    xs = np.arange(width, dtype=np.float64)
    ys = np.arange(height, dtype=np.float64)
    cx = float((alpha.sum(axis=0) * xs).sum() / total)
    cy = float((alpha.sum(axis=1) * ys).sum() / total)
    return cx, cy


def _bbox(arr: np.ndarray, pad: int = 2) -> dict[str, int]:
    height, width = arr.shape[:2]
    ys, xs = np.nonzero(arr[..., 3] > 16)
    x = max(0, int(xs.min()) - pad)
    y = max(0, int(ys.min()) - pad)
    x2 = min(width, int(xs.max()) + 1 + pad)
    y2 = min(height, int(ys.max()) + 1 + pad)
    return {"x": x, "y": y, "w": x2 - x, "h": y2 - y}


def _encode_crop(arr: np.ndarray, bounds: dict[str, int]) -> bytes:
    x, y, w, h = bounds["x"], bounds["y"], bounds["w"], bounds["h"]
    crop = arr[y : y + h, x : x + w]
    return _encode_png(Image.fromarray(crop))


def _split_eyes(
    eyes_open: np.ndarray, eyes_closed: np.ndarray
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    height, width = eyes_open.shape[:2]
    columns = (eyes_open[..., 3] > 16).sum(axis=0).astype(np.float64)
    start = max(0, int(0.3 * width))
    end = min(width - 1, int(0.7 * width))
    band = columns[start : end + 1]
    minimum = band.min()
    candidates = [start + offset for offset, value in enumerate(band) if value == minimum]
    split_x = min(candidates, key=lambda column: abs(column - width / 2))

    def half(arr: np.ndarray, x0: int, x1: int) -> np.ndarray:
        out = np.zeros_like(arr)
        out[:, x0:x1] = arr[:, x0:x1]
        return out

    def count(arr: np.ndarray) -> int:
        return int((arr[..., 3] > 16).sum())

    r_open = half(eyes_open, 0, split_x)
    l_open = half(eyes_open, split_x, width)
    r_closed = half(eyes_closed, 0, split_x)
    l_closed = half(eyes_closed, split_x, width)
    if min(count(r_open), count(l_open), count(r_closed), count(l_closed)) < 4:
        raise _GenError("eye split failed")
    return r_open, l_open, r_closed, l_closed


def _build_pack(
    canvas: Image.Image, layer_pngs: dict[str, bytes], job8: str
) -> tuple[dict[str, Any], dict[str, bytes]]:
    width, height = canvas.size
    input_gray = np.asarray(canvas.convert("L"), dtype=np.float64)
    input_fft = np.fft.rfft2(input_gray)
    input2_fft = np.fft.rfft2(input_gray * input_gray)
    arrays: dict[str, np.ndarray] = {}
    for name in _LAYER_ORDER:
        try:
            with Image.open(BytesIO(layer_pngs[name])) as img:
                rgba = img.convert("RGBA")
                arr = np.array(rgba, dtype=np.uint8)
        except (UnidentifiedImageError, OSError, ValueError):
            raise _GenError(f"layer {name} is not an image") from None
        arr = arr.copy()
        arr[arr[..., 3] < 16, 3] = 0
        if rgba.size != (width, height):
            resized = Image.fromarray(arr).resize((width, height), Image.Resampling.LANCZOS)
            arr = np.array(resized, dtype=np.uint8)
            arr = arr.copy()
            arr[arr[..., 3] < 16, 3] = 0
        arrays[name] = arr

    limit_x = max(1, round(width * 0.02))
    limit_y = max(1, round(height * 0.02))
    for name in _LAYER_ORDER:
        sx, sy = _estimate_shift(input_fft, input2_fft, arrays[name])
        if abs(sx) > limit_x or abs(sy) > limit_y:
            raise _GenError(f"layer misaligned: {name}")
        if sx or sy:
            arrays[name] = _shift_layer(arrays[name], sx, sy)

    ranges = {
        "face_base": (0.05, 0.95, 0.2),
        "body": (0.03, 0.95, 0.2),
        "eyes_open": (0.002, 0.15, 0.0),
        "eyes_closed": (0.002, 0.15, 0.0),
        "mouth_closed": (0.0005, 0.08, 0.0),
        "mouth_lip_open": (0.0005, 0.08, 0.0),
    }
    for name, (low, high, min_transparent) in ranges.items():
        covered, transparent = _coverage(arrays[name])
        if not (low <= covered <= high) or transparent < min_transparent:
            raise _GenError(f"layer {name} coverage out of range")

    r_open, l_open, r_closed, l_closed = _split_eyes(arrays["eyes_open"], arrays["eyes_closed"])

    eye_r_x, eye_r_y = _centroid(r_open)
    eye_l_x, eye_l_y = _centroid(l_open)
    mouth_x, mouth_y = _centroid(arrays["mouth_closed"])
    if eye_l_x <= eye_r_x:
        raise _GenError("eye centers inverted")

    eye_r_center = [round(eye_r_x, 2), round(eye_r_y, 2)]
    eye_l_center = [round(eye_l_x, 2), round(eye_l_y, 2)]
    mouth_center = [round(mouth_x, 2), round(mouth_y, 2)]
    theta = round(math.degrees(math.atan2(eye_l_y - eye_r_y, eye_l_x - eye_r_x)))
    head_pivot = [
        round((eye_l_center[0] + eye_r_center[0]) / 2, 2),
        round(min(height - 1, mouth_center[1] + 0.12 * height), 2),
    ]
    neck_pivot = [
        head_pivot[0],
        round(min(height - 1, head_pivot[1] + 0.10 * height), 2),
    ]

    sources: dict[str, np.ndarray] = {
        "body_inner": arrays["body"],
        "face_base": arrays["face_base"],
        "eye_R_open": r_open,
        "eye_L_open": l_open,
        "eye_R_closed": r_closed,
        "eye_L_closed": l_closed,
        "mouth_lip_open": arrays["mouth_lip_open"],
        "mouth_closed": arrays["mouth_closed"],
    }
    part_defs = [
        ("body_inner", "body", 4, neck_pivot, 8, 12),
        ("face_base", "head", 15, head_pivot, 8, 8),
        ("eye_R_open", "face", 20, eye_r_center, 4, 2),
        ("eye_L_open", "face", 21, eye_l_center, 4, 2),
        ("eye_R_closed", "face", 33, eye_r_center, 4, 2),
        ("eye_L_closed", "face", 34, eye_l_center, 4, 2),
        ("mouth_lip_open", "face", 38, mouth_center, 4, 2),
        ("mouth_closed", "face", 40, mouth_center, 4, 2),
    ]
    parts: list[dict[str, Any]] = []
    outputs: dict[str, bytes] = {}
    for part_id, group, z_index, pivot, mesh_cols, mesh_rows in part_defs:
        arr = sources[part_id]
        bounds = _bbox(arr)
        outputs[part_id] = _encode_crop(arr, bounds)
        parts.append(
            {
                "id": part_id,
                "name": part_id,
                "group": group,
                "zIndex": z_index,
                "pivot": pivot,
                "meshCols": mesh_cols,
                "meshRows": mesh_rows,
                "src": f"parts/gen-{job8}-{part_id}.png",
                "bounds": bounds,
                "visible": True,
                "opacity": 1,
            }
        )

    rig = {
        "schema": 2,
        "modelName": "nous-generated-nb3",
        "version": "1.0.0",
        "canvasWidth": width,
        "canvasHeight": height,
        "headPivot": head_pivot,
        "neckPivot": neck_pivot,
        "eyeLCenter": eye_l_center,
        "eyeRCenter": eye_r_center,
        "mouthCenter": mouth_center,
        "expressionAxes": {"openMouth": theta, "closedMouth": theta},
        "bust": False,
        "parts": parts,
    }
    return rig, outputs


def _write_pack(persona: str, job8: str, outputs: dict[str, bytes], rig: dict[str, Any]) -> None:
    avatar = _avatar_dir(persona)
    parts_dir = avatar / "parts"
    tmp_dir = avatar / f".gen-{job8}"
    rig_path = avatar / "rig.json"
    tmp_rig = avatar / f".rig-{job8}.tmp"

    old_refs: set[str] = set()
    if rig_path.is_file():
        try:
            old = json.loads(rig_path.read_text(encoding="utf-8"))
            for part in old.get("parts", []):
                if isinstance(part, dict) and isinstance(part.get("src"), str):
                    old_refs.add(part["src"])
        except (OSError, ValueError):
            old_refs = set()

    with contextlib.suppress(OSError):
        shutil.rmtree(tmp_dir, ignore_errors=True)
    tmp_dir.mkdir(parents=True, exist_ok=True)
    parts_dir.mkdir(parents=True, exist_ok=True)
    try:
        for part_id, data in outputs.items():
            (tmp_dir / f"gen-{job8}-{part_id}.png").write_bytes(data)
        (tmp_dir / "rig.json").write_text(json.dumps(rig, ensure_ascii=False), encoding="utf-8")

        new_refs = {f"parts/gen-{job8}-{part_id}.png" for part_id in outputs}
        for part_id in outputs:
            name = f"gen-{job8}-{part_id}.png"
            os.replace(tmp_dir / name, parts_dir / name)
        os.replace(tmp_dir / "rig.json", tmp_rig)
        os.replace(tmp_rig, rig_path)

        for stale in parts_dir.glob("gen-*.png"):
            rel = f"parts/{stale.name}"
            if rel not in new_refs and rel not in old_refs:
                stale.unlink(missing_ok=True)
    finally:
        with contextlib.suppress(OSError):
            shutil.rmtree(tmp_dir, ignore_errors=True)
        tmp_rig.unlink(missing_ok=True)


async def _generate_pack(
    job: dict[str, Any], prepared: Image.Image, deadline: float
) -> tuple[str, dict[str, bytes], dict[str, Any]]:
    async with _SEMAPHORE:
        aspect_ratio, canvas = await asyncio.to_thread(_crop_to_aspect, prepared)
        png = await asyncio.to_thread(_encode_png, canvas)
        input_b64 = base64.b64encode(png).decode("ascii")
        base_url = _validated_base_url()
        api_key = get_settings().google_api_key
        layer_pngs: dict[str, bytes] = {}
        for index, name in enumerate(_LAYER_ORDER):
            layer_pngs[name] = await _generate_layer(name, input_b64, aspect_ratio, base_url, api_key, deadline)
            job["step"] = index + 1
        job8 = job["job_id"][:8]
        rig, outputs = await asyncio.to_thread(_build_pack, canvas, layer_pngs, job8)
        return job8, outputs, rig


async def _run_job(job: dict[str, Any], prepared: Image.Image, deadline: float) -> None:
    try:
        job8, outputs, rig = await asyncio.wait_for(
            _generate_pack(job, prepared, deadline), timeout=JOB_DEADLINE_SECONDS
        )
        if time.monotonic() >= deadline:
            raise _GenError("generation timed out")
        await asyncio.to_thread(_write_pack, job["persona"], job8, outputs, rig)
    except _GenError as exc:
        job["status"] = "failed"
        job["error"] = str(exc)
        logger.warning("avatar generation failed (%s): %s", job["job_id"], exc)
    except TimeoutError:
        job["status"] = "failed"
        job["error"] = "generation timed out"
        logger.warning("avatar generation timed out (%s)", job["job_id"])
    except asyncio.CancelledError:
        job["status"] = "failed"
        job["error"] = "generation cancelled"
        raise
    except Exception:
        job["status"] = "failed"
        job["error"] = "generation failed"
        logger.exception("avatar generation crashed (%s)", job["job_id"])
    else:
        job["status"] = "done"
    finally:
        job["finished_at"] = time.monotonic()
        job["task"] = None
        _release_active(job)


async def get_avatar_generate(request: Request) -> Response:
    """GET /api/chat/{persona}/avatar/generate — 生成可否を返す。"""
    persona, ctx = _resolve_request(request)
    if not ctx:
        return api_error(404, "Persona not found")
    settings = get_settings()
    return JSONResponse({"available": bool(settings.google_api_key), "model": MODEL})


async def post_avatar_generate(request: Request) -> Response:
    """POST /api/chat/{persona}/avatar/generate — 画像からパック生成ジョブを開始する。"""
    persona, ctx = _resolve_request(request)
    if not ctx:
        return api_error(404, "Persona not found")
    if not get_settings().google_api_key:
        return api_error(503, "Avatar generation is not configured")

    limit = MAX_UPLOAD_BYTES + MULTIPART_OVERHEAD
    content_length = request.headers.get("content-length")
    if content_length is not None:
        try:
            declared = int(content_length)
        except ValueError:
            return api_error(400, "Invalid Content-Length")
        if declared > limit:
            return api_error(413, "Image too large")

    # await を挟まずに check-and-set する（asyncio の単一スレッド性を利用）。
    job_id = _reserve_job(persona)
    if job_id is None:
        return api_error(409, "Avatar generation already in progress")

    _bound_receive(request, limit)
    try:
        form = await request.form()
        upload = form.get("file")
        if not isinstance(upload, StarletteUploadFile):
            raise _UploadError(400, "Missing file")
        raw = await _read_bounded(upload, MAX_UPLOAD_BYTES)
        if not raw:
            raise _UploadError(400, "Empty file")
        prepared = await asyncio.to_thread(_prepare_image, raw)
    except _UploadError as exc:
        _discard_job(job_id)
        return api_error(exc.status_code, exc.message)
    except Exception:
        _discard_job(job_id)
        logger.exception("avatar generation: failed to accept upload")
        return api_error(500, "Avatar generation failed")
    except BaseException:
        _discard_job(job_id)
        raise

    job = _jobs[job_id]
    job["status"] = "running"
    deadline = time.monotonic() + JOB_DEADLINE_SECONDS
    job["task"] = asyncio.create_task(_run_job(job, prepared, deadline))
    return JSONResponse({"job_id": job_id}, status_code=202)


async def get_avatar_generate_job(request: Request) -> Response:
    """GET /api/chat/{persona}/avatar/generate/{job_id} — ジョブ状態を返す。"""
    persona, ctx = _resolve_request(request)
    if not ctx:
        return api_error(404, "Persona not found")
    _purge_jobs()
    job_id = request.path_params.get("job_id", "")
    job = _jobs.get(job_id)
    if job is None or job["persona"] != persona:
        return api_error(404, "Avatar job not found")
    return JSONResponse(
        {
            "job_id": job["job_id"],
            "status": job["status"],
            "step": job["step"],
            "total": job["total"],
            "error": job["error"],
        }
    )
