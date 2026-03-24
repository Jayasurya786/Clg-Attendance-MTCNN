# Model Pipeline Standard

This project now uses a single production model pipeline:

- Classifier: `model/face_recognition_model.pkl`
- Label encoder: `model/label_encoder.pkl`
- Metadata/audit: `model/model_metadata.json`

## Source of truth

- Runtime loading is handled in `ml/face_service.py`.
- Training output is produced by `train_model.py`.
- Config defaults are defined in `services/config.py` and can be overridden via `.env`.

## Quality gate on retraining

Each retraining run computes and records:

- accuracy
- macro precision
- sample_count
- class_count
- classes
- timestamp_utc

The new model is accepted only when quality checks pass (threshold + regression drop checks).
If rejected, production model files are not replaced.

## Verification liveness

Face verification includes a simple liveness challenge before final identity match:

- natural motion score across frames
- minimum horizontal face shift challenge

This helps reduce spoofing from static photos/screens.

## Notes

- Legacy artifacts (`.keras`, `.h5`, `.npy`, `labels.txt`) are deprecated and removed from active runtime.
- If legacy root-level `.pkl` artifacts exist, runtime migration copies them into `model/` automatically.
