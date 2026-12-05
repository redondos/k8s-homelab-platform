# Ethereum Hoodi Node Monitoring Guide

This guide shows you how to monitor your Reth + Lighthouse Hoodi testnet node.

## Quick Status Check

Run the status script:
```bash
./scripts/check-ethereum-status.sh
```

Or check manually:
```bash
# Pod status
kubectl get pods -n ethereum

# Recent logs
kubectl logs reth-0 -n ethereum --tail=20
kubectl logs lighthouse-0 -n ethereum --tail=20
```

## Method 1: Direct RPC/API Access

### Setup Port Forwards

```bash
# Reth RPC (Execution Layer)
kubectl port-forward -n ethereum svc/reth 8545:8545 &

# Lighthouse API (Consensus Layer)
kubectl port-forward -n ethereum svc/lighthouse 5052:5052 &
```

### Check Sync Status

**Reth (Execution Layer)**
```bash
# Check if syncing
curl -X POST http://localhost:8545 \
  -H "Content-Type: application/json" \
  -d '{"jsonrpc":"2.0","method":"eth_syncing","params":[],"id":1}'

# Returns false if synced, or sync progress if syncing
```

**Lighthouse (Consensus Layer)**
```bash
# Check sync status
curl http://localhost:5052/eth/v1/node/syncing | jq .

# Check peers
curl http://localhost:5052/eth/v1/node/peer_count | jq .

# Get node version
curl http://localhost:5052/eth/v1/node/version | jq .
```

### Get Current Block

```bash
# Reth current block
curl -X POST http://localhost:8545 \
  -H "Content-Type: application/json" \
  -d '{"jsonrpc":"2.0","method":"eth_blockNumber","params":[],"id":1}' | jq .

# Lighthouse head slot
curl http://localhost:5052/eth/v1/beacon/headers/head | jq .data.header.message.slot
```

### Check Peer Count

```bash
# Reth peers
curl -X POST http://localhost:8545 \
  -H "Content-Type: application/json" \
  -d '{"jsonrpc":"2.0","method":"net_peerCount","params":[],"id":1}' | jq .

# Lighthouse peers
curl http://localhost:5052/eth/v1/node/peer_count | jq .
```

## Method 2: Prometheus Metrics

### Setup Metrics Port Forwards

```bash
# Reth metrics
kubectl port-forward -n ethereum svc/reth 9001:9001 &

# Lighthouse metrics
kubectl port-forward -n ethereum svc/lighthouse 5054:5054 &
```

### View Metrics

```bash
# Reth metrics
curl http://localhost:9001/metrics | grep -E "reth_|sync|block|peer"

# Lighthouse metrics
curl http://localhost:5054/metrics | grep -E "beacon_|sync|slot|peer"
```

### Key Metrics to Watch

**Reth:**
- `reth_peers` - Number of connected peers
- `reth_stages_pipeline_head` - Current sync head
- `reth_canonical_chain_height` - Latest canonical block

**Lighthouse:**
- `beacon_head_slot` - Current head slot
- `sync_eth2_fallback_connected` - EL connection status
- `libp2p_peers` - Connected peers

## Method 3: Grafana Dashboards

Grafana provides visual dashboards for monitoring. Since ServiceMonitors are enabled, Prometheus is already scraping metrics.

### Access Grafana

```bash
# Forward Grafana port
kubectl port-forward -n observability svc/grafana 3000:80
```

Then open http://localhost:3000 in your browser.

**Default credentials:** `admin` / `admin` (change on first login)

### Import Dashboards

You can import community dashboards for Reth and Lighthouse:

1. Go to **Dashboards** → **New** → **Import**
2. Use these dashboard IDs:
   - **Reth**: Search for "Reth" dashboards on grafana.com
   - **Lighthouse**: Dashboard ID `12998` (Ethereum 2.0 Lighthouse)
3. Select your Prometheus data source

### Create Custom Dashboard

Add panels to track:
- **Block Height** - Shows sync progress
- **Peer Count** - Network connectivity
- **Memory/CPU Usage** - Resource utilization
- **Sync Speed** - Blocks/slots per second

## Method 4: Watch Logs in Real-Time

