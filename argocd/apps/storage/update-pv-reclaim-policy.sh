#!/bin/bash
# Script to update all existing PVs to use Retain reclaim policy
# This protects volumes from accidental deletion

echo "Updating all PersistentVolumes to Retain reclaim policy..."
echo

# Get all PVs with Delete policy
PVS=$(kubectl get pv -o json | jq -r '.items[] | select(.spec.persistentVolumeReclaimPolicy=="Delete") | .metadata.name')

if [ -z "$PVS" ]; then
    echo "No PVs with Delete policy found. All PVs are already protected."
    exit 0
fi

echo "Found PVs with Delete policy:"
echo "$PVS"
echo
echo "These will be changed to Retain policy."
echo

# Confirm
read -p "Continue? (y/N) " -n 1 -r
echo
if [[ ! $REPLY =~ ^[Yy]$ ]]; then
    echo "Cancelled."
    exit 1
fi

# Update each PV
COUNT=0
for PV in $PVS; do
    echo "Updating $PV..."
    kubectl patch pv $PV -p '{"spec":{"persistentVolumeReclaimPolicy":"Retain"}}'
    if [ $? -eq 0 ]; then
        ((COUNT++))
    else
        echo "  ERROR: Failed to update $PV"
    fi
done

echo
echo "✓ Updated $COUNT PersistentVolumes to Retain policy"
echo
echo "What this means:"
echo "- If a PVC is deleted, the PV will NOT be deleted automatically"
echo "- Data will remain on storage (NFS/hostpath)"
echo "- PVs will show status 'Released' instead of being deleted"
echo "- You can manually reclaim or delete PVs when needed"
echo
echo "To manually delete a Released PV:"
echo "  kubectl delete pv <pv-name>"
