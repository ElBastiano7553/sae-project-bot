"""Service de transcription du moteur vocal de Samae (faster-whisper), lancé par le moteur lui-même.

Écoute seulement sur 127.0.0.1. Chaque requête porte le jeton partagé (en-tête `X-STT-Token`, tiré au
hasard par le moteur à chaque démarrage). L'audio arrive en PCM16 little-endian, 16 kHz, mono, et n'est
jamais écrit sur le disque.

Variables (posées par le moteur) :
  STT_HOST (127.0.0.1)  STT_PORT (8765)  STT_SHARED_TOKEN (obligatoire)
  WHISPER_MODEL (small)  WHISPER_DEVICE (auto|cuda|cpu)  WHISPER_COMPUTE_TYPE (float16, carte graphique)
  WHISPER_LANGUAGES (fr,en)  WHISPER_CPU_THREADS (0 = tous les cœurs sauf un)  ENGINE_MODELS_DIR (../models)
"""

from __future__ import annotations

import hmac
import logging
import os
import re
import sys
import threading
import time
from pathlib import Path

from cuda_setup import register_cuda_dlls

register_cuda_dlls()

import ctranslate2  # noqa: E402
import numpy as np  # noqa: E402
import uvicorn  # noqa: E402
from fastapi import FastAPI, Header, HTTPException, Query, Request  # noqa: E402
from faster_whisper import WhisperModel  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
HOST = os.environ.get("STT_HOST", "127.0.0.1")
PORT = int(os.environ.get("STT_PORT", "8765"))
TOKEN = os.environ.get("STT_SHARED_TOKEN", "")
MODEL_NAME = os.environ.get("WHISPER_MODEL", "small")
DEVICE_PREF = os.environ.get("WHISPER_DEVICE", "auto").lower()
COMPUTE_PREF = os.environ.get("WHISPER_COMPUTE_TYPE", "float16")
LANGUAGES = [l.strip() for l in os.environ.get("WHISPER_LANGUAGES", "fr,en").split(",") if l.strip()]
MODELS_DIR = Path(os.environ.get("ENGINE_MODELS_DIR", ROOT / "models"))
CPU_THREADS = int(os.environ.get("WHISPER_CPU_THREADS", "0") or 0) or max(1, (os.cpu_count() or 2) - 1)

SAMPLE_RATE = 16000
MAX_SECONDS = 120  # a single request never exceeds this (the bot cuts at 30 s)

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s stt: %(message)s",
                    stream=sys.stdout)
log = logging.getLogger("stt")

# Typical Whisper hallucinations on silence/noise (FR + EN). Matched on the whole segment.
HALLUCINATIONS = re.compile(
    r"^\s*(sous-titr(age|es) (réalisés? )?(par|st').*|merci d'avoir regardé.*|"
    r"thanks? (you )?for watching.*|subtitles by .*|amara\.org.*|"
    r"\.+|…|merci\.?|thank you\.?)\s*$",
    re.IGNORECASE,
)


def _load_model() -> tuple[WhisperModel, str, str]:
    cuda = ctranslate2.get_cuda_device_count() > 0
    device = DEVICE_PREF if DEVICE_PREF in ("cuda", "cpu") else ("cuda" if cuda else "cpu")
    compute = COMPUTE_PREF if device == "cuda" else "int8"
    try:
        model = WhisperModel(MODEL_NAME, device=device, compute_type=compute,
                             download_root=str(MODELS_DIR), cpu_threads=CPU_THREADS)
    except Exception:  # CUDA failure → CPU fallback
        if device != "cuda":
            raise
        log.exception("CUDA load failed, falling back to CPU int8")
        device, compute = "cpu", "int8"
        model = WhisperModel(MODEL_NAME, device=device, compute_type=compute,
                             download_root=str(MODELS_DIR), cpu_threads=CPU_THREADS)
    return model, device, compute


if not TOKEN:
    log.error("STT_SHARED_TOKEN is empty — refusing to start")
    sys.exit(2)

