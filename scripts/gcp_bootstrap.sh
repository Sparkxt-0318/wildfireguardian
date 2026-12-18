#!/usr/bin/env bash
set -euo pipefail

# WildfireGuardian-ISEF Google Cloud Bootstrap & Spot VM Launcher
# Usage:
#   ./scripts/gcp_bootstrap.sh --init-local          # Install gcloud (if needed), auth, create project & GCS bucket
#   ./scripts/gcp_bootstrap.sh --launch-vm [TYPE]    # Launch Spot VM with auto-idle-shutdown (default: e2-standard-16)
#   ./scripts/gcp_bootstrap.sh --stop-vm             # Stop VM cleanly

export GCP_PROJECT_ID="${GCP_PROJECT_ID:-wildfireguardian-isef}"
export GCP_PROJECT_NAME="${GCP_PROJECT_NAME:-WildfireGuardian-ISEF}"
export GCS_BUCKET="${GCS_BUCKET:-gs://wildfireguardian-isef-data}"
export GCP_REGION="${GCP_REGION:-us-central1}"
export GCP_ZONE="${GCP_ZONE:-us-central1-a}"
export VM_NAME="${VM_NAME:-wfg-compute-spot}"

cmd="${1:-}"

if [[ -z "$cmd" ]]; then
  echo "Usage: $0 [--init-local | --launch-vm [machine-type] | --stop-vm]"
  exit 1
fi

ensure_gcloud() {
  if ! command -v gcloud >/dev/null 2>&1; then
    if [[ -x "$HOME/google-cloud-sdk/bin/gcloud" ]]; then
      export PATH="$HOME/google-cloud-sdk/bin:$PATH"
      return
    fi
    echo "[wfg-cloud] gcloud CLI not found. Installing official Google Cloud CLI..."
    if command -v brew >/dev/null 2>&1; then
      brew install --cask google-cloud-sdk
    else
      curl -fsSL https://sdk.cloud.google.com | bash -s -- --disable-prompts --install-dir="$HOME"
      export PATH="$HOME/google-cloud-sdk/bin:$PATH"
      if ! grep -q 'google-cloud-sdk/path.zsh.inc' "$HOME/.zshrc" 2>/dev/null; then
        echo 'source "$HOME/google-cloud-sdk/path.zsh.inc"' >> "$HOME/.zshrc"
      fi
    fi
  fi
}

