"""Fine-tune TTS on your voice (stub — run after prepare_dataset.py).

Usage:
    python scripts/train_xtts.py \
        --dataset ./dataset/prepared \
        --output ./models/dumbo-voice \
        --epochs 1000

Supported backends: piper (lightweight, CPU-friendly) | xtts_v2 (higher quality).
"""

from __future__ import annotations

import argparse
from pathlib import Path


def main() -> None:
    parser = argparse.ArgumentParser(description="Fine-tune Dumbo voice TTS")
    parser.add_argument("--dataset", required=True, help="Prepared dataset dir")
    parser.add_argument("--output", required=True, help="Output model dir")
    parser.add_argument("--backend", default="piper", choices=["piper", "xtts_v2"])
    parser.add_argument("--epochs", type=int, default=1000)
    args = parser.parse_args()

    dataset = Path(args.dataset).expanduser()
    output = Path(args.output).expanduser()

    if not dataset.exists():
        raise SystemExit(f"Dataset not found: {dataset}. Run prepare_dataset.py first.")

    output.mkdir(parents=True, exist_ok=True)

    print(f"[stub] Would fine-tune {args.backend} on {dataset}")
    print(f"[stub] Epochs: {args.epochs}")
    print(f"[stub] Output: {output}")
    print()
    print("Install the backend trainer, then replace this stub with real training:")
    print("  Piper:  https://github.com/rhasspy/piper")
    print("  XTTS:   https://github.com/coqui-ai/TTS")


if __name__ == "__main__":
    main()
