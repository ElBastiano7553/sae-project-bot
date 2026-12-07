"""Télécharge une fois le modèle de transcription dans voice-engine/models (Hugging Face, accès réseau annoncé).

Ensuite, le moteur fonctionne hors ligne (HF_HUB_OFFLINE=1). Usage : python download_model.py [small]
"""

from __future__ import annotations

import sys
from pathlib import Path

from faster_whisper.utils import download_model

MODELS_DIR = Path(__file__).resolve().parent.parent / "models"

if __name__ == "__main__":
    name = sys.argv[1] if len(sys.argv) > 1 else "small"
    path = download_model(name, cache_dir=str(MODELS_DIR))
    print(f"Modèle {name} prêt : {path}")