```bash
# Watch Reth logs
kubectl logs -f reth-0 -n ethereum

# Watch Lighthouse logs
kubectl logs -f lighthouse-0 -n ethereum

# Filter for specific events
kubectl logs -f reth-0 -n ethereum | grep -E "Block added|Syncing"
kubectl logs -f lighthouse-0 -n ethereum | grep -E "Syncing|Synced"
```

## Understanding Sync Status

### Reth (Execution Layer)

**Syncing:** You'll see messages like:
```
INFO Block added to canonical chain number=600 hash=0x...
```

**Synced:** The `eth_syncing` RPC call returns `false`

**Current Status:**
- Block number increases
- Connected peers (should be 10-50)
- Processing transactions

### Lighthouse (Consensus Layer)

**Syncing:** You'll see:
```
INFO Syncing peers: "3", distance: "1855809 slots", speed: "5.33 slots/sec", est_time: "4 days"
```

**Synced:** You'll see:
```
INFO Synced slot: XXXXX, block: 0x..., finalized_epoch: XXXX
```

**Checkpoint Sync:**
- Lighthouse uses checkpoint sync for fast initial sync
- It syncs to a recent finalized checkpoint first
- Then catches up to the head

## Sync Time Estimates

**Hoodi Testnet:**
- **Lighthouse (Consensus):** ~4-5 days from checkpoint (or hours if checkpoint is recent)
- **Reth (Execution):** Depends on block number, but typically 1-2 days

**Note:** Reth is fast due to its Rust implementation and staged sync architecture.

## Troubleshooting

### Reth Not Syncing
```bash
# Check if connected to Lighthouse
kubectl logs reth-0 -n ethereum | grep -i "beacon\|consensus"

# Should see: "Ready for block production" or similar
```

### Lighthouse Not Syncing
```bash
# Check execution endpoint connection
kubectl logs lighthouse-0 -n ethereum | grep -i "execution\|endpoint"

# Check peers
curl http://localhost:5052/eth/v1/node/peers | jq '.data | length'
```

### Low Peer Count

If either client has <5 peers:
- Check P2P ports are accessible
- Wait a few minutes for peer discovery
- Lighthouse typically has fewer peers (3-10 is normal)

## Useful Commands

```bash
# Quick sync check
kubectl logs reth-0 -n ethereum --tail=1 | grep "Block added"
kubectl logs lighthouse-0 -n ethereum --tail=1 | grep "Syncing"

# Application status in ArgoCD
kubectl get applications -n argocd | grep -E "reth|lighthouse"

# Resource usage
kubectl top pod -n ethereum

# Describe pods for events
kubectl describe pod reth-0 -n ethereum
kubectl describe pod lighthouse-0 -n ethereum

# Check storage usage
kubectl exec reth-0 -n ethereum -- df -h /data
kubectl exec lighthouse-0 -n ethereum -- df -h /data
```

## Web3 Interaction

Once synced, you can interact with your node:

```bash
# Get chain ID
curl -X POST http://localhost:8545 \
  -H "Content-Type: application/json" \
  -d '{"jsonrpc":"2.0","method":"eth_chainId","params":[],"id":1}'

# Get latest block
curl -X POST http://localhost:8545 \
  -H "Content-Type: application/json" \
  -d '{"jsonrpc":"2.0","method":"eth_getBlockByNumber","params":["latest",false],"id":1}'

# Get balance of an address
curl -X POST http://localhost:8545 \
  -H "Content-Type: application/json" \
  -d '{"jsonrpc":"2.0","method":"eth_getBalance","params":["0xYourAddress","latest"],"id":1}'
```

## Monitoring Best Practices

1. **Check daily:** Run the status script daily during sync
2. **Watch resources:** Monitor CPU/memory usage with `kubectl top`
3. **Storage alerts:** Check disk usage regularly (Hoodi requires ~150Gi total)
4. **Peer health:** Maintain 10+ peers on Reth, 3+ on Lighthouse
5. **Grafana alerts:** Set up alerting for sync issues or downtime

## Next Steps

Once fully synced:
- Set up alerting in Grafana
- Configure ingress for external access (be careful!)
- Run validators (if desired) using the Hoodi launchpad
- Monitor performance and optimize resources
