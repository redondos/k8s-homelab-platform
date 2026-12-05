# Home Assistant scenes — version-controlled snapshot

`scenes.yaml` here is a **snapshot** of the live Home Assistant scenes file
(`/config/scenes.yaml` on the HA config PVC). It is tracked in git for
**version control, review, and disaster recovery** — it is **NOT auto-deployed**.

## Why a snapshot (not a ConfigMap mount)

The HA **UI Scene editor** writes to `/config/scenes.yaml` on the PVC. Mounting
this file from a (read-only) ConfigMap would break that editor. By design the
**PVC is the source of truth** and the UI stays editable; this file is a
periodically-refreshed copy so the scenes are recoverable and diffable in git.

## ⚠️  Both-sides rule: every scene change needs **two** writes

The repo copy is **not** the source of truth and there is **no** controller that
syncs it to the PVC. A scene change is only complete when **both** of these have
happened, in either order:

1. **PVC / live HA** — copy the new `scenes.yaml` into the pod and call
   `scene.reload` with the long-lived HA token (see
   [Apply a repo edit to live HA](#apply-a-repo-edit-to-live-ha) below). Until
   this step runs, the lights still behave the old way.
2. **Repo / git** — commit the same file to `main` and push. Until this step
   runs, the next snapshot refresh, restore-from-git, or PR review will see the
   old values and may silently overwrite the live change.

Skipping (1) means the diff sits in git but the house is unchanged. Skipping
(2) means the next person to pull the snapshot will revert the change without
realizing it. **Do both.** The reload command and the commit go in the same
shell session — don't walk away in between.

## Refresh the snapshot after editing scenes in the UI

When the change started in the HA UI, only the **repo** side is missing — pull
the live file in and commit it:

```bash
POD=$(kubectl get pod -n home-assistant -l app.kubernetes.io/name=home-assistant -o name | head -1 | cut -d/ -f2)
kubectl exec -n home-assistant "$POD" -c home-assistant -- cat /config/scenes.yaml \
  > argocd/home-assistant/home-assistant/scenes/scenes.yaml
git add argocd/home-assistant/home-assistant/scenes/scenes.yaml
git commit -m "chore(home-assistant): refresh scenes.yaml snapshot"
git push   # to main
```

## Apply a repo edit to live HA

When the change started in the repo (hand edit, agent edit, restore-from-git),
only the **PVC** side is missing — push the file in and reload:

```bash
POD=$(kubectl get pod -n home-assistant -l app.kubernetes.io/name=home-assistant -o name | head -1 | cut -d/ -f2)

# 1. Always back up the live file first
kubectl exec -n home-assistant "$POD" -c home-assistant -- \
  cp /config/scenes.yaml /config/scenes.yaml.bak-$(date +%Y%m%d-%H%M%S)

# 2. Sanity-check there's no UI drift you'd clobber
kubectl exec -n home-assistant "$POD" -c home-assistant -- cat /config/scenes.yaml \
  | diff - argocd/home-assistant/home-assistant/scenes/scenes.yaml || true
# If the diff shows lines you didn't author, refresh the snapshot first (see
# above) and replay your edit on top — don't blindly overwrite.

# 3. Copy in
kubectl cp argocd/home-assistant/home-assistant/scenes/scenes.yaml \
  home-assistant/"$POD":/config/scenes.yaml -c home-assistant

# 4. Validate it parses on the pod
kubectl exec -n home-assistant "$POD" -c home-assistant -- \
  python3 -c "import yaml; yaml.safe_load(open('/config/scenes.yaml'))"

# 5. Reload via the long-lived HA token
#    Secret: home-assistant/home-assistant-prometheus-token, key: token
#    (provisioned for Prometheus but it also authorizes scene.reload)
TOKEN=$(kubectl get secret -n home-assistant home-assistant-prometheus-token \
  -o go-template='{{ index .data "token" }}' | base64 -d)
printf '%s' "$TOKEN" | kubectl exec -i -n home-assistant deploy/home-assistant -c home-assistant -- sh -c '
  read -r T; curl -s -o /dev/null -w "HTTP %{http_code}\n" -X POST \
    -H "Authorization: Bearer $T" http://127.0.0.1:8123/api/services/scene/reload'
# Expect: HTTP 200

# 6. Commit + push to main (the OTHER half of the both-sides rule)
git add argocd/home-assistant/home-assistant/scenes/scenes.yaml
git commit -m "scenes: <what changed>"
git push
```

> Never echo the HA token to the terminal/chat; pipe it via stdin as shown.
> A TrueCharts deploy does **not** roll the pod for a `scenes.yaml` change
> (it's not a checksummed ConfigMap), so the explicit `scene.reload` is the
> only way to pick the edit up without a manual pod restart.

## Restore from git (disaster recovery)

```bash
POD=$(kubectl get pod -n home-assistant -l app.kubernetes.io/name=home-assistant -o name | head -1 | cut -d/ -f2)
# back up the current live file first
kubectl exec -n home-assistant "$POD" -c home-assistant -- \
  cp /config/scenes.yaml /config/scenes.yaml.bak-$(date +%Y%m%d-%H%M%S)
# push the git copy in, then reload
kubectl cp argocd/home-assistant/home-assistant/scenes/scenes.yaml \
  home-assistant/"$POD":/config/scenes.yaml -c home-assistant
# scene.reload (token in secret home-assistant/home-assistant-prometheus-token, key: token)
```

See [docs/services/home-assistant-scenes.md](../../../../docs/services/home-assistant-scenes.md)
for the full reload procedure and the scene skip rules.
