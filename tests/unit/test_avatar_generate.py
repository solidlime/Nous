"""Avatar generation endpoints / pipeline のユニットテスト（偽 Gemini は httpx.MockTransport）。"""

from __future__ import annotations

import asyncio
import base64
import json
import time
from contextlib import contextmanager
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

import httpx
import numpy as np
import pytest
from PIL import Image, ImageDraw
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.routing import Route
from starlette.testclient import TestClient

from nous.api.http.routers.chat import avatar_generate, avatar_packs

if TYPE_CHECKING:
    from collections.abc import Iterator

pytestmark = pytest.mark.unit

PERSONA = "herta"
OTHER = "other"
API_KEY = "test-api-key"

CANVAS = (512, 768)
BODY_BOX = (156, 360, 356, 740)
HEAD_BOX = (140, 80, 372, 360)
LEFT_EYE_BOX = (150, 220, 250, 250)
RIGHT_EYE_BOX = (262, 220, 362, 250)
MOUTH_BOX = (236, 300, 276, 312)

LAYER_MARKERS = (
    ("ONLY the character's body", "body"),
    ("ONLY the character's head", "face_base"),
    ("two open eyes", "eyes_open"),
    ("two closed eyes", "eyes_closed"),
    ("ONLY the character's closed mouth", "mouth_closed"),
    ("open mouth as if speaking", "mouth_lip_open"),
)


def _png(img: Image.Image) -> bytes:
    out = BytesIO()
    img.save(out, format="PNG")
    return out.getvalue()


_HEIGHT, _WIDTH = CANVAS[1], CANVAS[0]
_TEXTURE = np.random.default_rng(1234).random((_HEIGHT, _WIDTH))


def _colorize(base: tuple[int, int, int], contrast: float = 0.55) -> np.ndarray:
    factor = (1.0 - contrast) + contrast * _TEXTURE[..., None]
    return np.clip(np.array(base, dtype=np.float64) * factor, 0, 255).astype(np.uint8)


def _mask(painter: Any) -> np.ndarray:
    img = Image.new("L", CANVAS, 0)
    painter(ImageDraw.Draw(img))
    return np.asarray(img) > 127


_BODY_MASK = _mask(lambda d: d.rectangle(BODY_BOX, fill=255))
_HEAD_MASK = _mask(lambda d: d.ellipse(HEAD_BOX, fill=255))
_HAIR_MASK = _mask(lambda d: d.rectangle((140, 80, 372, 150), fill=255))
_LEFT_EYE_MASK = _mask(lambda d: d.ellipse(LEFT_EYE_BOX, fill=255))
_RIGHT_EYE_MASK = _mask(lambda d: d.ellipse(RIGHT_EYE_BOX, fill=255))
_EYES_MASK = _LEFT_EYE_MASK | _RIGHT_EYE_MASK
_CLOSED_EYES_MASK = _mask(
    lambda d: (
        d.ellipse((150, 228, 250, 244), fill=255),
        d.ellipse((262, 228, 362, 244), fill=255),
    )
)
_MOUTH_MASK = _mask(lambda d: d.rectangle(MOUTH_BOX, fill=255))
_LIP_MASK = _mask(lambda d: d.ellipse((234, 294, 278, 320), fill=255))


def _input_image() -> Image.Image:
    rgb = np.full((_HEIGHT, _WIDTH, 3), 255, dtype=np.uint8)
    for mask, base in (
        (_BODY_MASK, (90, 120, 180)),
        (_HEAD_MASK, (255, 220, 190)),
        (_HAIR_MASK, (120, 70, 40)),
        (_EYES_MASK, (30, 30, 30)),
        (_MOUTH_MASK, (200, 60, 60)),
    ):
        rgb[mask] = _colorize(base)[mask]
    return Image.fromarray(rgb)


def _rgba(mask: np.ndarray, base: tuple[int, int, int]) -> np.ndarray:
    arr = np.zeros((_HEIGHT, _WIDTH, 4), dtype=np.uint8)
    arr[mask, :3] = _colorize(base)[mask]
    arr[mask, 3] = 255
    return arr


