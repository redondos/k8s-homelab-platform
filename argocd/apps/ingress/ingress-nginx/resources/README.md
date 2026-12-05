# resources/

- `namespace.yaml` — creates the `ingress` namespace. The ingress-nginx chart does not create its own namespace and `app.yaml`'s `CreateNamespace=true` annotation does not run early enough for the resources sync wave.

Deployment: auto-reconciled via `apps-resources` ApplicationSet (`.argocd-managed` marker present).
