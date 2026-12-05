# Reth - Ethereum Execution Layer Client

This directory contains the ArgoCD configuration for deploying Reth, a high-performance Ethereum execution layer client written in Rust.

## Overview

Reth (Rust Ethereum) is a new Ethereum full node implementation focused on being:
- **User-friendly**: Easy to configure and operate
- **Highly modular**: Customizable for different use cases
- **Fast and efficient**: Written in Rust for maximum performance

Reth is an Execution Layer (EL) client and is compatible with all Ethereum Consensus Layer (CL) implementations that support the Engine API (Lighthouse, Prysm, Teku, Nimbus, Lodestar).

## Architecture

### Components

- **Execution Layer (EL)**: Reth handles transaction execution, state management, and EVM processing
- **HTTP/WS RPC**: JSON-RPC API for interacting with Ethereum
- **P2P Networking**: Discovery and sync with other Ethereum nodes
- **Engine API**: Communication interface with consensus layer clients
- **Metrics**: Prometheus-compatible metrics endpoint

### Ports

- `8545` - HTTP RPC (JSON-RPC API)
- `8546` - WebSocket RPC
- `8551` - Engine API (authenticated, for CL communication)
- `30303` - P2P networking (TCP/UDP)
- `9001` - Metrics endpoint

## Configuration

The configuration is split between:

1. **app.yaml** - ArgoCD application definition
   - Helm chart source and version
   - Namespace and release name

2. **values/microk8s.yaml** - Environment-specific values
   - Network configuration (mainnet/testnet)
   - RPC/API settings
   - Storage configuration
   - Resource limits
   - Monitoring setup

## Storage Requirements

Reth requires significant storage for Ethereum blockchain data:

- **Mainnet Full Node**: ~2TB+ (and growing)
- **Archive Node**: 12TB+ (all historical state)
- **Pruned Node**: 500GB+ (recent state only)

The default configuration uses NFS storage (`storageClassName: nfs`) with a 2Ti PVC. Adjust based on your storage backend and requirements.

## Deployment

The application is automatically deployed via the ArgoCD ApplicationSet when changes are pushed to this directory.

### Manual Sync

```bash
# Sync the application
kubectl patch app reth -n argocd --type merge -p='{"operation":{"sync":{"prune":true}}}'

# Check application status
kubectl get app reth -n argocd

# View pods
kubectl get pods -n ethereum
```

## Post-Deployment

### Check Sync Status

```bash
# View logs
kubectl logs -n ethereum -l app.kubernetes.io/name=reth -f

# Port-forward to RPC endpoint
kubectl port-forward -n ethereum svc/reth 8545:8545

# Check sync status via RPC
curl -X POST http://localhost:8545 \
  -H "Content-Type: application/json" \
  -d '{"jsonrpc":"2.0","method":"eth_syncing","params":[],"id":1}'
```

### Monitor Metrics

```bash
# Port-forward to metrics endpoint
kubectl port-forward -n ethereum svc/reth 9001:9001

# View metrics
curl http://localhost:9001/metrics
```

Reth metrics are automatically scraped by Prometheus if `serviceMonitor.enabled: true`.

## Consensus Layer Integration

Reth is an execution layer client and requires a consensus layer client to function as a full Ethereum node. You'll need to deploy one of:

- **Lighthouse** (Rust)
- **Prysm** (Go)
- **Teku** (Java)
- **Nimbus** (Nim)
- **Lodestar** (TypeScript)

The consensus layer connects to Reth via the Engine API (port 8551) using JWT authentication.

### JWT Secret

The JWT secret is used to authenticate the consensus layer to the execution layer. It's automatically generated if not provided, or you can create it manually:

```bash
# Generate JWT secret
openssl rand -hex 32 > jwt.hex

# Create Kubernetes secret
kubectl create secret generic reth-jwt-secret \
  --from-file=jwt.hex \
  -n ethereum

# Update values to use existing secret
# Uncomment in values/microk8s.yaml:
# persistence.jwt.existingSecret: reth-jwt-secret
```

## Network Configuration

### Mainnet (Default)

```yaml
config:
  network: mainnet
```

### Testnets

```yaml
config:
  network: sepolia  # or holesky
```

## Resource Tuning

Initial sync requires significant resources. Consider:

- **CPU**: 4-8 cores recommended
- **Memory**: 16GB+ for initial sync, 8GB for steady state
- **Storage I/O**: Fast SSD/NVMe highly recommended
- **Network**: High bandwidth for initial sync

## Monitoring and Observability

Reth exposes Prometheus metrics at `/metrics` on port 9001, including:

- Sync progress
- Peer connections
- Transaction pool stats
- Block processing metrics
- RPC request rates

The ServiceMonitor is automatically created for Prometheus scraping.

### Grafana Dashboards

You can create custom dashboards or import community dashboards for Reth metrics.

## Troubleshooting

### Slow Sync

```bash
# Check peer count
kubectl exec -n ethereum deployment/reth -- reth node status

# Increase max peers in values/microk8s.yaml
config:
  maxPeers: 100
```

### Storage Issues

```bash
# Check PVC status
kubectl get pvc -n ethereum

# Check disk usage
kubectl exec -n ethereum deployment/reth -- df -h /data
```

### High Memory Usage

```bash
# Monitor memory
kubectl top pod -n ethereum

# Reduce memory limits if OOMKilled
resources:
  limits:
    memory: 12Gi
```

## Security Considerations

1. **RPC Access**: By default, RPC is not exposed via ingress. Only enable if needed and use authentication
2. **Engine API**: The Engine API (port 8551) should only be accessible to the consensus layer
3. **JWT Secret**: Protect the JWT secret as it authenticates consensus layer access
4. **Network Policy**: Consider restricting network access to RPC endpoints

## Upgrading

Reth is under active development. To upgrade:

1. Update the chart version in `app.yaml`
2. Review release notes for breaking changes
3. Update `values/microk8s.yaml` for any new configuration options
4. ArgoCD will automatically sync the changes

## Resources

- [Reth Documentation](https://paradigmxyz.github.io/reth/)
- [Reth GitHub](https://github.com/paradigmxyz/reth)
- [Helm Chart Source](https://github.com/ethpandaops/ethereum-helm-charts)
- [Ethereum Node Setup Guide](https://ethereum.org/en/developers/docs/nodes-and-clients/)

## Support

For issues specific to:
- **Reth client**: https://github.com/paradigmxyz/reth/issues
- **Helm chart**: https://github.com/ethpandaops/ethereum-helm-charts/issues
- **This deployment**: Check ArgoCD logs and pod events
