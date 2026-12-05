# Speed Up Lighthouse Sync with Checkpoint Sync

## Problem

Your Lighthouse node is syncing slowly (~5 slots/sec, taking 3+ days) because it's doing a **full sync from genesis** instead of using **checkpoint sync**.

### Why This Happened

When Lighthouse started, it found an existing database and refused to use checkpoint sync. The log shows:
```
Refusing to checkpoint sync - msg: "database already exists, use --purge-db to force checkpoint sync"
```

## Solution: Enable Checkpoint Sync

Checkpoint sync downloads the state from a trusted checkpoint, allowing Lighthouse to sync in **minutes instead of days**.

### Option 1: Quick Fix - Purge Database (Recommended)

This will delete the existing data and restart with checkpoint sync:

```bash
# 1. Scale down Lighthouse
kubectl scale statefulset lighthouse -n ethereum --replicas=0

# 2. Delete the PVC (this deletes the slow-syncing data)
kubectl delete pvc storage-lighthouse-0 -n ethereum

# 3. Scale back up (will create new PVC and use checkpoint sync)
kubectl scale statefulset lighthouse -n ethereum --replicas=1

# 4. Watch the logs - you should see checkpoint sync starting
kubectl logs -n ethereum lighthouse-0 -f
```

**Expected result**: Lighthouse should sync to the head in 5-30 minutes instead of days.

### Option 2: Add --purge-db Flag (If you want to keep config)

This forces checkpoint sync without manually deleting the PVC:

1. **Edit the Lighthouse values:**
```bash
# Edit argocd/ethereum/lighthouse/values/microk8s.yaml
# Add --purge-db to extraArgs:
```

```yaml
extraArgs:
  - --network=hoodi
  - --execution-endpoint=http://reth:8551
  - --checkpoint-sync-url=https://hoodi.beaconstate.ethstaker.cc
  - --purge-db  # Add this line
```

2. **Commit and push:**
```bash
git add argocd/ethereum/lighthouse/values/microk8s.yaml
git commit -m "Add --purge-db flag to enable checkpoint sync"
git push
```

3. **Wait for ArgoCD to sync or trigger manually:**
```bash
kubectl patch app lighthouse -n argocd --type merge -p '{"operation":{"initiatedBy":{"username":"admin"},"sync":{}}}'
```

4. **Watch logs:**
```bash
kubectl logs -n ethereum lighthouse-0 -f
```

⚠️ **Note**: After successful checkpoint sync, remove the `--purge-db` flag to prevent accidental data loss on future restarts.

## Verification

After restarting, check the logs for checkpoint sync messages:

```bash
kubectl logs -n ethereum lighthouse-0 | grep -i checkpoint
```

You should see:
- "Downloaded checkpoint block and state"
- "Loaded checkpoint block and state"
- Sync should jump to a recent slot immediately

## What is Checkpoint Sync?

Instead of syncing from slot 0 (genesis), checkpoint sync:
1. Downloads a recent state snapshot from a trusted source
2. Verifies the state
3. Starts syncing from that checkpoint forward

**Time comparison:**
- ❌ Full sync: 3-7 days
- ✅ Checkpoint sync: 5-30 minutes

## Monitoring Progress

After enabling checkpoint sync, monitor with:

```bash
# Watch sync progress
kubectl logs -n ethereum lighthouse-0 -f | grep -E "syncing|checkpoint"

# Check current slot in Grafana
# Go to Ethereum → Lighthouse dashboard
# Look at "Current Slot" panel

# Check sync status metric
kubectl port-forward -n ethereum svc/lighthouse 5054:5054 &
curl -s http://localhost:5054/metrics | grep sync_eth2_synced
```

When `sync_eth2_synced` shows `1`, you're fully synced! 🎉

## Additional Performance Tips

### 1. Increase Peer Count

If you want even faster sync after checkpoint, you can increase max peers:

```yaml
extraArgs:
  - --target-peers=100  # Default is 80
```

### 2. Increase Resources (If Needed)

If your system has resources to spare:

```yaml
resources:
  requests:
    cpu: 2000m    # Up from 1000m
    memory: 6Gi   # Up from 4Gi
  limits:
    cpu: 6000m    # Up from 4000m
    memory: 12Gi  # Up from 8Gi
```

### 3. Check Reth Sync

Make sure Reth is also synced:
```bash
scripts/test-reth-rpc.sh
```

Lighthouse needs Reth to be synced to verify execution payloads.

## Troubleshooting

### Checkpoint sync fails

If checkpoint sync fails, try a different checkpoint URL:

```yaml
extraArgs:
  - --checkpoint-sync-url=https://checkpoint.hoodi.network  # Try alternative
```

### Still slow after checkpoint sync

1. Check peer count:
   ```bash
   kubectl logs -n ethereum lighthouse-0 | grep peers
   ```
   Should have 50+ peers

2. Check network connectivity:
   ```bash
   kubectl exec -n ethereum lighthouse-0 -- nc -zv checkpoint-server 443
   ```

3. Verify Reth is synced and responding

### Pod stuck in crash loop

Check logs for errors:
```bash
kubectl logs -n ethereum lighthouse-0 --previous
```

Common issues:
- JWT mismatch with Reth
- Checkpoint URL unreachable
- Insufficient storage

## Expected Timeline

After enabling checkpoint sync:

- **0-5 min**: Download checkpoint state (~500MB-1GB)
- **5-10 min**: Verify and import state
- **10-30 min**: Sync remaining slots to head
- **Total**: 15-30 minutes to full sync

Compare to current: **3+ days** ❌

## Next Steps After Sync

Once Lighthouse shows `sync_eth2_synced 1`:

1. ✅ Your beacon chain is synced
2. ✅ Ready for validators (if you want to run validators)
3. ✅ Can verify Reth's execution payloads
4. ✅ Full Ethereum node operational!
