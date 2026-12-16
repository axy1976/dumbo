"""Export fine-tuned TTS model to ONNX for cross-device shipping (stub).

Usage:
    python scripts/export_onnx.py \
        --model ./models/dumbo-voice \
        --output ./models/dumbo-voice.onnx
"""

from __future__ import annotations

import argparse
from pathlib import Path


def main() -> None:
    parser = argparse.ArgumentParser(description="Export Dumbo voice to ONNX")
    parser.add_argument("--model", required=True, help="Fine-tuned model dir")
    parser.add_argument("--output", required=True, help="Output ONNX path")
    parser.add_argument("--quantize", action="store_true", help="Apply int8 quantization")
    args = parser.parse_args()

    model_dir = Path(args.model).expanduser()
    output = Path(args.output).expanduser()

    if not model_dir.exists():
        raise SystemExit(f"Model not found: {model_dir}. Run train_xtts.py first.")

    output.parent.mkdir(parents=True, exist_ok=True)

    print(f"[stub] Would export {model_dir} -> {output}")
    print(f"[stub] Quantize: {args.quantize}")
    print()
    print("Replace this stub with the ONNX export for your chosen TTS backend.")


if __name__ == "__main__":
    main()
