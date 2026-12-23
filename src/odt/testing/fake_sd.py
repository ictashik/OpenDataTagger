"""A fake ``sd_server`` for tests (DESIGN §22): the wire format of
``sd_server/app.py``, no model and no GPU. Tests never call a real one.

It is a :class:`~odt.testing.fake_server.FakeServer`, so the request log, the
loopback helpers and these switches work as they do there: ``fail_nth``,
``fail_status``, ``failure_message``, ``invalid_nth`` (a reply with no image),
``delay_s`` and ``completion_delay_s`` (generations only). Its own:

- ``model_ids`` (downloaded), ``lora_ids`` (downloaded LoRAs),
  ``offered_loras`` (in the server's list, not downloaded);
- ``POST /download`` and ``GET /download/status``: a download takes
  ``download_seconds`` and then the repository is in ``model_ids`` or
  ``lora_ids``. ``download_error`` ends it with that message;
  ``reject_downloads`` answers 422 repeating the request, token and all, as a
  validation error would. ``downloads`` holds each request body;
- ``capability``, ``/status`` (``status_log``) and ``/metrics``: made up;
- ``generate_delay_s``: how long a generation takes. ``POST /cancel`` ends the
  ones running then, which answer 500 "Cancelled" as the real server does;
  ``generating`` counts them, ``cancels`` counts the calls;
- ``fail_next``: that many generations fail with ``fail_status``, then all
  succeed again;
- ``bad_image``: the reply's images are not PNG files.

``generations`` holds the body of every ``/generate`` answered, in order. The
pictures are made up from the prompt and the seed: the same pair gives the same
picture. Run one with ``python -m odt.testing.fake_sd --port N``.
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import contextlib
import hashlib
import io
import json
import threading
import time
import uuid
from contextvars import ContextVar
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs

from PIL import Image, ImageDraw

from odt.testing.fake_server import ASGIReceive, ASGISend, FakeServer, _json_response, serve

MODEL = "fake/pictures"
LORA = "fake/style-lora"
SCHEDULERS = (("default", "Default (as shipped)"), ("euler", "Euler"), ("ddim", "DDIM"))

#: Set for the request whose generation was cancelled while it ran.
_CANCELLED: ContextVar[bool] = ContextVar("fake_sd_cancelled", default=False)
#: The query string of the request being answered.
_QUERY: ContextVar[bytes] = ContextVar("fake_sd_query", default=b"")
#: What a download is said to weigh.
DOWNLOAD_BYTES = 2_000_000_000


class FakeSdServer(FakeServer):
    """``sd_server``'s HTTP API with made-up pictures."""

    def __init__(self, *, log_path: Path | str | None = None) -> None:
        super().__init__("ollama", log_path=log_path)
        self.model_ids: list[str] = [MODEL]
        self.lora_ids: list[str] = [LORA]
        self.generate_delay_s: float = 0.0
        self.fail_next: int = 0
        self.bad_image: bool = False
        self.generations: list[dict[str, Any]] = []
        self.generating: int = 0
        self.cancels: int = 0
        self._running: set[asyncio.Event] = set()
        self.offered_loras: list[str] = []
        self.download_seconds: float = 0.0
        self.download_error: str | None = None
        self.reject_downloads: bool = False
        self.downloads: list[dict[str, Any]] = []
        self._jobs: dict[str, tuple[str, str, float]] = {}
        self.loaded_model: str | None = None
        self.status_log: list[str] = []
        self.capability: dict[str, Any] = {
            "backend": "cuda",
            "device_name": "Fake GPU",
            "vram_total_mb": 8192,
            "vram_free_mb": 6144,
            "ram_mb": 32768,
            "torch": "0.0-fake",
            "diffusers": "0.0-fake",
            "warning": "",
        }

    async def __call__(self, scope: dict[str, Any], receive: ASGIReceive, send: ASGISend) -> None:
        _QUERY.set(scope.get("query_string", b""))
        generation = scope.get("method") == "POST" and scope.get("path") == "/generate"
        if generation and self.generate_delay_s > 0:
            stopped = asyncio.Event()
            self._running.add(stopped)
            self.generating += 1
            try:
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(stopped.wait(), self.generate_delay_s)
            finally:
                self._running.discard(stopped)
                self.generating -= 1
            _CANCELLED.set(stopped.is_set())
        await super().__call__(scope, receive, send)

    @property
    def _completion_path(self) -> str:
        return "/generate"

    def _failure_body(self) -> dict[str, Any]:
        return {"detail": self.failure_message}

    def _respond(
        self, method: str, path: str, body: bytes, headers: dict[str, str], *, invalid: bool
    ) -> tuple[int, list[tuple[str, str]], bytes]:
        self._finish_downloads()
        match method, path:
            case "GET", "/health":
                return _json_response(200, {"status": "ok", "loaded_model": self.loaded_model})
            case "GET", "/models":
                return _json_response(200, self._models())
            case "GET", "/loras":
                listed = [{"id": i, "label": i, "downloaded": True} for i in self.lora_ids]
                listed += [
                    {"id": i, "label": i, "downloaded": False, "size_bytes": 13_000_000}
                    for i in self.offered_loras
                    if i not in self.lora_ids
                ]
                return _json_response(200, {"loras": listed})
            case "POST", "/download":
                return self._download(body)
            case "GET", "/download/status":
                job = parse_qs(_QUERY.get().decode("latin-1")).get("job_id", [""])[0]
                return _json_response(200, self._download_status(job))
            case "GET", "/status":
                return _json_response(200, self._activity())
            case "GET", "/metrics":
                return _json_response(200, self._metrics())
            case "GET", "/capability":
                return _json_response(200, self.capability)
            case "GET", "/schedulers":
                listed = [{"key": key, "label": label} for key, label in SCHEDULERS]
                return _json_response(200, {"schedulers": listed})
            case "POST", "/cancel":
                self.cancels += 1
                for stopped in self._running:
                    stopped.set()
                return _json_response(200, {"cancelled": True})
            case "POST", "/generate":
                return self._generate(body, invalid=invalid)
        return _json_response(404, {"detail": "Not Found"})

    def _models(self) -> dict[str, Any]:
        def entry(model_id: str, downloaded: bool) -> dict[str, Any]:
            return {
                "id": model_id,
                "label": model_id,
                "downloaded": downloaded,
                "runnable": True,
                "default_width": 512,
                "default_height": 512,
                "default_steps": 30,
                "default_guidance": 7.5,
            }

        # As the real one does: a downloaded LoRA is in the model cache too.
        listed = [entry(i, True) for i in [*self.model_ids, *self.lora_ids]]
        listed.append(entry("fake/not-downloaded", False))
        return {"capability": self.capability, "models": listed}

    def _download(self, body: bytes) -> tuple[int, list[tuple[str, str]], bytes]:
        try:
            request: Any = json.loads(body)
            model = str(request["model_id"])
        except (ValueError, TypeError, KeyError):
            return _json_response(422, {"detail": "not a download request"})
        self.downloads.append(request)
        if self.reject_downloads:
            return _json_response(422, {"detail": [{"msg": "refused", "input": request}]})
        job = uuid.uuid4().hex
        kind = "lora" if request.get("kind") == "lora" else "model"
        self._jobs[job] = (model, kind, time.monotonic())
        return _json_response(200, {"job_id": job})

    def _part_done(self, started: float) -> float:
        if self.download_seconds <= 0:
            return 1.0
        return min(1.0, (time.monotonic() - started) / self.download_seconds)

    def _finish_downloads(self) -> None:
        for model, kind, started in self._jobs.values():
            if self.download_error is None and self._part_done(started) >= 1:
                into = self.lora_ids if kind == "lora" else self.model_ids
                if model not in into:
                    into.append(model)

    def _download_status(self, job: str) -> dict[str, Any]:
        if job not in self._jobs:
            return {"state": "unknown", "message": "No such job."}
        model, kind, started = self._jobs[job]
        part = self._part_done(started)
        said: dict[str, Any] = {"model_id": model, "kind": kind}
        if part < 1:
            speed = DOWNLOAD_BYTES / self.download_seconds
            return said | {
                "state": "downloading",
                "message": "Downloading model files…",
                "progress": int(100 * part),
                "bytes_done": int(DOWNLOAD_BYTES * part),
                "bytes_total": DOWNLOAD_BYTES,
                "speed_bps": speed,
                "eta_seconds": int(DOWNLOAD_BYTES * (1 - part) / speed),
            }
        if self.download_error is not None:
            return said | {"state": "error", "message": self.download_error}
        return said | {"state": "complete", "message": "Download complete.", "progress": 100}

    def _activity(self) -> dict[str, Any]:
        busy = self.generating > 0
        return {
            "state": "generating" if busy else "idle",
            "detail": "Step 1/30" if busy else "",
            "since": time.time(),
            "logs": [{"ts": time.time(), "line": line} for line in self.status_log],
        }

    def _metrics(self) -> dict[str, Any]:
        return {
            "cpu_percent": 12.5,
            "ram_used_mb": 8192,
            "ram_total_mb": 32768,
            "ram_percent": 25.0,
            "gpu": {
                "backend": "cuda",
                "device_name": "Fake GPU",
                "utilization_percent": 97 if self.generating else 0,
                "vram_used_mb": 2048,
                "vram_total_mb": 8192,
                "temperature_c": 51,
            },
        }

    def _generate(
        self, body: bytes, *, invalid: bool
    ) -> tuple[int, list[tuple[str, str]], bytes]:
        try:
            request: Any = json.loads(body)
            model, prompt = str(request["model_id"]), str(request["prompt"])
            width, height = int(request.get("width", 512)), int(request.get("height", 512))
            count, seed = int(request.get("num_images", 1)), int(request.get("seed", -1))
        except (ValueError, TypeError, KeyError):
            return _json_response(422, {"detail": "not a generation request"})
        self.generations.append(request)
        if not model or not prompt:
            return _json_response(400, {"detail": "model_id and prompt are required"})
        if self.fail_next > 0:
            self.fail_next -= 1
            return _json_response(self.fail_status, self._failure_body())
        if _CANCELLED.get():
            return _json_response(500, {"detail": "Cancelled"})
        if model not in self.model_ids:
            return _json_response(500, {"detail": f"{model} is not downloaded"})
        if seed < 0:
            seed = int.from_bytes(hashlib.sha256(prompt.encode("utf-8", "replace")).digest()[:4])
        images = [] if invalid else [picture(prompt, seed, n, width, height) for n in range(count)]
        if self.bad_image:
            images = [b"this is not a picture" for _ in images]
        encoded = [base64.b64encode(data).decode("ascii") for data in images]
        return _json_response(200, {"images": encoded, "seed_used": seed, "elapsed_sec": 0.01})


