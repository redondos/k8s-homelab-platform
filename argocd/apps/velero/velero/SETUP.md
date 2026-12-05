# Velero Setup Guide

This guide helps you configure Velero for backup and disaster recovery in your MicroK8s cluster.

## Prerequisites

- MinIO running in the cluster (already deployed in `minio` namespace)
- ArgoCD managing the cluster

## Setup Steps

### 1. MinIO credentials (GitOps, never root)

`velero-minio-credentials` is the SopsSecret
`argocd/velero/velero/secrets/velero-minio-credentials.yaml` (AWS INI under the
`cloud` key) for MinIO user `velero`. Policy `veleroBackupPolicy` covers the
`velero-backups` bucket only; the user is declared in
`argocd/minio/minio/values/microk8s.yaml` with its secret in
`minio-user-velero`. Keep the two in lockstep (docs/infrastructure/minio.md ->
Credentials). Do not build this secret from `minio-root`; that was the old
procedure, removed 2026-11-07 (#1865).

### 2. Initialize MinIO Bucket

Apply the bucket setup job:

```bash
kubectl apply -f argocd/velero/velero/resources/minio-setup-job.yaml

# Watch the job complete
kubectl wait --for=condition=complete --timeout=60s job/velero-minio-setup -n velero

# Check logs
kubectl logs -n velero job/velero-minio-setup
```

### 3. Deploy Velero via ArgoCD

The ApplicationSet will automatically discover and deploy Velero. To manually sync:

```bash
# Check if application is created
kubectl get application velero -n argocd

# Sync the application
kubectl patch app velero -n argocd --type merge -p='{"operation":{"sync":{"prune":true}}}'

# Watch deployment
kubectl get pods -n velero -w
```

## Verify Installation

```bash
# Check Velero deployment
kubectl get deployment -n velero

# Check backup storage location
kubectl get backupstoragelocation -n velero

# Check volume snapshot locations
kubectl get volumesnapshotlocation -n velero

# Verify plugin installation
kubectl logs -n velero deployment/velero | grep "successfully loaded"
```

## Testing Backups

### Manual Backup

```bash
# Create a test backup
velero backup create test-backup --include-namespaces media --resource-policies-configmap velero-volume-policy

# Check backup status
velero backup describe test-backup

# List all backups
velero backup get
```

### Scheduled Backups

Two schedules are pre-configured:

1. **Daily Backup** - Runs at 2 AM, 30-day retention
2. **Weekly Full Backup** - Runs at 3 AM on Sundays, 90-day retention

Check schedules:

```bash
kubectl get schedules -n velero
velero schedule get
```

## Restore Operations

### Restore from Backup

```bash
# List available backups
velero backup get

# Restore entire backup
velero restore create --from-backup <backup-name>

# Restore specific namespace
velero restore create --from-backup <backup-name> --include-namespaces media

# Check restore status
velero restore describe <restore-name>
```

## Monitoring

Velero exports Prometheus metrics for monitoring:

- **Endpoint**: `http://velero.velero.svc.cluster.local:8085/metrics`
- **ServiceMonitor**: Automatically created for Prometheus Operator

Key metrics to monitor:
- `velero_backup_success_total`
- `velero_backup_failure_total`
- `velero_backup_duration_seconds`
- `velero_restore_success_total`

## Configuration Details

### Backup Storage Location

- **Provider**: AWS S3 API (MinIO compatible)
- **Bucket**: `velero-backups`
- **Endpoint**: `http://minio.minio.svc.cluster.local:9000`

### Volume Snapshots

Configured for OpenEBS LVM LocalPV for CSI-based snapshots of persistent volumes.

### Backup Methods

1. **Metadata + CSI Snapshots** - For volumes with CSI drivers
2. **Filesystem Backup (Kopia)** - For pod volumes via node-agent

## Troubleshooting

### Check Velero Logs

```bash
kubectl logs -n velero deployment/velero -f
```

### Check Node Agent Logs

```bash
kubectl logs -n velero daemonset/node-agent -f
```

### Backup Storage Issues

```bash
# Test MinIO connectivity
kubectl run -it --rm debug --image=alpine --restart=Never -- sh
apk add curl
curl http://minio.minio.svc.cluster.local:9000
```

### Check Backup Details

```bash
velero backup describe <backup-name> --details
velero backup logs <backup-name>
```

## Common Commands

```bash
# Get Velero version
velero version

# List all backups
velero backup get

# Delete a backup
velero backup delete <backup-name>

# Get backup location status
velero backup-location get

# Download backup logs
velero backup logs <backup-name> > backup.log
```

## Disaster Recovery

In case of cluster failure:

1. Install Velero on new cluster with same configuration
2. Point to same MinIO backup storage location
3. List available backups: `velero backup get`
4. Restore: `velero restore create --from-backup <backup-name>`

## References

- [Velero Documentation](https://velero.io/docs/)
- [MinIO S3 Compatibility](https://min.io/docs/minio/linux/developers/s3-api.html)
- [CSI Snapshot Support](https://velero.io/docs/main/csi/)
