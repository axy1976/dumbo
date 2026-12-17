# Raw Voice Dataset

This directory holds your voice recordings before processing.

## Current contents

| File | Duration | Source |
|------|----------|--------|
| `wavs/0001_reference.wav` | ~15.8s | Voicemaker.in (attached file) |

⚠️ **Warning:** 15.8 seconds is not enough to train a custom voice model. This can serve as a *reference sample* for zero-shot voice cloning, but for a proper fine-tuned voice you need 30–60 minutes of clean, varied speech.

To add your own recordings:
1. Place WAV files (16-bit PCM, mono, 22050 Hz or 44100 Hz) in `wavs/`
2. Add entries to `metadata.csv` as `filename|transcript`
3. Run: `python scripts/prepare_dataset.py --input dataset/raw --output dataset/prepared`
