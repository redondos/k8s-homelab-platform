# resources/

Cluster-scoped network policy for the ethereum namespace.

- `global-network-policy.yaml` — Calico `GlobalNetworkPolicy` scoping reth + lighthouse egress (consensus/exec p2p, denylist private ranges).

Deployment: auto-reconciled via `apps-resources` ApplicationSet (`.argocd-managed` marker present).
