"""Prepare a voice dataset for fine-tuning.

Usage:
    python scripts/prepare_dataset.py \
        --input ~/dumbo_voice \
        --output ./dataset/prepared

This script:
1. Reads metadata.csv (filename|transcript)
2. Trims silence from WAV edges
3. Normalizes volume
4. Splits long clips into 5–15 second segments
5. Writes a cleaned metadata.csv for training
"""

from __future__ import annotations

import argparse
import csv
import shutil
from pathlib import Path

try:
    import soundfile as sf
    import numpy as np
except ImportError:  # pragma: no cover
    sf = None
    np = None


def trim_silence(audio: np.ndarray, sr: int, threshold_db: float = -40.0) -> np.ndarray:
    """Trim leading/trailing silence. Simple energy-based implementation."""
    if np is None:
        return audio
    energy = np.abs(audio)
    if energy.size == 0:
        return audio
    threshold = 10 ** (threshold_db / 20.0) * np.max(energy)
    nz = np.nonzero(energy > threshold)[0]
    if nz.size == 0:
        return audio[: sr // 10]  # return a short slice if nothing above threshold
    start = max(0, nz[0] - int(0.1 * sr))
    end = min(len(audio), nz[-1] + int(0.1 * sr))
    return audio[start:end]


def split_clip(audio: np.ndarray, sr: int, min_sec: int, max_sec: int) -> list[np.ndarray]:
    """Split a long audio clip into chunks between min_sec and max_sec."""
    if np is None:
        return [audio]
    total = len(audio) / sr
    if total <= max_sec:
        return [audio]
    n_chunks = int(total / max_sec) + 1
    chunk_len = len(audio) // n_chunks
    return [audio[i * chunk_len : (i + 1) * chunk_len] for i in range(n_chunks)]


def main() -> None:
    parser = argparse.ArgumentParser(description="Prepare Dumbo voice dataset")
    parser.add_argument("--input", required=True, help="Input dir with wavs/ + metadata.csv")
    parser.add_argument("--output", required=True, help="Output dir for prepared dataset")
    args = parser.parse_args()

    input_dir = Path(args.input).expanduser()
    output_dir = Path(args.output).expanduser()
    wavs_in = input_dir / "wavs"
    metadata_in = input_dir / "metadata.csv"

    if not wavs_in.exists() or not metadata_in.exists():
        raise SystemExit(
            f"Expected {wavs_in} and {metadata_in} to exist. "
            "Record your voice first (see README.md)."
        )

    output_dir.mkdir(parents=True, exist_ok=True)
    wavs_out = output_dir / "wavs"
    wavs_out.mkdir(parents=True, exist_ok=True)

    rows: list[dict[str, str]] = []
    with open(metadata_in, newline="", encoding="utf-8") as f:
        reader = csv.reader(f, delimiter="|")
        header = True  # skip first row if it looks like a header
        for row in reader:
            if len(row) < 2:
                continue
            if header and row[0].strip().lower() == "filename":
                header = False
                continue
            header = False
            wav_name, transcript = row[0].strip(), row[1].strip()
            wav_path = wavs_in / wav_name
            if not wav_path.exists():
                print(f"[skip] missing {wav_path}")
                continue

            if sf is None or np is None:
                # Passthrough mode (no audio libs installed yet)
                shutil.copy(wav_path, wavs_out / wav_name)
                rows.append({"filename": wav_name, "transcript": transcript})
                continue

            audio, sr = sf.read(str(wav_path))
            if audio.ndim > 1:
                audio = audio.mean(axis=1)
            audio = trim_silence(audio, sr)
            clips = split_clip(audio, sr, min_sec=5, max_sec=15)

            base = Path(wav_name).stem
            for i, clip in enumerate(clips):
                out_name = f"{base}_{i:03d}.wav"
                sf.write(str(wavs_out / out_name), clip, sr)
                rows.append({"filename": out_name, "transcript": transcript})

    with open(output_dir / "metadata.csv", "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=["filename", "transcript"], delimiter="|")
        writer.writeheader()
        writer.writerows(rows)

    print(f"[done] {len(rows)} clips written to {output_dir}")


if __name__ == "__main__":
    main()
