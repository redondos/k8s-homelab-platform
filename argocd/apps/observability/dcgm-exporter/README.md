# NVIDIA DCGM Exporter for GPU Monitoring

This directory contains the ArgoCD configuration for NVIDIA DCGM Exporter, which provides comprehensive GPU monitoring capabilities for your microk8s cluster.

## Overview

The DCGM (Data Center GPU Manager) Exporter is NVIDIA's official tool for exposing GPU metrics to Prometheus. This setup includes:

- **DCGM Exporter**: Collects GPU metrics from NVIDIA GPUs
- **ServiceMonitor**: Configures Prometheus to scrape GPU metrics
- **Grafana Dashboards**: Visualizes GPU performance and workload data

## What's Monitored

### GPU Hardware Metrics
- GPU utilization percentage
- GPU memory utilization
- GPU temperature
- Power consumption
- Clock speeds (SM and Memory)
- GPU memory usage (used vs total)

### Kubernetes GPU Workload Metrics
- GPU resource requests and limits by pod
- GPU availability per node
- GPU utilization correlated with workloads
- CPU/Memory usage for GPU workloads
- Pod status for GPU workloads

## Dashboards

Two comprehensive dashboards are provided:

### 1. NVIDIA DCGM GPU Monitoring (`nvidia-dcgm-gpu`)
Focuses on hardware-level GPU metrics:
- Real-time GPU utilization
- Memory usage and temperature
- Power consumption and clock speeds
- Per-GPU breakdown across nodes

### 2. Kubernetes GPU Workloads (`k8s-gpu-workloads`)
Focuses on workload-level GPU usage:
- Resource allocation and availability
- Workload distribution across namespaces
- Resource utilization correlation
- Pod status and health monitoring

## Configuration Details

### Philosophy
The configuration follows a minimal override approach:
- Uses chart defaults for security context and most settings (image tag is pinned)
- Only overrides what's necessary for your specific environment
- Lets the chart maintainers handle updates and best practices

### What We Override
- **ServiceMonitor**: enabled, 15 s (timeout 10 s; the chart's 25 s default exceeds the interval), `release: prometheus` label — the only scrape of GPU metrics
- **Liveness probe period**: 30 s (chart default 5 s with a 1 s timeout killed it on every node stall; 912 restarts)
- **Resources**: requests 10m / 640Mi, limit 1Gi (embedded DCGM hostengine, 0.50–0.65 GiB)
- **Image tag**: pinned to `4.9.0` (DCGM 4.7.0, distroless: no shell in the image)

This chart **always** renders a DaemonSet — it has no `replicaCount`. The GPU Operator's own exporter is the one
that is disabled (ClusterPolicy, #1538). Details: `docs/infrastructure/dcgm-exporter.md`.

### What Uses Chart Defaults
- **Node selection**: runs on all nodes (one node)
- **Security context**: chart default (root, `SYS_ADMIN`)
- **Counters**: the chart's `dcgm-exporter-metrics` ConfigMap (`default-counters.csv`), named by the v2 config file in
  `dcgm-exporter-config` (`DCGM_EXPORTER_CONFIG_FILE`). It enables the profiling fields
  `DCGM_FI_PROF_{GR_ENGINE,TENSOR,DRAM}_UTIL_RATIO` and PCIe TX/RX
- **CPU limit**: chart default 200m (usage ≤ 5m)

## Accessing Dashboards

Once deployed, access your dashboards at:
- Grafana: `http://grafana.example.home`
- Default credentials: `admin/admin`

Navigate to:
- **Dashboards > NVIDIA DCGM GPU Monitoring** for hardware metrics
- **Dashboards > Kubernetes GPU Workloads** for workload metrics

## Prerequisites

Before deploying, ensure:

1. **NVIDIA GPU Operator or device plugin installed**:
   ```bash
   kubectl get nodes -o yaml | grep nvidia.com/gpu
   ```

2. **Node feature discovery running** (for automatic GPU node detection):
   ```bash
   kubectl get nodes --show-labels | grep pci-10de
   ```

3. **Prometheus and Grafana deployed** (already configured in your setup)

## Deployment

The DCGM exporter will be automatically deployed by ArgoCD when:
1. The ArgoCD application is synced
2. Your cluster has the observability namespace
3. Prometheus is configured to discover ServiceMonitors

## Troubleshooting

### Common Issues

**DCGM Exporter not starting:**
- Verify GPU operator/device plugin is running: `kubectl get nodes -o yaml | grep nvidia.com/gpu`
- Check if nodes have GPUs available: `kubectl describe nodes | grep -i gpu`
- Check pod logs: `kubectl logs -n observability daemonset/dcgm-exporter`
- Try running without node selectors initially (current config is set up this way)

**DaemonSet selector/label mismatch errors:**
- This has been resolved in the current configuration
- The config now uses minimal labels to avoid conflicts

**No metrics in Prometheus:**
- Verify ServiceMonitor is created: `kubectl get servicemonitor -n observability`
- Check Prometheus targets: `http://prometheus.example.home/targets`
- Ensure Prometheus is configured to scrape across namespaces

**Dashboards showing no data:**
- Verify Prometheus data source in Grafana
- Check if DCGM exporter pods are running and healthy
- Confirm GPU workloads are actually running

### Useful Commands

```bash
# Check DCGM exporter status
kubectl get pods -n observability -l app.kubernetes.io/name=dcgm-exporter

# View GPU node labels
kubectl get nodes --show-labels | grep gpu

# Check ServiceMonitor
kubectl describe servicemonitor dcgm-exporter -n observability

# Test metrics endpoint
kubectl port-forward -n observability svc/dcgm-exporter 9400:9400
curl localhost:9400/metrics | grep DCGM
```

## Metrics Reference

Key DCGM metrics exposed (4.9 names; the 4.8 name is in brackets):
- `DCGM_FI_DEV_GPU_UTIL_RATIO`: GPU utilization, 0-1 (`DCGM_FI_DEV_GPU_UTIL`, %)
- `DCGM_FI_DEV_MEMORY_UTIL_RATIO`: memory utilization, 0-1 (`DCGM_FI_DEV_MEM_COPY_UTIL`, %)
- `DCGM_FI_DEV_GPU_TEMP_CELSIUS`: GPU temperature (`DCGM_FI_DEV_GPU_TEMP`)
- `DCGM_FI_DEV_BOARD_POWER_WATTS`: power draw (`DCGM_FI_DEV_POWER_USAGE`)
- `DCGM_FI_DEV_FB_USED_BYTES` / `_FREE_BYTES` / `_CAPACITY_BYTES`: GPU memory in bytes (`DCGM_FI_DEV_FB_USED`/`_FREE`, MiB)
- `DCGM_FI_DEV_SM_CLOCK_HERTZ` / `DCGM_FI_DEV_MEMORY_CLOCK_HERTZ`: clocks in Hz (`_SM_CLOCK`/`_MEM_CLOCK`, MHz)
- `DCGM_FI_DEV_XID_ERROR`, `DCGM_FI_DEV_PCIE_REPLAY_TOTAL` (`_XID_ERRORS`, `_PCIE_REPLAY_COUNTER`)

For a complete list of available metrics, see the [NVIDIA DCGM documentation](https://docs.nvidia.com/datacenter/dcgm/latest/user-guide/getting-started.html).