---
title: Component Version Matrix
description: The pinned version of each component, for example K3s, ArgoCD, Envoy Gateway, and Vault, and the file that sets it.
keywords:
  - k3s version
  - kubernetes version
  - argocd version
  - envoy gateway version
  - helm chart versions
  - kubernetes component versions
---

Keep these versions aligned when you upgrade a component.

:::note

Before you change a pinned version, find the latest stable release.

:::

- K3s: `v1.37.3+k3s1` in `ansible/group_vars/all.yaml`
- Kubernetes: `v1.37.3` from K3s
- kubeconform: `v0.8.0` in `scripts/run-kubeconform.sh` (validates against Kubernetes `1.37.0`)
- Terraform: `1.17.3` in `.github/workflows/tailscale.yaml` (`>= 1.16.0, < 2.0.0` in `terraform/tailscale/versions.tf`)
- Tailscale Terraform provider: `0.30.0` in `terraform/tailscale/.terraform.lock.hcl` (`~> 0.30.0`)
- containerd: bundled with K3s. The repository does not pin it. `kubectl get nodes -o wide` shows the running version
- Host OS: Ubuntu 26.04 LTS. The repository does not pin the point release. `kubectl get nodes -o wide` shows it
- CNI: Flannel (K3s built-in)
- Storage: Local-Path Provisioner (data path `/home/k3s-storage`)
- ArgoCD: `v3.6.7` in `bootstrap/argocd/kustomization.yaml`
- ArgoCD Image Updater chart: `1.5.3` in `infrastructure/argocd-image-updater/argocd-image-updater.yaml`
- Tailscale Operator: `1.106.6` in `infrastructure/tailscale/tailscale-operator.yaml`
- Envoy Gateway: `v1.10.1` chart and `docker.io/envoyproxy/gateway:v1.10.1` controller image in `infrastructure/envoy-gateway/envoy-gateway.yaml` (the chart's bundled CRDs are off)
- Kubescape Operator chart: `1.43.0` in `infrastructure/kubescape/kubescape.yaml`
- Gateway API CRDs: `v1.6.3` in `infrastructure/gateway-api-crds/gateway-api-crds.yaml`
- Envoy Gateway CRDs: `v1.10.1` in `infrastructure/envoy-gateway-crds/`
- cert-manager: `v1.22.0` in `infrastructure/cert-manager/cert-manager.yaml`
- ExternalDNS chart: `1.24.0` in `infrastructure/external-dns/external-dns.yaml`
- External Secrets CRDs: `v3.0.0` in `infrastructure/external-secrets-crds/`
- External Secrets chart: `3.0.0` in `infrastructure/external-secrets/external-secrets.yaml`
- kube-prometheus-stack chart: `96.9.1` in `infrastructure/prometheus/prometheus.yaml`
- Prometheus Operator CRDs chart: `34.0.0` in `infrastructure/prometheus-operator-crds/prometheus-operator-crds.yaml`
- Metrics Server chart: `3.14.0` in `infrastructure/metrics-server/metrics-server.yaml`
- Vault chart: `0.35.0` in `infrastructure/vault/vault.yaml`
- NVIDIA GPU Operator: `v26.7.3` in `infrastructure/gpu/gpu-operator.yaml`
- System Upgrade Controller: `v0.21.1` release manifests in `infrastructure/system-upgrade-controller/kustomization.yaml`
- System Upgrade Controller kubectl Job image: `rancher/kubectl:v1.36.2` in `infrastructure/system-upgrade-controller/kustomization.yaml`
- K3s upgrade Plan target: `v1.37.3+k3s1` in `infrastructure/system-upgrade-controller/k3s-upgrade-plan.yaml`
- CoreDNS: `1.15.0` in `infrastructure/tailscale-dns/deployment.yaml`
- tailscale-dns updater: `alpine:3.25.1` in `infrastructure/tailscale-dns/cronjob-updater.yaml`, which downloads kubectl `v1.37.3` at run time
- curl helper: `curlimages/curl:8.24.0` in `apps/llama/deployment.yaml` (init container `download-model`), and `curlimages/curl:8.23.0` in `apps/technitium/job-sync.yaml`
- Homer: `v26.12.2` in `apps/homer/deployment.yaml`
- Headlamp: `v0.46.0` in `apps/headlamp/deployment.yaml`
- Technitium DNS Server: `15.6.2` in `apps/technitium/deployment.yaml`
- Home Assistant: `2026.12.3` in `apps/home-assistant/deployment.yaml`
- llama.cpp (Gemma 4): `server-cuda` in `apps/llama/deployment.yaml`
- Jellyfin: `latest`, pinned by digest in `apps/jellyfin/.argocd-source-app-jellyfin.yaml` (ArgoCD Image Updater). This override replaces the `12.4` tag in the base manifest `apps/jellyfin/deployment.yaml`
- Gluetun: `v3.41.3` in `apps/qbittorrent/deployment.yaml`
- qBittorrent: `5.3.1` in `apps/qbittorrent/deployment.yaml`
- Prowlarr: `3.1.0.5799-ls173` in `apps/prowlarr/deployment.yaml`
- Sonarr: `4.0.20.3014-ls10` in `apps/sonarr/deployment.yaml`
- Radarr: `7.0.3.10918-ls331` in `apps/radarr/deployment.yaml`
- Bazarr: `v1.6.3-ls377` in `apps/bazarr/deployment.yaml`
- Seerr: `v3.5.2` in `apps/seerr/deployment.yaml`
- Filebrowser: `v2.63.23` in `apps/filebrowser/deployment.yaml`
- Alertmanager and Prometheus: the versions that kube-prometheus-stack `96.9.1` ships. The repository does not pin them separately
- Actual Budget: `26.12.0-alpine` in `apps/actual-budget/deployment.yaml`
- Gmail Classifier: `0.1.0` in `apps/gmail-classifier/pyproject.toml`
- Drive Organizer: `0.1.0` in `apps/drive-organizer/pyproject.toml`
- Actual Classifier: `0.1.0` in `apps/actual-classifier/pyproject.toml`
- Alert Summarizer: `0.1.0` in `apps/alert-summarizer/pyproject.toml`
- homelab-ai library: `0.2.0` in `packages/homelab-ai/pyproject.toml`
- Astro: `7.5.2` in `docs/package.json`
- Starlight: `0.43.3` in `docs/package.json`
