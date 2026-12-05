# resources/

GPU metrics extras the dcgm-exporter chart can't express:

- `basic-counters-cm.yaml` — `ConfigMap` `dcgm-basic-counters`, a reduced DCGM counter list. **Not mounted**: the chart's DaemonSet runs with `-f /etc/dcgm-exporter/default-counters.csv` from the image (which already has no profiling counters) and never references this ConfigMap. Inert; kept only as a reference list.
- The NVIDIA GPU Operator `ClusterPolicy` lives in `argocd/gpu-operator-resources/device-plugin/resources/clusterpolicy-time-slicing.yaml` (one GitOps owner); it **disables** the operator's own dcgm-exporter, so this app's chart DaemonSet is the only GPU exporter (#1538).

Deployment: auto-reconciled via `apps-resources` ApplicationSet (`.argocd-managed` marker present).