case "$cmd" in
  --init-local)
    ensure_gcloud
    echo "[wfg-cloud] Authenticating with Google Cloud..."
    gcloud auth login
    gcloud auth application-default login

    echo "[wfg-cloud] Creating or selecting project: ${GCP_PROJECT_ID} (${GCP_PROJECT_NAME})..."
    if ! gcloud projects describe "${GCP_PROJECT_ID}" >/dev/null 2>&1; then
      gcloud projects create "${GCP_PROJECT_ID}" --name="${GCP_PROJECT_NAME}"
    else
      echo "[wfg-cloud] Project ${GCP_PROJECT_ID} already exists."
    fi
    gcloud config set project "${GCP_PROJECT_ID}"
    gcloud config set compute/region "${GCP_REGION}"
    gcloud config set compute/zone "${GCP_ZONE}"

    echo ""
    echo "================================================================"
    echo "NEXT STEP (1-time browser action before enabling APIs/bucket):"
    echo "1. Verify your monthly Cloud credits at:"
    echo "   https://aistudio.google.com/billing  or  https://me.developers.google.com/benefits"
    echo "2. Link your Cloud Billing account to project '${GCP_PROJECT_ID}' at:"
    echo "   https://console.cloud.google.com/billing/linkedaccount?project=${GCP_PROJECT_ID}"
    echo "3. Set monthly budget alerts (USD 15 / 30 / 40 or KRW 20,000 / 40,000 / 55,000) at:"
    echo "   https://console.cloud.google.com/billing/budgets"
    echo "================================================================"
    read -r -p "Press Enter once billing is linked to enable Compute + Storage APIs and create ${GCS_BUCKET}..."

    gcloud auth application-default set-quota-project "${GCP_PROJECT_ID}" || true
    gcloud services enable compute.googleapis.com storage.googleapis.com
    if ! gcloud storage buckets describe "${GCS_BUCKET}" >/dev/null 2>&1; then
      gcloud storage buckets create "${GCS_BUCKET}" \
        --location="${GCP_REGION}" \
        --uniform-bucket-level-access
      echo "[wfg-cloud] Created bucket ${GCS_BUCKET}"
    else
      echo "[wfg-cloud] Bucket ${GCS_BUCKET} already exists."
    fi
    echo "[wfg-cloud] Initialization complete."
    ;;

  --finish-setup)
    ensure_gcloud
    gcloud config set project "${GCP_PROJECT_ID}"
    gcloud auth application-default set-quota-project "${GCP_PROJECT_ID}" || true

    LINKED_BA="$(gcloud billing projects describe "${GCP_PROJECT_ID}" --format='value(billingAccountName)' 2>/dev/null || true)"
    if [[ -z "${LINKED_BA}" ]]; then
      echo "[wfg-cloud] Checking your active Cloud Billing accounts..."
      OPEN_ACCOUNTS="$(gcloud billing accounts list --filter='open=true' --format='value(ACCOUNT_ID)')"
      COUNT="$(printf '%s\n' "${OPEN_ACCOUNTS}" | sed '/^$/d' | wc -l | tr -d ' ')"
      if [[ "${COUNT}" -eq 1 ]]; then
        BA_ID="$(printf '%s\n' "${OPEN_ACCOUNTS}" | head -n 1)"
        echo "[wfg-cloud] Linking open billing account ${BA_ID} to ${GCP_PROJECT_ID}..."
        gcloud billing projects link "${GCP_PROJECT_ID}" --billing-account="${BA_ID}"
      elif [[ "${COUNT}" -gt 1 ]]; then
        echo "[wfg-cloud] Multiple open billing accounts found:"
        gcloud billing accounts list --filter='open=true'
        read -r -p "Enter the ACCOUNT_ID to link (e.g. 01XXXX-XXXXXX-XXXXXX): " BA_ID
        gcloud billing projects link "${GCP_PROJECT_ID}" --billing-account="${BA_ID}"
      else
        echo "[wfg-cloud] No open billing account visible to CLI yet. Link it in browser first:"
        echo "  https://console.cloud.google.com/billing/linkedaccount?project=${GCP_PROJECT_ID}"
        exit 1
      fi
    else
      echo "[wfg-cloud] Billing already linked (${LINKED_BA})."
    fi

    echo "[wfg-cloud] Enabling Cloud Storage API and creating ${GCS_BUCKET}..."
    gcloud services enable storage.googleapis.com
    if ! gcloud storage buckets describe "${GCS_BUCKET}" >/dev/null 2>&1; then
      gcloud storage buckets create "${GCS_BUCKET}" \
        --location="${GCP_REGION}" \
        --uniform-bucket-level-access
      echo "[wfg-cloud] Created bucket ${GCS_BUCKET}"
    else
      echo "[wfg-cloud] Bucket ${GCS_BUCKET} already exists."
    fi

    echo "[wfg-cloud] Enabling Compute Engine API (can take 30-60s after linking billing)..."
    if gcloud services enable compute.googleapis.com; then
      gcloud config set compute/region "${GCP_REGION}"
      gcloud config set compute/zone "${GCP_ZONE}"
      echo "[wfg-cloud] Compute Engine enabled and configured (${GCP_ZONE})."
    else
      echo ""
      echo "[wfg-cloud] Storage bucket ${GCS_BUCKET} is READY, while Compute Engine needs 1 click in Console"
      echo "(AI Studio Prepay billing accounts sometimes require accepting Postpay/Compute terms in browser):"
      echo "  https://console.cloud.google.com/apis/library/compute.googleapis.com?project=${GCP_PROJECT_ID}"
    fi
    echo "[wfg-cloud] Initialization complete."
    ;;

  --launch-vm)
    ensure_gcloud
    MACHINE_TYPE="${2:-e2-standard-16}"
    gcloud config set project "${GCP_PROJECT_ID}" >/dev/null
    echo "[wfg-cloud] Launching Spot VM '${VM_NAME}' (${MACHINE_TYPE}) in ${GCP_ZONE}..."
    gcloud compute instances create "${VM_NAME}" \
      --zone="${GCP_ZONE}" \
      --machine-type="${MACHINE_TYPE}" \
      --provisioning-model=SPOT \
      --instance-termination-action=STOP \
      --image-family=ubuntu-2404-lts-amd64 \
      --image-project=ubuntu-os-cloud \
      --boot-disk-size=100GB \
      --scopes=https://www.googleapis.com/auth/devstorage.read_write \
      --metadata=startup-script='#!/bin/bash
set -e
apt-get update -y
apt-get install -y python3-pip python3-venv git rsync tmux
cat << "EOF" > /usr/local/bin/wfg-run-and-shutdown
#!/bin/bash
# Runs a command and automatically powers off the VM 15 minutes after completion
"$@"
STATUS=$?
echo "[wfg-cloud] Command exited with status $STATUS. Scheduling auto-shutdown in 15 minutes (run sudo shutdown -c to cancel)."
sudo shutdown -h +15
exit $STATUS
EOF
chmod +x /usr/local/bin/wfg-run-and-shutdown
'
    echo "[wfg-cloud] Spot VM launched. Connect with:"
    echo "  gcloud compute ssh ${VM_NAME} --zone=${GCP_ZONE}"
    echo "[wfg-cloud] Run heavy jobs with auto-shutdown safety via:"
    echo "  wfg-run-and-shutdown python3 scripts/<your_script>.py"
    ;;

  --stop-vm)
    ensure_gcloud
    gcloud compute instances stop "${VM_NAME}" --zone="${GCP_ZONE}"
    ;;

  *)
    echo "Unknown command: $cmd"
    echo "Usage: $0 [--init-local | --launch-vm [machine-type] | --stop-vm]"
    exit 1
    ;;
esac
