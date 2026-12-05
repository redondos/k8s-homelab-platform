# Bitcoin Core

Bitcoin Core full node on Kubernetes via ArgoCD. **Scaled to zero since
2026-10-12** (`replicaCount: 0` in `values/microk8s.yaml`); the synced chain
stays on the hostpath PVC. See `docs/services/bitcoin.md` for the re-enable
procedure and why.

## Overview

This deployment runs a Bitcoin Core node with the following features:
- **Full blockchain sync** (or pruned if configured)
- **NFS persistent storage** for blockchain data
- **RPC API** enabled for application integration
- **P2P networking** for blockchain synchronization

## Storage Requirements

### NFS Directory Setup

Before deploying, ensure the NFS path exists on your NFS server (192.0.2.4):

```bash
# On NFS server, create the directory
mkdir -p /volume1/data/microk8s/blockchain/bitcoin
chown -R 1000:1000 /volume1/data/microk8s/blockchain/bitcoin
chmod 755 /volume1/data/microk8s/blockchain/bitcoin
```

### Disk Space

- **Full node**: ~500GB+ (and growing)
- **Pruned node**: Configure `prune` value in values file (e.g., 10000 for ~10GB)

## Configuration

### Key Settings in `values/microk8s.yaml`

1. **Network Type**: `mainnet`, `testnet`, or `regtest`
2. **Pruning**: Set to `0` for full node, or size in MB for pruned
3. **RPC Credentials**: Change default password in production
4. **Transaction Index**: `txindex: 1` enables full transaction lookup

### Security Considerations

⚠️ **Important Security Notes:**

- **RPC Password**: Change `bitcoin.rpc.password` from default
- **RPC Access**: Consider restricting `allowFrom` to specific IPs
- **Ingress**: Disabled by default - enable only if needed and secure properly
- **Network Exposure**: LoadBalancer exposes P2P port, which is normal for Bitcoin

## Deployment

Once committed, ArgoCD will automatically discover and deploy:

```bash
# Monitor deployment
kubectl get pods -n blockchain
kubectl logs -n blockchain deployment/bitcoin-core -f

# Check sync status
kubectl exec -n blockchain deployment/bitcoin-core -- bitcoin-cli getblockchaininfo

# Check network connections
kubectl exec -n blockchain deployment/bitcoin-core -- bitcoin-cli getnetworkinfo
```

## Initial Sync

Initial blockchain synchronization will take time:
- **Full node**: Several days depending on network/disk speed
- **Pruned node**: Faster, but still significant

Monitor progress:
```bash
kubectl exec -n blockchain deployment/bitcoin-core -- bitcoin-cli getblockchaininfo | grep -E "(blocks|verificationprogress)"
```

## Accessing RPC

### From within cluster:
```bash
bitcoin-cli -rpcconnect=bitcoin-core.blockchain.svc.cluster.local \
  -rpcuser=bitcoin \
  -rpcpassword=changeme-set-secure-password \
  getblockchaininfo
```

### From external (if LoadBalancer):
```bash
# Get LoadBalancer IP
kubectl get svc -n blockchain bitcoin-core

# Use bitcoin-cli
bitcoin-cli -rpcconnect=<LOADBALANCER_IP> \
  -rpcport=8332 \
  -rpcuser=bitcoin \
  -rpcpassword=changeme-set-secure-password \
  getblockchaininfo
```

## Useful Commands

```bash
# Get blockchain info
kubectl exec -n blockchain deployment/bitcoin-core -- bitcoin-cli getblockchaininfo

# Get peer info
kubectl exec -n blockchain deployment/bitcoin-core -- bitcoin-cli getpeerinfo

# Check mempool
kubectl exec -n blockchain deployment/bitcoin-core -- bitcoin-cli getmempoolinfo

# Get wallet info (if wallet enabled)
kubectl exec -n blockchain deployment/bitcoin-core -- bitcoin-cli getwalletinfo

# Stop node gracefully (before maintenance)
kubectl exec -n blockchain deployment/bitcoin-core -- bitcoin-cli stop
```

## Troubleshooting

### Pod not starting
```bash
kubectl describe pod -n blockchain -l app.kubernetes.io/name=bitcoin-core
kubectl logs -n blockchain -l app.kubernetes.io/name=bitcoin-core --previous
```

### NFS mount issues
```bash
kubectl describe pvc -n blockchain
kubectl get events -n blockchain --sort-by='.lastTimestamp'
```

### Sync stuck or slow
- Check peer connections: `bitcoin-cli getnetworkinfo`
- Verify disk I/O on NFS server
- Consider increasing `dbcache` for faster initial sync

## Resources

- [Bitcoin Core Documentation](https://bitcoin.org/en/bitcoin-core/)
- [RPC API Reference](https://developer.bitcoin.org/reference/rpc/)
- [Helm Chart Source](https://github.com/cypherpunk-co/helm-charts)
