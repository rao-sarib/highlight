#!/usr/bin/env bash
# Retry launching the Oracle Always Free ARM instance until capacity appears.
#
# "Out of host capacity" on VM.Standard.A1.Flex is not a configuration error and
# not an account problem — the region simply has no free ARM hardware at that
# moment. Capacity is released unpredictably as other tenants terminate
# instances, often for only a few seconds. Winning it is a matter of asking at
# the right moment, which is a job for a loop, not a human clicking Create.
#
# WHERE TO RUN IT
#   Easiest: OCI Cloud Shell (terminal icon, top right of the OCI console).
#   The CLI there is already authenticated, so there is nothing to set up.
#   Cloud Shell disconnects when idle, so keep the browser tab open and visible.
#
#   Longer runs: install the OCI CLI locally and run `oci setup config` once.
#   Then this survives as long as your machine is on.
#
# CONFIG
#   Reads .oci-launch.env from the repository root. That file holds your OCIDs
#   and is gitignored — this repository is public, so it must stay out of it.
#   Copy .oci-launch.env.example and fill it in.
#
# Usage:
#   ./scripts/oracle_launch_retry.sh            # retry forever, 30s apart
#   ./scripts/oracle_launch_retry.sh 15         # retry every 15 seconds
#   ./scripts/oracle_launch_retry.sh 30 200     # 30s apart, give up after 200

set -uo pipefail

INTERVAL="${1:-30}"
MAX_ATTEMPTS="${2:-0}"          # 0 = unlimited

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ENV_FILE="${OCI_LAUNCH_ENV:-$SCRIPT_DIR/../.oci-launch.env}"

if [ ! -f "$ENV_FILE" ]; then
    echo "ERROR: config not found at $ENV_FILE" >&2
    echo "Copy .oci-launch.env.example to .oci-launch.env and fill it in." >&2
    exit 1
fi

# shellcheck disable=SC1090
. "$ENV_FILE"

for required in COMPARTMENT_ID AVAILABILITY_DOMAIN SUBNET_ID IMAGE_ID SSH_PUBLIC_KEY_FILE; do
    if [ -z "${!required:-}" ]; then
        echo "ERROR: $required is not set in $ENV_FILE" >&2
        exit 1
    fi
done

if [ ! -f "$SSH_PUBLIC_KEY_FILE" ]; then
    echo "ERROR: public key not found: $SSH_PUBLIC_KEY_FILE" >&2
    exit 1
fi

DISPLAY_NAME="${DISPLAY_NAME:-highlight-backend}"
SHAPE="${SHAPE:-VM.Standard.A1.Flex}"
OCPUS="${OCPUS:-1}"
MEMORY_GB="${MEMORY_GB:-6}"

if ! command -v oci >/dev/null 2>&1; then
    echo "ERROR: the 'oci' CLI is not installed or not on PATH." >&2
    echo "Run this in OCI Cloud Shell, where it is preinstalled." >&2
    exit 1
fi

SSH_PUB="$(tr -d '\r\n' < "$SSH_PUBLIC_KEY_FILE")"

echo "=============================================================="
echo " Launching $DISPLAY_NAME"
echo "   shape    : $SHAPE  (${OCPUS} OCPU, ${MEMORY_GB} GB)"
echo "   AD       : $AVAILABILITY_DOMAIN"
echo "   retry    : every ${INTERVAL}s$([ "$MAX_ATTEMPTS" -gt 0 ] && echo ", max ${MAX_ATTEMPTS} attempts" || echo ", unlimited")"
echo "=============================================================="
echo "Capacity frees up unpredictably. Leave this running."
echo "Press Ctrl+C to stop."
echo

attempt=0
while true; do
    attempt=$((attempt + 1))

    if [ "$MAX_ATTEMPTS" -gt 0 ] && [ "$attempt" -gt "$MAX_ATTEMPTS" ]; then
        echo
        echo "Gave up after $MAX_ATTEMPTS attempts. Capacity never appeared."
        echo "Try again at a quieter hour, or see docs/DEPLOY_ORACLE.md."
        exit 1
    fi

    printf '[%s] attempt %-4d ... ' "$(date '+%H:%M:%S')" "$attempt"

    output=$(oci compute instance launch \
        --availability-domain "$AVAILABILITY_DOMAIN" \
        --compartment-id "$COMPARTMENT_ID" \
        --shape "$SHAPE" \
        --shape-config "{\"ocpus\":${OCPUS},\"memoryInGBs\":${MEMORY_GB}}" \
        --image-id "$IMAGE_ID" \
        --subnet-id "$SUBNET_ID" \
        --assign-public-ip true \
        --display-name "$DISPLAY_NAME" \
        --metadata "{\"ssh_authorized_keys\":\"${SSH_PUB}\"}" \
        2>&1)
    status=$?

    if [ $status -eq 0 ]; then
        echo "SUCCESS"
        echo
        echo "=============================================================="
        echo " Instance launched. It is now provisioning."
        echo "=============================================================="
        instance_id=$(echo "$output" | grep -oE 'ocid1\.instance\.[a-z0-9._-]+' | head -1)
        echo "Instance OCID: ${instance_id:-(see JSON below)}"
        echo
        echo "Waiting for the public IP (usually under a minute)..."
        for _ in $(seq 1 30); do
            ip=$(oci compute instance list-vnics --instance-id "$instance_id" \
                 --query 'data[0]."public-ip"' --raw-output 2>/dev/null)
            if [ -n "${ip:-}" ] && [ "$ip" != "null" ]; then
                echo
                echo "   PUBLIC IP: $ip"
                echo
                echo "   Connect with:"
                echo "     ssh -i <your-private-key> ubuntu@$ip"
                echo
                exit 0
            fi
            sleep 5
        done
        echo "Launched, but no public IP yet. Check the console in a minute."
        exit 0
    fi

    # Out of capacity is the expected failure. Anything else is a real problem
    # and retrying it forever would just hide the message.
    if echo "$output" | grep -qi "Out of host capacity\|OutOfCapacity\|500-InternalError"; then
        echo "no capacity"
    else
        echo "FAILED — this is not a capacity error:"
        echo
        echo "$output"
        echo
        echo "Stopping, because retrying will not fix this."
        exit 1
    fi

    sleep "$INTERVAL"
done
