# resources/

One-shot Job that builds the YOLO-NAS ONNX model into Frigate's config PVC. Frigate's chart cannot run arbitrary build jobs against its own volume.

- `build-model-job.yaml` — pytorch container that downloads + exports YOLO-NAS to `/config/models/yolo_nas_s.onnx`. Idempotent (skips if file exists). `ttlSecondsAfterFinished: 300` cleans up after success.

Deployment: manual `kubectl apply -f build-model-job.yaml`. Do **not** add `.argocd-managed` — one-shot Jobs must not re-run on reconcile.
