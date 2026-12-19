#!/usr/bin/env bash
set -euo pipefail

# WildfireGuardian Experiment 13 Turnkey Local-to-GCP Spot VM Orchestrator
# Usage:
#   ./scripts/gcp_run_exp13.sh --all              # Step 0 upgrades + GCS sync + GCP Spot VM run + pull results + stop VM
#   ./scripts/gcp_run_exp13.sh --stage-only       # Run Step 0 upgrades + stage sibling caches + upload inputs to GCS
#   ./scripts/gcp_run_exp13.sh --run-remote-only  # Run benchmark on GCP Spot VM using already-uploaded GCS inputs + pull + stop
#   ./scripts/gcp_run_exp13.sh --pull-only        # Pull results_exp13 from GCS to local Mac

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "${ROOT_DIR}"

export GCP_PROJECT_ID="${GCP_PROJECT_ID:-wildfireguardian-isef}"
export GCS_BUCKET="${GCS_BUCKET:-gs://wildfireguardian-isef-data}"
export GCP_ZONE="${GCP_ZONE:-us-central1-a}"
export VM_NAME="${VM_NAME:-wfg-compute-spot}"
export MACHINE_TYPE="${MACHINE_TYPE:-e2-standard-16}"
export WORKERS="${WORKERS:-7}"

MODE="${1:---all}"

stage_and_upload() {
  echo "[exp13-gcp] Step 1/4: Running Step 0 public data upgrades & staging sibling caches..."
  python3 scripts/fetch_exp13_upgrades.py --stage-cloud-bundle --workers 6

  echo "[exp13-gcp] Step 2/4: Packaging clean git-tracked source tree & syncing inputs to ${GCS_BUCKET}..."
  mkdir -p data_exp13
  git archive --format=tar.gz -o data_exp13/exp13_repo.tar.gz HEAD
  gcloud config set project "${GCP_PROJECT_ID}" >/dev/null
  gcloud storage cp data_exp13/exp13_repo.tar.gz "${GCS_BUCKET}/code/exp13_repo.tar.gz"
  rm -f data_exp13/exp13_repo.tar.gz

  python3 scripts/cloud_sync.py --bucket "${GCS_BUCKET}" upload-inputs data_cache data_exp9 data_exp13
}

ensure_vm_running() {
  gcloud config set project "${GCP_PROJECT_ID}" >/dev/null
  STATUS="$(gcloud compute instances describe "${VM_NAME}" --zone="${GCP_ZONE}" --format='value(status)' 2>/dev/null || true)"
  if [[ -z "${STATUS}" ]]; then
    echo "[exp13-gcp] Creating Spot VM ${VM_NAME} (${MACHINE_TYPE}) in ${GCP_ZONE}..."
    ./scripts/gcp_bootstrap.sh --launch-vm "${MACHINE_TYPE}"
  elif [[ "${STATUS}" != "RUNNING" ]]; then
    echo "[exp13-gcp] Starting existing Spot VM ${VM_NAME} (current status: ${STATUS})..."
    gcloud compute instances start "${VM_NAME}" --zone="${GCP_ZONE}" --quiet
  else
    echo "[exp13-gcp] Spot VM ${VM_NAME} is already RUNNING."
  fi

  echo "[exp13-gcp] Waiting for SSH readiness on ${VM_NAME}..."
  for attempt in {1..24}; do
    if gcloud compute ssh "${VM_NAME}" --zone="${GCP_ZONE}" --quiet --command="echo ready" >/dev/null 2>&1; then
      break
    fi
    sleep 5
  done
}

