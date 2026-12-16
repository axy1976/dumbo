# Dumbo Voice — Custom Voice Pipeline

Train once, speak everywhere. Dumbo clones **your** voice so it sounds like you,
not a generic assistant. All training happens locally on your machine.

## Step 1: Record Your Voice (do this now)

You need **30–60 minutes** of clean speech. Use any mic (phone headset, USB mic,
MacBook built-in — just stay consistent).

### Recording specs

| Item | Spec |
|------|------|
| Format | WAV, 16-bit PCM, mono |
| Sample rate | 22.05 kHz or 44.1 kHz |
| Total duration | 30–60 minutes (target 45 min) |
| Environment | Quiet room, no music, no background speech |
| Style | Natural conversation — read aloud, tell stories, explain things |
| Emotional range | Include calm, cheerful, serious, and curious tones |

### Folder layout

```
~/dumbo_voice/
├── wavs/
│   ├── 0001.wav
│   ├── 0002.wav
│   └── 000N.wav
└── metadata.csv
```

### metadata.csv

Two columns: `filename|transcript`. Example:

```
0001.wav,hello dumbo can you remind me to call mom tomorrow
0002.wav,i like working in the morning with coffee
0003.wav,please summarize my notes from the meeting
```

### Tips

- Record in short sessions (10–15 min) so your voice stays consistent.
- Leave ~0.5s of silence at the start and end of each clip.
- Don't whisper or shout — speak at your normal volume.
- If you make a mistake, re-record that clip; don't edit out mistakes.

---

## Step 2: Prepare the Dataset (after you have recordings)

```bash
cd packages/voice
python scripts/prepare_dataset.py \
  --input ~/dumbo_voice \
  --output ./dataset/prepared
```

This trims silence, normalizes volume, splits long files into 5–15 second clips,
and validates the metadata.

---

## Step 3: Fine-Tune TTS (after preparation)

```bash
python scripts/train_xtts.py \
  --dataset ./dataset/prepared \
  --output ./models/dumbo-voice \
  --epochs 1000
```

Supported backends: **XTTS v2** (multilingual, high quality) or **Piper**
(faster, smaller, CPU-friendly). Default is Piper for lightweight deployment.

Output: a fine-tuned model (~50–150 MB) plus a speaker reference wav.

---

## Step 4: Export to ONNX (for app bundling)

```bash
python scripts/export_onnx.py \
  --model ./models/dumbo-voice \
  --output ./models/dumbo-voice.onnx
```

ONNX lets the TTS run on macOS, Windows, and iPhone without installing PyTorch.

---

## Step 5: Bundle with Dumbo Apps

Copy `dumbo-voice.onnx` + `speaker.wav` into each app:

- `apps/desktop/src-tauri/resources/voice/`
- `apps/mobile/assets/voice/`

Dumbo Core reads `DUMBO_TTS_MODEL_PATH` to locate it at runtime.

---

## Pipeline Scripts (ready to use once you have recordings)

| Script | Purpose |
|--------|---------|
| `scripts/prepare_dataset.py` | Clean, trim, split, validate recordings |
| `scripts/train_xtts.py` | Fine-tune XTTS/Piper on your voice |
| `scripts/export_onnx.py` | Export to ONNX for cross-device shipping |

No training runs until you execute these scripts with your own dataset.

---

## Privacy

Your voice recordings and fine-tuned model **never leave your machine** unless
you explicitly choose to sync them through Dumbo's encrypted cloud sync.