def _shift_rgba(arr: np.ndarray, dx: int, dy: int) -> np.ndarray:
    out = np.zeros_like(arr)
    ys = slice(dy, _HEIGHT) if dy >= 0 else slice(0, _HEIGHT + dy)
    ysrc = slice(0, _HEIGHT - dy) if dy >= 0 else slice(-dy, _HEIGHT)
    xs = slice(dx, _WIDTH) if dx >= 0 else slice(0, _WIDTH + dx)
    xsrc = slice(0, _WIDTH - dx) if dx >= 0 else slice(-dx, _WIDTH)
    out[ys, xs] = arr[ysrc, xsrc]
    return out


def _base_layer_arrays() -> dict[str, np.ndarray]:
    face = np.zeros((_HEIGHT, _WIDTH, 4), dtype=np.uint8)
    face[_HEAD_MASK, :3] = _colorize((255, 220, 190))[_HEAD_MASK]
    face[_HEAD_MASK, 3] = 255
    face[_HAIR_MASK, :3] = _colorize((120, 70, 40))[_HAIR_MASK]
    face[_HAIR_MASK, 3] = 255
    return {
        "body": _rgba(_BODY_MASK, (90, 120, 180)),
        "face_base": face,
        "eyes_open": _rgba(_EYES_MASK, (30, 30, 30)),
        "eyes_closed": _rgba(_CLOSED_EYES_MASK, (30, 30, 30)),
        "mouth_closed": _rgba(_MOUTH_MASK, (200, 60, 60)),
        "mouth_lip_open": _rgba(_LIP_MASK, (140, 40, 40)),
    }


def _layer_pngs(shifts: dict[str, tuple[int, int]] | None = None) -> dict[str, bytes]:
    shifts = shifts or {}
    arrays = _base_layer_arrays()
    result: dict[str, bytes] = {}
    for name, arr in arrays.items():
        dx, dy = shifts.get(name, (0, 0))
        if dx or dy:
            arr = _shift_rgba(arr, dx, dy)
        result[name] = _png(Image.fromarray(arr))
    return result


def _layer_from_prompt(prompt: str) -> str:
    for marker, name in LAYER_MARKERS:
        if marker in prompt:
            return name
    raise AssertionError(f"unknown prompt: {prompt}")


def _transparent_png() -> bytes:
    img = Image.new("RGBA", CANVAS, (0, 0, 0, 0))
    return _png(img)


class FakeGemini:
    def __init__(
        self,
        *,
        layers: dict[str, bytes] | None = None,
        statuses: list[int] | None = None,
        always_status: int | None = None,
        secret_body: str = "",
        delay: float = 0.0,
    ) -> None:
        self.layers = layers if layers is not None else _layer_pngs()
        self.statuses = list(statuses or [])
        self.always_status = always_status
        self.secret_body = secret_body
        self.delay = delay
        self.calls = 0
        self.requests: list[httpx.Request] = []

    async def __call__(self, request: httpx.Request) -> httpx.Response:
        self.calls += 1
        self.requests.append(request)
        if self.delay:
            await asyncio.sleep(self.delay)
        if self.always_status is not None:
            return httpx.Response(self.always_status, text=self.secret_body)
        if self.statuses:
            code = self.statuses.pop(0)
            if code != 200:
                return httpx.Response(code, text=self.secret_body)
        body = json.loads(request.content)
        layer = _layer_from_prompt(body["input"][1]["text"])
        payload = {
            "steps": [
                {
                    "type": "model_output",
                    "content": [
                        {
                            "type": "image",
                            "mime_type": "image/png",
                            "data": base64.b64encode(self.layers[layer]).decode(),
                        }
                    ],
                }
            ]
        }
        return httpx.Response(200, json=payload)


def _routes() -> list[Route]:
    return [
        Route("/api/chat/{persona}/avatar/generate", avatar_generate.get_avatar_generate, methods=["GET"]),
        Route("/api/chat/{persona}/avatar/generate", avatar_generate.post_avatar_generate, methods=["POST"]),
        Route(
            "/api/chat/{persona}/avatar/generate/{job_id}",
            avatar_generate.get_avatar_generate_job,
            methods=["GET"],
        ),
        Route("/api/chat/{persona}/avatar/files/{path:path}", avatar_packs.serve_avatar_file, methods=["GET"]),
    ]