run_remote_benchmark() {
  ensure_vm_running

  stop_vm_cleanup() {
    echo "[exp13-gcp] Stopping Spot VM ${VM_NAME} so zero idle Cloud credits are consumed..."
    gcloud compute instances stop "${VM_NAME}" --zone="${GCP_ZONE}" --quiet || true
  }
  trap stop_vm_cleanup EXIT

  echo "[exp13-gcp] Step 3/4: Provisioning Python venv & running Experiment 13 across ${WORKERS} workers on ${VM_NAME}..."
  gcloud compute ssh "${VM_NAME}" --zone="${GCP_ZONE}" --quiet --ssh-flag="-o ServerAliveInterval=15" --ssh-flag="-o ServerAliveCountMax=40" --ssh-flag="-o TCPKeepAlive=yes" --command="
    set -euo pipefail
    export PATH=\"/snap/bin:\$PATH\"
    export DEBIAN_FRONTEND=noninteractive
    sudo shutdown -c 2>/dev/null || true
    if ! command -v rsync >/dev/null 2>&1 || ! dpkg -s python3-venv libgdal-dev >/dev/null 2>&1; then
      sudo apt-get -o DPkg::Lock::Timeout=180 update -y >/dev/null
      sudo apt-get -o DPkg::Lock::Timeout=180 install -y python3-pip python3-venv curl rsync libgdal-dev >/dev/null
    fi

    WORK=\$HOME/wfg_exp13_run
    mkdir -p \"\$WORK\"
    cd \"\$WORK\"
    gcloud storage cp '${GCS_BUCKET}/code/exp13_repo.tar.gz' ./exp13_repo.tar.gz
    tar -xzf exp13_repo.tar.gz

    if ! .venv/bin/python3 -m pytest --version >/dev/null 2>&1 || ! .venv/bin/python3 -c 'import numpy, scipy, highspy, pyproj, h5py, rasterio, shapely, PIL, requests' >/dev/null 2>&1; then
      echo '[exp13-vm] Building fresh .venv and installing dependencies...'
      rm -rf .venv
      python3 -m venv .venv
      .venv/bin/python3 -m pip --version
      .venv/bin/python3 -m pip install --progress-bar off numpy scipy highspy pyproj h5py rasterio shapely pillow requests pytest
    fi
    source .venv/bin/activate
    .venv/bin/python3 -m pytest --version

    .venv/bin/python3 scripts/cloud_sync.py --bucket '${GCS_BUCKET}' download-inputs data_cache data_exp9 data_exp13
    # Also restore any prior partial results_exp13 checkpoints if resuming after a Spot preemption
    gcloud storage rsync -r '${GCS_BUCKET}/results/results_exp13' ./results_exp13 2>/dev/null || true

    export WFG_CLOUD_STAGE_DIR=\"\$WORK/data_exp13/cloud_stage\"
    .venv/bin/python3 -m pytest tests/test_exp13_unified_protocol.py tests/test_exp11_milp_and_lag_buffer.py tests/test_exp12_lag_and_corridor_math.py -k 'not frozen' -q

    .venv/bin/python3 -u scripts/run_exp13_unified_benchmark.py --workers '${WORKERS}' --write-report
    gcloud storage rsync -r --exclude='_stream_cache/.*' ./results_exp13 '${GCS_BUCKET}/results/results_exp13'
  "

  echo "[exp13-gcp] Step 4/4: Pulling verified results_exp13 back to local Mac..."
  mkdir -p results_exp13
  gcloud storage rsync -r "${GCS_BUCKET}/results/results_exp13" ./results_exp13
  python3 scripts/sync_context.py || true
  echo "[exp13-gcp] Experiment 13 complete. Local results saved under results_exp13/"
}

case "${MODE}" in
  --all)
    stage_and_upload
    run_remote_benchmark
    ;;
  --stage-only)
    stage_and_upload
    ;;
  --run-remote-only)
    run_remote_benchmark
    ;;
  --pull-only)
    mkdir -p results_exp13
    gcloud storage rsync -r "${GCS_BUCKET}/results/results_exp13" ./results_exp13
    ;;
  *)
    echo "Usage: $0 [--all | --stage-only | --run-remote-only | --pull-only]"
    exit 1
    ;;
esac
