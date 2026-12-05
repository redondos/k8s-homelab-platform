# resources/

MetalLB pool definitions. The metallb chart installs the controller/speaker; the pools are CRDs that depend on the chart's CRDs being installed first, so they cannot live inside the chart. See `docs/infrastructure/metallb.md`.

- `ipaddresspool-1.yaml` / `l2advertisement-1.yaml` — LAN pool `192.0.2.150-159`.
- `ipaddresspool-8.yaml` / `l2advertisement-8.yaml` — VPN pool `198.51.100.50-99`.

Deployment: auto-reconciled via `apps-resources` ApplicationSet (`.argocd-managed` marker present).