@contextmanager
def _client() -> Iterator[TestClient]:
    with TestClient(Starlette(routes=_routes())) as client:
        yield client


@pytest.fixture(autouse=True)
def _isolate_jobs(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(avatar_generate, "_jobs", {})
    monkeypatch.setattr(avatar_generate, "_active_jobs", {})
    monkeypatch.setattr(avatar_generate, "_SEMAPHORE", asyncio.Semaphore(2))
    monkeypatch.setattr(avatar_generate, "RETRY_BACKOFF", (0.0, 0.0))


@pytest.fixture
def env(tmp_path: Any, monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    settings = SimpleNamespace(data_root=str(tmp_path), google_api_key=API_KEY)
    monkeypatch.setattr(avatar_generate, "get_settings", lambda: settings)
    monkeypatch.setattr(avatar_packs, "get_settings", lambda: settings)
    valid = {PERSONA, OTHER}

    def resolve(request: Any) -> tuple[str, Any]:
        persona = request.path_params.get("persona", "")
        if persona not in valid:
            return persona, None
        return persona, SimpleNamespace(persona=persona)

    monkeypatch.setattr(avatar_generate, "_resolve_request", resolve)
    monkeypatch.setattr(avatar_packs, "_resolve_request", resolve)
    monkeypatch.delenv(avatar_generate.BASE_URL_ENV, raising=False)
    return settings


def _install(monkeypatch: pytest.MonkeyPatch, fake: FakeGemini) -> FakeGemini:
    monkeypatch.setattr(avatar_generate, "_transport", httpx.MockTransport(fake))
    return fake


def _start(client: TestClient, persona: str, image: Image.Image | None = None) -> str:
    raw = _png(image if image is not None else _input_image())
    resp = client.post(
        f"/api/chat/{persona}/avatar/generate",
        files={"file": ("input.png", raw, "image/png")},
    )
    assert resp.status_code == 202, resp.text
    return resp.json()["job_id"]


def _wait(client: TestClient, persona: str, job_id: str, timeout: float = 15.0) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        resp = client.get(f"/api/chat/{persona}/avatar/generate/{job_id}")
        assert resp.status_code == 200, resp.text
        data = resp.json()
        if data["status"] in ("done", "failed"):
            return data
        time.sleep(0.02)
    raise AssertionError("job did not finish")


def _run(client: TestClient, persona: str = PERSONA) -> tuple[str, dict[str, Any]]:
    job_id = _start(client, persona)
    result = _wait(client, persona, job_id)
    assert result["status"] == "done", result
    return job_id, result


def _avatar_dir(root: Any, persona: str = PERSONA) -> Path:
    return Path(root) / "persona" / persona / "media" / "avatar"


def _rig(root: Any, persona: str = PERSONA) -> dict[str, Any]:
    return json.loads((_avatar_dir(root, persona) / "rig.json").read_text(encoding="utf-8"))


class TestGenerateSuccess:
    def test_get_availability(self, env: SimpleNamespace) -> None:
        with _client() as client:
            resp = client.get(f"/api/chat/{PERSONA}/avatar/generate")
        assert resp.status_code == 200
        assert resp.json() == {"available": True, "model": avatar_generate.MODEL}

    def test_generates_pack_end_to_end(self, env: SimpleNamespace, monkeypatch: pytest.MonkeyPatch) -> None:
        fake = _install(monkeypatch, FakeGemini())
        with _client() as client:
            job_id, result = _run(client)
        assert result == {"job_id": job_id, "status": "done", "step": 6, "total": 6, "error": None}
        assert fake.calls == 6

        # リクエスト契約
        body = json.loads(fake.requests[0].content)
        assert fake.requests[0].headers["x-goog-api-key"] == API_KEY
        assert fake.requests[0].headers["Api-Revision"] == "2026-05-20"
        assert body["model"] == avatar_generate.MODEL
        assert body["response_format"]["aspect_ratio"] == "2:3"
        assert body["response_format"]["background"] == "transparent"
        assert body["generation_config"] == {"thinking_level": "high"}

        avatar = _avatar_dir(env.data_root)
        rig = json.loads((avatar / "rig.json").read_text(encoding="utf-8"))
        assert rig["schema"] == 2
        assert rig["modelName"] == "nous-generated-nb3"
        assert rig["version"] == "1.0.0"
        assert rig["canvasWidth"] == CANVAS[0]
        assert rig["canvasHeight"] == CANVAS[1]
        assert rig["bust"] is False
        for key in ("headPivot", "neckPivot", "eyeLCenter", "eyeRCenter", "mouthCenter"):
            assert len(rig[key]) == 2
        assert rig["expressionAxes"] == {
            "openMouth": rig["expressionAxes"]["closedMouth"],
            "closedMouth": rig["expressionAxes"]["closedMouth"],
        }
        assert rig["eyeLCenter"][0] > rig["eyeRCenter"][0]

        expected_parts = [
            ("body_inner", "body", 4, "neckPivot"),
            ("face_base", "head", 15, "headPivot"),
            ("eye_R_open", "face", 20, "eyeRCenter"),
            ("eye_L_open", "face", 21, "eyeLCenter"),
            ("eye_R_closed", "face", 33, "eyeRCenter"),
            ("eye_L_closed", "face", 34, "eyeLCenter"),
            ("mouth_lip_open", "face", 38, "mouthCenter"),
            ("mouth_closed", "face", 40, "mouthCenter"),
        ]
        parts = rig["parts"]
        assert [p["id"] for p in parts] == [e[0] for e in expected_parts]
        job8 = job_id[:8]
        for part, (part_id, group, z_index, pivot_key) in zip(parts, expected_parts, strict=True):
            assert part["name"] == part_id
            assert part["group"] == group
            assert part["zIndex"] == z_index
            assert part["pivot"] == rig[pivot_key]
            assert part["visible"] is True
            assert part["opacity"] == 1
            assert part["src"] == f"parts/gen-{job8}-{part_id}.png"
            bounds = part["bounds"]
            assert bounds["x"] >= 0 and bounds["y"] >= 0
            assert bounds["w"] > 0 and bounds["h"] > 0
            assert bounds["x"] + bounds["w"] <= rig["canvasWidth"]
            assert bounds["y"] + bounds["h"] <= rig["canvasHeight"]
            path = avatar / part["src"]
            assert path.is_file()
            with Image.open(path) as img:
                assert img.mode == "RGBA"
                assert img.size == (bounds["w"], bounds["h"])

        by_id = {p["id"]: p for p in parts}
        assert by_id["eye_R_open"]["bounds"]["x"] < by_id["eye_L_open"]["bounds"]["x"]
        assert len(list((avatar / "parts").glob(f"gen-{job8}-*.png"))) == 8
        assert not list(avatar.glob(".gen-*"))

    def test_retries_429_then_succeeds(self, env: SimpleNamespace, monkeypatch: pytest.MonkeyPatch) -> None:
        fake = _install(monkeypatch, FakeGemini(statuses=[429]))
        with _client() as client:
            _run(client)
        assert fake.calls == 7


def _chunked_request(receive: Any) -> Request:
    path = f"/api/chat/{PERSONA}/avatar/generate"
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": path,
        "raw_path": path.encode(),
        "query_string": b"",
        "headers": [(b"content-type", b"multipart/form-data; boundary=testboundary")],
        "path_params": {"persona": PERSONA},
        "server": ("testserver", 80),
        "client": ("testclient", 123),
    }
    return Request(scope, receive)


class TestAuthAndValidation:
    def test_unavailable_without_api_key(self, env: SimpleNamespace, monkeypatch: pytest.MonkeyPatch) -> None:
        env.google_api_key = ""
        fake = _install(monkeypatch, FakeGemini())
        with _client() as client:
            assert client.get(f"/api/chat/{PERSONA}/avatar/generate").json()["available"] is False
            resp = client.post(
                f"/api/chat/{PERSONA}/avatar/generate",
                files={"file": ("input.png", _png(_input_image()), "image/png")},
            )
        assert resp.status_code == 503
        assert resp.json()["error"]["message"] == "Avatar generation is not configured"
        assert fake.calls == 0

    def test_missing_persona_is_404(self, env: SimpleNamespace, monkeypatch: pytest.MonkeyPatch) -> None:
        _install(monkeypatch, FakeGemini())
        with _client() as client:
            assert client.get("/api/chat/nobody/avatar/generate").status_code == 404
            resp = client.post(
                "/api/chat/nobody/avatar/generate",
                files={"file": ("input.png", _png(_input_image()), "image/png")},
            )
            assert resp.status_code == 404

    def test_other_persona_cannot_see_job(self, env: SimpleNamespace, monkeypatch: pytest.MonkeyPatch) -> None:
        _install(monkeypatch, FakeGemini(delay=0.1))
        with _client() as client:
            job_id = _start(client, PERSONA)
            resp = client.get(f"/api/chat/{OTHER}/avatar/generate/{job_id}")
            assert resp.status_code == 404
            assert client.get(f"/api/chat/{OTHER}/avatar/generate/nope").status_code == 404
            _wait(client, PERSONA, job_id)

    def test_second_post_conflicts_then_allowed_after_done(
        self, env: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _install(monkeypatch, FakeGemini(delay=0.15))
        raw = _png(_input_image())
        with _client() as client:
            first = client.post(f"/api/chat/{PERSONA}/avatar/generate", files={"file": ("a.png", raw, "image/png")})
            assert first.status_code == 202
            second = client.post(f"/api/chat/{PERSONA}/avatar/generate", files={"file": ("b.png", raw, "image/png")})
            assert second.status_code == 409
            _wait(client, PERSONA, first.json()["job_id"])
            _run(client)

    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            (b"not an image", 415),
            (b"", 400),
        ],
    )
    def test_rejects_bad_upload(
        self, env: SimpleNamespace, monkeypatch: pytest.MonkeyPatch, raw: bytes, expected: int
    ) -> None:
        fake = _install(monkeypatch, FakeGemini())
        with _client() as client:
            resp = client.post(
                f"/api/chat/{PERSONA}/avatar/generate",
                files={"file": ("bad.png", raw, "image/png")},
            )
        assert resp.status_code == expected
        assert fake.calls == 0
        assert avatar_generate._active_jobs == {}

    def test_rejects_oversized_upload(self, env: SimpleNamespace, monkeypatch: pytest.MonkeyPatch) -> None:
        fake = _install(monkeypatch, FakeGemini())
        with _client() as client:
            resp = client.post(
                f"/api/chat/{PERSONA}/avatar/generate",
                files={"file": ("big.png", b"0" * (10 * 1024 * 1024 + 1), "image/png")},
            )
        assert resp.status_code == 413
        assert fake.calls == 0

    def test_rejects_oversized_upload_by_content_length(
        self, env: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        fake = _install(monkeypatch, FakeGemini())
        with _client() as client:
            resp = client.post(
                f"/api/chat/{PERSONA}/avatar/generate",
                files={"file": ("big.png", b"0" * (11 * 1024 * 1024), "image/png")},
            )
        assert resp.status_code == 413
        assert resp.json()["error"]["message"] == "Image too large"
        assert fake.calls == 0
        assert avatar_generate._active_jobs == {}
        assert avatar_generate._jobs == {}

    async def test_rejects_chunked_upload_without_content_length(
        self, env: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        fake = _install(monkeypatch, FakeGemini())
        total_chunks = 1000
        prefix = (
            b"--testboundary\r\n"
            b'Content-Disposition: form-data; name="file"; filename="big.png"\r\n'
            b"Content-Type: image/png\r\n\r\n"
        )
        chunk = b"x" * (64 * 1024)
        calls = 0

        async def receive() -> dict[str, Any]:
            nonlocal calls
            calls += 1
            if calls > total_chunks:
                return {"type": "http.request", "body": b"", "more_body": False}
            body = prefix + chunk[len(prefix) :] if calls == 1 else chunk
            return {"type": "http.request", "body": body, "more_body": True}

        request = _chunked_request(receive)
        resp = await avatar_generate.post_avatar_generate(request)
        assert resp.status_code == 413
        assert json.loads(bytes(resp.body))["error"]["message"] == "Image too large"
        assert calls < total_chunks
        assert fake.calls == 0
        assert avatar_generate._active_jobs == {}
        assert avatar_generate._jobs == {}

    async def test_post_cancelled_during_form_parse_cleans_up(
        self, env: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _install(monkeypatch, FakeGemini())
        started = asyncio.Event()
        release = asyncio.Event()

        async def receive() -> dict[str, Any]:
            started.set()
            await release.wait()
            return {"type": "http.request", "body": b"", "more_body": False}

        request = _chunked_request(receive)
        task = asyncio.create_task(avatar_generate.post_avatar_generate(request))
        await started.wait()
        assert PERSONA in avatar_generate._active_jobs
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert avatar_generate._active_jobs == {}
        assert avatar_generate._jobs == {}

    def test_rejects_too_small_image(self, env: SimpleNamespace, monkeypatch: pytest.MonkeyPatch) -> None:
        fake = _install(monkeypatch, FakeGemini())
        small = Image.new("RGB", (128, 128), (255, 255, 255))
        with _client() as client:
            resp = client.post(
                f"/api/chat/{PERSONA}/avatar/generate",
                files={"file": ("small.png", _png(small), "image/png")},
            )
        assert resp.status_code == 400
        assert fake.calls == 0


class TestFailures:
    def test_gemini_500_three_times_fails_and_hides_secret(
        self, env: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        secret = "DUMMY_SECRET_TOKEN_9f3c"
        fake = _install(monkeypatch, FakeGemini(always_status=500, secret_body=f"boom {secret}"))
        with _client() as client:
            job_id = _start(client, PERSONA)
            result = _wait(client, PERSONA, job_id)
        assert result["status"] == "failed"
        assert result["error"] == "gemini status 500"
        assert secret not in json.dumps(result)
        assert fake.calls == 3
        assert avatar_generate._active_jobs == {}

    def test_transparent_face_base_fails(self, env: SimpleNamespace, monkeypatch: pytest.MonkeyPatch) -> None:
        layers = _layer_pngs()
        layers["face_base"] = _transparent_png()
        _install(monkeypatch, FakeGemini(layers=layers))
        with _client() as client:
            job_id = _start(client, PERSONA)
            result = _wait(client, PERSONA, job_id)
        assert result["status"] == "failed"
        assert "face_base" in (result["error"] or "")

    def test_small_shift_is_corrected(self, env: SimpleNamespace, monkeypatch: pytest.MonkeyPatch) -> None:
        layers = _layer_pngs({"body": (6, 0), "eyes_open": (6, 0), "eyes_closed": (6, 0)})
        _install(monkeypatch, FakeGemini(layers=layers))
        with _client() as client:
            _run(client)
        rig = _rig(env.data_root)
        by_id = {p["id"]: p for p in rig["parts"]}
        assert by_id["body_inner"]["bounds"] == {"x": 154, "y": 358, "w": 205, "h": 385}
        assert abs(rig["eyeRCenter"][0] - 200.0) < 0.5
        assert abs(rig["eyeRCenter"][1] - 235.0) < 0.5

    def test_large_shift_fails(self, env: SimpleNamespace, monkeypatch: pytest.MonkeyPatch) -> None:
        layers = _layer_pngs({"body": (20, 0)})
        _install(monkeypatch, FakeGemini(layers=layers))
        with _client() as client:
            job_id = _start(client, PERSONA)
            result = _wait(client, PERSONA, job_id)
        assert result["status"] == "failed"
        assert result["error"] == "layer misaligned: body"

    async def test_run_job_cancel_marks_failed_and_releases(
        self, env: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        started = asyncio.Event()

        async def slow_generate_pack(job: Any, prepared: Any, deadline: float) -> Any:
            started.set()
            await asyncio.Event().wait()

        monkeypatch.setattr(avatar_generate, "_generate_pack", slow_generate_pack)
        job_id = avatar_generate._reserve_job(PERSONA)
        assert job_id is not None
        job = avatar_generate._jobs[job_id]
        job["status"] = "running"
        task = asyncio.create_task(avatar_generate._run_job(job, _input_image(), time.monotonic() + 600))
        job["task"] = task
        await started.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert job["status"] == "failed"
        assert job["error"] == "generation cancelled"
        assert PERSONA not in avatar_generate._active_jobs
        finished_at = job["finished_at"]
        assert finished_at is not None
        avatar_generate._purge_jobs(finished_at + avatar_generate.JOB_TTL_SECONDS + 1)
        assert job_id not in avatar_generate._jobs

    async def test_deadline_expired_skips_write_pack(
        self, env: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        writes: list[Any] = []

        async def fast_generate_pack(job: Any, prepared: Any, deadline: float) -> Any:
            return job["job_id"][:8], {"body_inner": b"x"}, {"parts": []}

        def fake_write_pack(*args: Any, **kwargs: Any) -> None:
            writes.append(args)

        monkeypatch.setattr(avatar_generate, "_generate_pack", fast_generate_pack)
        monkeypatch.setattr(avatar_generate, "_write_pack", fake_write_pack)
        job_id = avatar_generate._reserve_job(PERSONA)
        assert job_id is not None
        job = avatar_generate._jobs[job_id]
        job["status"] = "running"
        await avatar_generate._run_job(job, _input_image(), time.monotonic() - 1)
        assert job["status"] == "failed"
        assert job["error"] == "generation timed out"
        assert writes == []
        assert PERSONA not in avatar_generate._active_jobs


class TestPackRotation:
    def test_keeps_previous_generation_and_serves_old_parts(
        self, env: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _install(monkeypatch, FakeGemini())
        avatar = _avatar_dir(env.data_root)
        with _client() as client:
            job1, _ = _run(client)
            rig1 = _rig(env.data_root)
            old_refs = [part["src"] for part in rig1["parts"]]
            job2, _ = _run(client)
            rig2 = _rig(env.data_root)
            assert rig2["parts"][0]["src"] != old_refs[0]
            for rel in old_refs:
                assert (avatar / rel).is_file()
            assert (avatar / rig2["parts"][0]["src"]).is_file()
            # 前世代 manifest が参照するパーツは置換後も配信できる
            resp = client.get(f"/api/chat/{PERSONA}/avatar/files/{old_refs[0]}")
            assert resp.status_code == 200

            job3, _ = _run(client)
            for rel in old_refs:
                assert not (avatar / rel).exists()
            for part in rig2["parts"]:
                assert (avatar / part["src"]).is_file()
            for part in _rig(env.data_root)["parts"]:
                assert (avatar / part["src"]).is_file()
        assert len({job1[:8], job2[:8], job3[:8]}) == 3


class TestJobGc:
    def test_purge_expired_and_over_limit(self, monkeypatch: pytest.MonkeyPatch) -> None:
        jobs: dict[str, dict[str, Any]] = {}
        monkeypatch.setattr(avatar_generate, "_jobs", jobs)
        now = 1000.0
        jobs["expired"] = {"status": "done", "finished_at": now - avatar_generate.JOB_TTL_SECONDS - 1}
        jobs["fresh"] = {"status": "done", "finished_at": now - 1}
        jobs["running"] = {"status": "running", "finished_at": None}
        avatar_generate._purge_jobs(now)
        assert set(jobs) == {"fresh", "running"}

        jobs.clear()
        for i in range(avatar_generate.JOB_MAX + 2):
            jobs[f"j{i:03d}"] = {"status": "done", "finished_at": now - 100 + i}
        jobs["live"] = {"status": "running", "finished_at": None}
        avatar_generate._purge_jobs(now)
        assert "j000" not in jobs
        assert "j001" not in jobs
        assert "j002" not in jobs
        assert "j003" in jobs
        assert "live" in jobs
        assert len(jobs) == avatar_generate.JOB_MAX
