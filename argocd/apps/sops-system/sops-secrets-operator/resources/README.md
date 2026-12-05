# resources/

Cluster-scoped network policy for the sops-system namespace.

- `global-network-policy.yaml` — Calico `GlobalNetworkPolicy` (the operator only needs intra-cluster API access).

Deployment: auto-reconciled via `apps-resources` ApplicationSet (`.argocd-managed` marker present).
