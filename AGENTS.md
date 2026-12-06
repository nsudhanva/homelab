# AGENTS.md

A K3s homelab that ArgoCD manages from this repository. A push to `master` changes the live cluster. Run `pre-commit run --all-files` before you commit.

## Ask First

- Any change that the request does not include.
- Deleting PVCs or data, editing `/etc/fstab` or other host files, and node reboots. The node runs the tailnet DNS (Technitium). A node or Technitium outage removes DNS from every tailnet device.