def picture(prompt: str, seed: int, index: int, width: int, height: int) -> bytes:
    """A made-up PNG: coloured shapes that depend only on the arguments."""
    seen = hashlib.sha256(f"{prompt}\0{seed}\0{index}".encode("utf-8", "replace")).digest()
    image = Image.new("RGB", (width, height), (seen[0], seen[1], seen[2]))
    draw = ImageDraw.Draw(image)
    for shape in range(3):
        at = seen[3 + 4 * shape : 7 + 4 * shape]
        left, top = at[0] * width // 320, at[1] * height // 320
        right = left + (at[2] + 32) * width // 400
        bottom = top + (at[3] + 32) * height // 400
        colour = seen[16 + 3 * shape : 19 + 3 * shape]
        draw.ellipse((left, top, right, bottom), fill=(colour[0], colour[1], colour[2]))
    out = io.BytesIO()
    image.save(out, "PNG")
    return out.getvalue()


def main(argv: list[str] | None = None) -> int:
    """Serve on loopback and print the base URL on the first stdout line."""
    parser = argparse.ArgumentParser(
        prog="python -m odt.testing.fake_sd",
        description="Fake sd_server for tests (DESIGN §22). Loopback only.",
    )
    parser.add_argument("--port", type=int, default=0, help="port on 127.0.0.1 (0: any free one)")
    parser.add_argument("--model", action="append", help="model id served; repeatable")
    parser.add_argument("--delay", type=float, default=0.0, help="seconds each generation takes")
    parser.add_argument("--download-seconds", type=float, default=0.0, help="how long one takes")
    parser.add_argument("--offer-lora", action="append", help="a LoRA not downloaded yet")
    parser.add_argument("--fail-nth", type=int, help="fail every Nth generation")
    parser.add_argument("--log-file", help="append the request log here")
    args = parser.parse_args(argv)
    server = FakeSdServer(log_path=args.log_file)
    if args.model:
        server.model_ids = list(args.model)
    server.generate_delay_s = args.delay
    server.download_seconds = args.download_seconds
    server.offered_loras = list(args.offer_lora or ())
    server.fail_nth = args.fail_nth
    server.fail_completions_only = True
    with serve(server, port=args.port) as base_url:
        print(base_url, flush=True)
        with contextlib.suppress(KeyboardInterrupt):
            threading.Event().wait()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
