# k8s-homelab-platform

This is a curated, sanitized excerpt of my private homelab GitOps repo. The
full repo has 3,169 commits on `main` since August 2025. I copied the files
below from it as they are, with secrets, hostnames, addresses and personal
apps taken out. Nothing here was written for this excerpt except this README.

## The setup

- One bare-metal node: Ryzen 9 9955HX, 64 GB RAM, one NVIDIA RTX A4000.
- MicroK8s as the Kubernetes distribution.
- ArgoCD with four ApplicationSets. They generate about 212 Applications:
  about 78 services, plus a `-resources` app and a `-secrets` app for most of
  them.
- Calico for network policy and Multus for secondary interfaces.
- MetalLB in L2 mode, ingress-nginx, cert-manager.
- CloudNativePG for Postgres, MinIO for S3, NFS from a NAS, OpenEBS LVM for
  local volumes.
- Velero, with offsite copies to Backblaze B2.
- SOPS for secrets in git, decrypted in the cluster by sops-secrets-operator.
- Kyverno, with a test suite for every policy.
- GitHub Actions on in-cluster ARC runners as the gate on every pull request.
- kube-prometheus-stack, Loki, Tempo and Alloy for metrics, logs and traces.
- Ethereum: Reth and Lighthouse. Lighthouse ran as a beacon node on the Hoodi
  testnet from November 2025 to May 2026. It was a beacon node only and held
  no keys.
- Bitcoin Core as a mainnet full node for 215 days. I scaled it to zero in
  October 2026 to free memory.

## Post-mortems

My rule is that every incident gets a written post-mortem in the same session
as the fix. That includes near misses and my own mistakes. The repo has 120 of
them. Eight are included here. I kept the wrong theories and the commands I
got wrong, because those are the parts worth learning from.

## The Omi pipeline

`omi-pipeline/` is the server side of a self-hosted audio capture pipeline for
an Omi pendant: ingest, transcription, a B2 archive with verify and delete jobs,
alerts and a dashboard, all running on the node. The iOS capture app and the
dashboard's source live in their own repo,
[omi-capture](https://github.com/redondos/omi-capture). The app captures audio
from the pendant over BLE, drains what the pendant recorded while the phone was
away, and uploads encrypted chunks that the server acknowledges.

## The LED wall

Two HUB75 LED panels on my wall, an Adafruit MatrixPortal M4 at 64x32 and a
MatrixPortal S3 at 64x64, run CircuitPython firmware from my
[ledwall](https://github.com/redondos/ledwall) repo. A bridge on my Mac takes
OPC from Chromatik and sends frames to the M4 over USB serial, because its
ESP32 WiFi co-processor could not take network video. The S3 runs generative
effects on the board itself and has a hardware watchdog. This repo holds the
cluster side: the visualsgen bake server's deployment in
`argocd/apps/visuals/led-visualsgen/` and the runner scale sets that build its
image in `argocd/apps/arc-runners/`.

## Home automation

`home-automation/` is my Home Assistant setup. ArgoCD deploys Home Assistant
on the node, with its recorder database in Postgres on CloudNativePG and a
daily scheduled backup. Mosquitto, a Matter server, go2rtc for camera streams
and Frigate for object detection run next to it. An entrance counter I wrote
reads the entrance camera, tracks people across the door, and keeps the count
of people at home that the presence automations use. The 25 automations, 8
scripts and 10 scenes live in git. A CI step walks every service call in them
and checks notification payloads against the schemas of the deployed Home
Assistant release, because a bad payload once passed the normal config check.
Loki alert rules and a Grafana dashboard cover it, and 324 commits in the
private repo touch Home Assistant, Zigbee, occupancy or presence.

## Map

| Path | What it is |
|------|------------|
| `argocd/applicationsets/` | The four ApplicationSets that generate every Application |
| `argocd/apps/<namespace>/<app>/` | App definitions: `app.yaml`, `values/`, `resources/`. Chart dependencies are not copied |
| `policy/kyverno/` | Kyverno policies, each with its `*.tests/` suite |
| `ci/workflows/` | The pull request validation workflow |
| `ci/scripts/` | The checks that workflow runs |
| `ci/kyverno/` | A canary pod and the violating fixtures the gate must reject |
| `ci/kubeconform-schemas/` | Generated schemas for Kyverno policy CRDs |
| `postmortems/` | Incident write-ups |
| `omi-pipeline/k8s/` | Server manifests for the Omi pipeline |
| `omi-pipeline/docs/` | Service doc and the original plan |
| `argocd/apps/visuals/` | The LED wall's visualsgen deployment (code in the ledwall repo) |
| `home-automation/` | Home Assistant and its dependencies: manifests in `k8s/` (Home Assistant, entrance counter, Mosquitto, Matter server, go2rtc, Music Assistant, Frigate), Grafana and Loki config in `observability/`, service docs in `docs/` |

Paths inside the files still point at the original layout. For example, the
policies lived in `argocd/kyverno/kyverno/resources/`, the CI scripts in
`scripts/` and the post-mortems in `docs/operations/`. Links to documents
that are not in this excerpt are left as they were.

To run the policy tests: `kyverno test policy/kyverno`.

## What was removed

- Secrets. Every SOPS-encrypted file and every `secrets/` directory is gone.
  Plaintext values that were in git, such as the Engine API JWT, are replaced
  with placeholders.
- Hostnames and domains, replaced with `example.com` and `example.home`.
- IP addresses on my network, replaced with documentation ranges
  (`192.0.2.0/24`, `198.51.100.0/24`, `203.0.113.0/24`).
- Names, email addresses, account handles and IDs.
- Personal apps: media, photo and chat-agent apps, and anything else that is
  about my house rather than the platform. Some of their names still appear
  in comments and alert rules.
- From the home automation: door-entry control (the door-station integration,
  open-door scripts, buttons and the network rules for them), wall-tablet
  administration (device addresses, remote-admin access and
  credentials, the tablet user), and clock times and occupancy figures that
  would describe the household's routine.
- Git history. This repo starts with a single commit.
