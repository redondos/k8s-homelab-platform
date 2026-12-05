# resources/

Cluster-scoped network policy for the cnpg-system namespace.

- `global-network-policy.yaml` — Calico `GlobalNetworkPolicy` for the CloudNativePG operator (intra-cluster API + webhook traffic; backup egress to MinIO).

Deployment: auto-reconciled via `apps-resources` ApplicationSet (`.argocd-managed` marker present).
