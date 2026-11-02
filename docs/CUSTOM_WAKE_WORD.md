# Custom wake word

The wake phrase is configuration, not code. This guide uses `<phrase>` for the
spoken phrase and `<model_name>` for the same phrase written with underscores
(for example a phrase "hello computer" becomes `hello_computer`). The file name
`<model_name>.onnx` is what the assistant displays, so choose it carefully.

## 1. Train on Google Colab (about 1.5 to 2.5 hours)

Notebook: <https://colab.research.google.com/github/pafernanr/openwakeword-colab-2026/blob/main/train_wakeword.ipynb>
(a maintained 2026 fork; the original openWakeWord Colab no longer runs as published).

1. Open the link and sign in with a Google account.
2. **File > Save a copy in Drive**, and work in the copy.
3. **Runtime > Change runtime type**: GPU **L4** with **High-RAM** (Colab Pro, about 75 to 90 min),
   or **T4** on the free tier (about 2.5 hours; keep the tab in the foreground or it may disconnect).
   A100 is not faster for this job.
4. In **Cell 0** edit three lines:
   ```python
   TARGET_PHRASE = ['<phrase>']
   MODEL_NAME = '<model_name>'
   LANGUAGE = 'en_US'
   ```
5. Leave every other cell at its defaults for the first attempt.
6. **Runtime > Run all**. Each cell runs a pre-flight check first and stops early with a message if
   something is wrong. Allow pop-ups/multiple downloads for colab.research.google.com when asked.
7. The last cell downloads `<model_name>.onnx` and `<model_name>.tflite`. Keep the `.onnx`;
   the `.tflite` is not used.

## 2. Install and test without changing config

```powershell
copy $HOME\Downloads\<model_name>.onnx models\<model_name>.onnx
.venv\Scripts\python.exe -m scripts.eval_wake_word --model models/<model_name>.onnx
```

The loader checks the file is an openWakeWord classifier (input `[batch, 16, 96]`, one score output)
and refuses anything else with an explanation.

## 3. Acceptance test

`scripts/eval_wake_word.py` runs two phases:

| Phase | What you do | Pass |
|---|---|---|
| Positive | 20 cues, say the phrase once after each at normal distance | at least 18 detections |
| Negative | 5 minutes: 1 min silent, 2 min normal talk, 2 min music/video | 0 false triggers |

Results are appended to `logs/wake_eval.jsonl` (counts and scores only, no audio).
Try other thresholds with `--threshold 0.4` or `--threshold 0.6`.

## 4. Switch over

Only after the test passes, set one line in `.env`:

```
WAKE_WORD_MODEL=models/<model_name>.onnx
```

Until then the pretrained fallback (`WAKE_WORD_FALLBACK_MODEL`, default `hey_jarvis`) stays active.
If the configured file is ever missing, the fallback is used automatically and the self-test warns.

## 5. If accuracy is poor

In order of effort:

1. **Tune the threshold.** Misses: try 0.35 to 0.4. False triggers: try 0.6 to 0.7.
2. **Retrain with more data.** In Cell 6 raise `n_samples` to 5000. For misses raise `target_recall`
   from 0.5 to 0.7; for false triggers raise `max_negative_weight` to 3000; `augmentation_rounds = 2`
   adds noise robustness. Adding pronunciation variants to `TARGET_PHRASE` also helps.
3. **Choose a different phrase.** Three or more syllables with distinct sounds work best; very short
   or common words trigger falsely more often.
4. **Personal verifier model.** openWakeWord can train a small verifier on recordings of your own
   voice to cut false triggers. This requires saving voice recordings, which the project currently
   forbids, so it needs an explicit decision first.
5. **Picovoice Porcupine.** A commercial engine with a web console that builds a custom phrase in
   seconds and is usually more accurate. It needs a Picovoice account and AccessKey, its free tier is
   for personal use, and the AccessKey is validated online, which conflicts with the fully offline
   goal. Check their current terms before choosing it.