t0 = time.perf_counter()
MODEL, DEVICE, COMPUTE = _load_model()
log.info("model %s ready on %s/%s in %.1fs", MODEL_NAME, DEVICE, COMPUTE, time.perf_counter() - t0)

GPU_LOCK = threading.Lock()  # une transcription à la fois (un seul calcul en parallèle)
# Recherche en faisceau : 5 sur carte graphique ; 1 sur processeur (mesuré sur le VPS : 3,7 fois le temps réel
# avec « small », ce qui suit une réunion en direct).
BEAM_SIZE = 5 if DEVICE == "cuda" else 1
app = FastAPI(title="cma-stt", docs_url=None, redoc_url=None, openapi_url=None)


def _check_token(token: str | None) -> None:
    if not token or not hmac.compare_digest(token, TOKEN):
        raise HTTPException(status_code=401, detail="invalid token")


@app.get("/health")
def health(x_stt_token: str | None = Header(default=None)) -> dict:
    _check_token(x_stt_token)
    return {"ok": True, "model": MODEL_NAME, "device": DEVICE, "compute_type": COMPUTE,
            "languages": LANGUAGES, "busy": GPU_LOCK.locked()}


@app.post("/transcribe")
async def transcribe(
    request: Request,
    x_stt_token: str | None = Header(default=None),
    hint: str = Query(default="", max_length=1500, description="glossary / names for initial_prompt"),
    lang: str = Query(default="", max_length=5, description="preferred language when detection is unsure"),
) -> dict:
    _check_token(x_stt_token)
    body = await request.body()
    if len(body) % 2 or len(body) > SAMPLE_RATE * 2 * MAX_SECONDS:
        raise HTTPException(status_code=413, detail="audio must be PCM16 mono 16 kHz, <= 120 s")
    audio = np.frombuffer(body, dtype=np.int16).astype(np.float32) / 32768.0
    # Run the blocking model call in a worker thread (FastAPI threadpool).
    from starlette.concurrency import run_in_threadpool
    return await run_in_threadpool(_transcribe, audio, hint, lang)


def _transcribe(audio: np.ndarray, hint: str, lang_pref: str) -> dict:
    duration = len(audio) / SAMPLE_RATE
    if duration < 0.3:
        return {"duration": duration, "language": None, "language_probability": 0.0, "segments": []}
    opts = dict(beam_size=BEAM_SIZE, vad_filter=True, condition_on_previous_text=False,
                initial_prompt=hint or None)
    with GPU_LOCK:
        t0 = time.perf_counter()
        segments, info = MODEL.transcribe(audio, language=None, **opts)
        language, prob = info.language, info.language_probability
        if LANGUAGES and language not in LANGUAGES:
            # Restrict to allowed languages: best allowed candidate, else caller's preference.
            ranked = [(l, p) for l, p in (info.all_language_probs or []) if l in LANGUAGES]
            language = ranked[0][0] if ranked else (lang_pref if lang_pref in LANGUAGES else LANGUAGES[0])
            prob = ranked[0][1] if ranked else 0.0
            segments, info = MODEL.transcribe(audio, language=language, **opts)
        out = []
        for s in segments:
            text = s.text.strip()
            if not text or HALLUCINATIONS.match(text):
                continue
            if s.no_speech_prob > 0.8 and s.avg_logprob < -1.0:
                continue
            out.append({"start": round(s.start, 2), "end": round(s.end, 2), "text": text,
                        "avg_logprob": round(s.avg_logprob, 3),
                        "no_speech_prob": round(s.no_speech_prob, 3)})
        elapsed = time.perf_counter() - t0
    log.info("transcribed %.1fs audio in %.2fs lang=%s(%.2f) segments=%d",
             duration, elapsed, language, prob, len(out))
    return {"duration": round(duration, 2), "language": language,
            "language_probability": round(prob, 3), "segments": out}


if __name__ == "__main__":
    if HOST not in ("127.0.0.1", "localhost", "::1"):
        log.error("STT_HOST must be a loopback address (got %s)", HOST)
        sys.exit(2)
    uvicorn.run(app, host=HOST, port=PORT, log_level="warning", access_log=False)
