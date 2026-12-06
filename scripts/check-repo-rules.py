#!/usr/bin/env python3
"""Fail when the repository breaks a rule that a machine can check.

Each rule is a function that returns a list of error strings. The rules replace
prose instructions, so an error message must say what to do, not only what is wrong.
"""

import re
import sys
import tomllib
from collections.abc import Callable, Iterator
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
MANIFEST_DIRS = ("apps", "infrastructure", "bootstrap")
YAML_DIRS = (*MANIFEST_DIRS, "ansible", ".github")
NON_MANIFESTS = {"app.yaml", "catalog.yaml", "accounts.yaml"}
WORKLOADS = {"Deployment", "StatefulSet", "DaemonSet", "Job", "CronJob"}
DOC_SECTIONS = {"tutorials", "how-to", "reference", "explanation"}
OWN_IMAGES = "ghcr.io/nsudhanva/"
GATEWAY = {"name": "tailscale-gateway", "namespace": "tailscale"}
DOMAIN = "sudhanva.me"
FORBIDDEN_TF_RESOURCES = ("tailscale_oauth_client", "tailscale_tailnet_key")
FORBIDDEN_TRACKED = (".tfstate", ".tfplan", ".tfvars")
NUMBERED_ITEM = re.compile(r"^\s*\d+[.)]\s")
LETTERED_STEP = re.compile(r"\bStep \d+[a-z]\b")
UNHARDENED = {
    ("apps/bazarr/deployment.yaml", "bazarr"),
    ("apps/docs/deployment.yaml", "docs"),
    ("apps/filebrowser/deployment.yaml", "filebrowser"),
    ("apps/headlamp/deployment.yaml", "headlamp"),
    ("apps/home-assistant/deployment.yaml", "home-assistant"),
    ("apps/homer/deployment.yaml", "homer"),
    ("apps/jellyfin/deployment.yaml", "jellyfin"),
    ("apps/llama/deployment.yaml", "download-model"),
    ("apps/llama/deployment.yaml", "llama-server"),
    ("apps/prowlarr/deployment.yaml", "prowlarr"),
    ("apps/qbittorrent/deployment.yaml", "gluetun"),
    ("apps/qbittorrent/deployment.yaml", "qbittorrent"),
    ("apps/radarr/deployment.yaml", "radarr"),
    ("apps/seerr/deployment.yaml", "seerr"),
    ("apps/sonarr/deployment.yaml", "sonarr"),
    ("apps/technitium/deployment.yaml", "technitium"),
    ("apps/technitium/job-sync.yaml", "sync"),
    ("infrastructure/tailscale-dns/cronjob-updater.yaml", "updater"),
    ("infrastructure/tailscale-dns/deployment.yaml", "coredns"),
}
FENCE = re.compile(r"^\s*(```|~~~)")

Rule = Callable[[Path, list[str]], list[str]]


def yaml_files(root: Path, files: list[str], dirs: tuple[str, ...]) -> Iterator[Path]:
    for name in files:
        if name.endswith((".yaml", ".yml")) and name.split("/", 1)[0] in dirs:
            path = root / name
            if path.is_file():
                yield path


def manifests(root: Path, files: list[str]) -> Iterator[tuple[Path, dict]]:
    for path in yaml_files(root, files, MANIFEST_DIRS):
        if path.name in NON_MANIFESTS or path.name.startswith(".argocd-source"):
            continue
        for doc in yaml.safe_load_all(path.read_text()):
            if isinstance(doc, dict) and "kind" in doc:
                yield path, doc


def rel(root: Path, path: Path) -> str:
    return str(path.relative_to(root))


def one_resource_per_file(root: Path, files: list[str]) -> list[str]:
    errors = []
    for path in yaml_files(root, files, MANIFEST_DIRS):
        docs = [d for d in yaml.safe_load_all(path.read_text()) if d is not None]
        if len(docs) > 1:
            errors.append(
                f"{rel(root, path)}: has {len(docs)} YAML documents. "
                "Put each resource in its own file (deployment.yaml, service.yaml, ...)"
            )
    return errors


def comment_positions(text: str) -> Iterator[int]:
    """Yield the line numbers of YAML comments, ignoring '#' inside scalars."""
    spans = []
    for token in yaml.scan(text):
        if isinstance(token, yaml.ScalarToken):
            spans.append((token.start_mark.index, token.end_mark.index))
    spans.sort()
    span_index = 0
    for match in re.finditer(r"(^|[ \t])#", text, re.MULTILINE):
        pos = match.end() - 1
        while span_index < len(spans) and spans[span_index][1] <= pos:
            span_index += 1
        inside = span_index < len(spans) and spans[span_index][0] <= pos
        if not inside:
            yield text.count("\n", 0, pos) + 1


def no_yaml_comments(root: Path, files: list[str]) -> list[str]:
    errors = []
    for path in yaml_files(root, files, YAML_DIRS):
        for line in comment_positions(path.read_text()):
            errors.append(
                f"{rel(root, path)}:{line}: YAML comment. "
                "Remove it; explain the change in docs/ or in the commit message"
            )
    return errors


def secrets_come_from_vault(root: Path, files: list[str]) -> list[str]:
    errors = []
    for path, doc in manifests(root, files):
        kind = doc["kind"]
        if (
            kind == "Secret"
            and doc.get("type") != "kubernetes.io/service-account-token"
        ):
            errors.append(
                f"{rel(root, path)}: Secret manifest. Write the value to Vault, then "
                "add an ExternalSecret that reads it (see apps/*/external-secret*.yaml)"
            )
        if kind == "ExternalSecret":
            ref = doc.get("spec", {}).get("secretStoreRef", {})
            if ref != {"kind": "ClusterSecretStore", "name": "vault"}:
                errors.append(
                    f"{rel(root, path)}: ExternalSecret must use "
                    "secretStoreRef {kind: ClusterSecretStore, name: vault}"
                )
    return errors


def pod_spec(doc: dict) -> dict:
    spec = doc.get("spec", {})
    if doc["kind"] == "CronJob":
        spec = spec.get("jobTemplate", {}).get("spec", {})
    return spec.get("template", {}).get("spec", {})


def workloads_set_resources(root: Path, files: list[str]) -> list[str]:
    errors = []
    for path, doc in manifests(root, files):
        if doc["kind"] not in WORKLOADS:
            continue
        spec = pod_spec(doc)
        for container in spec.get("initContainers", []) + spec.get("containers", []):
            resources = container.get("resources", {})
            for section in ("requests", "limits"):
                for key in ("cpu", "memory"):
                    if key not in resources.get(section, {}):
                        errors.append(
                            f"{rel(root, path)}: container {container.get('name')} "
                            f"has no resources.{section}.{key}"
                        )
    return errors


def containers_drop_privileges(root: Path, files: list[str]) -> list[str]:
    errors = []
    for path, doc in manifests(root, files):
        if doc["kind"] not in WORKLOADS:
            continue
        spec = pod_spec(doc)
        for container in spec.get("initContainers", []) + spec.get("containers", []):
            if (rel(root, path), container.get("name")) in UNHARDENED:
                continue
            context = container.get("securityContext", {})
            dropped = context.get("capabilities", {}).get("drop", [])
            if (
                context.get("allowPrivilegeEscalation") is not False
                or "ALL" not in dropped
            ):
                errors.append(
                    f"{rel(root, path)}: container {container.get('name')} must set "
                    "securityContext.allowPrivilegeEscalation: false and "
                    "capabilities.drop: [ALL]"
                )
    return errors


def cronjobs_declare_suspend(root: Path, files: list[str]) -> list[str]:
    return [
        f"{rel(root, path)}: CronJob must set spec.suspend explicitly (false to run), "
        "so that ArgoCD reverts drift"
        for path, doc in manifests(root, files)
        if doc["kind"] == "CronJob" and "suspend" not in doc.get("spec", {})
    ]


def images_are_pinned(root: Path, files: list[str]) -> list[str]:
    errors = []
    for path, doc in manifests(root, files):
        if doc["kind"] not in WORKLOADS:
            continue
        spec = pod_spec(doc)
        for container in spec.get("initContainers", []) + spec.get("containers", []):
            image = container.get("image", "")
            if image.startswith(OWN_IMAGES):
                continue
            name = image.split("@", 1)[0].rsplit("/", 1)[-1]
            tag = name.split(":", 1)[1] if ":" in name else ""
            if tag in ("", "latest"):
                errors.append(
                    f"{rel(root, path)}: image {image!r} has no fixed tag. "
                    "Pin the latest stable release"
                )
    return errors


def tailnet_hostnames(root: Path) -> tuple[re.Pattern[str] | None, str]:
    corefile = (
        yaml.safe_load(
            (root / "infrastructure/tailscale-dns/configmap.yaml").read_text()
        )
        .get("data", {})
        .get("Corefile", "")
    )
    match = re.search(r'match "([^"]+)"', corefile)
    homer = (root / "apps/homer/configmap.yaml").read_text()
    return (re.compile(match.group(1)) if match else None), homer


def httproutes_are_reachable(root: Path, files: list[str]) -> list[str]:
    errors = []
    dns_match, homer = tailnet_hostnames(root)
    for path, doc in manifests(root, files):
        if doc["kind"] == "Ingress":
            errors.append(
                f"{rel(root, path)}: Ingress. Use an HTTPRoute on the tailscale-gateway"
            )
        if doc["kind"] != "HTTPRoute":
            continue
        for parent in doc.get("spec", {}).get("parentRefs", []):
            if {k: parent.get(k) for k in GATEWAY} != GATEWAY:
                errors.append(
                    f"{rel(root, path)}: parentRef must be "
                    "{name: tailscale-gateway, namespace: tailscale}"
                )
        hosts = [
            h
            for h in doc.get("spec", {}).get("hostnames", [])
            if h.endswith(f".{DOMAIN}")
        ]
        for host in hosts:
            if dns_match is None or not dns_match.match(f"{host}."):
                errors.append(
                    f"{rel(root, path)}: {host} is not in the match list of "
                    "infrastructure/tailscale-dns/configmap.yaml, so it does not resolve"
                )
        on_dashboard = any(f"https://{host}" in homer for host in hosts)
        if hosts and not on_dashboard and path.parent.name != "homer":
            errors.append(
                f"{rel(root, path)}: add https://{hosts[0]} to apps/homer/configmap.yaml"
            )
    return errors


def docs_follow_structure(root: Path, files: list[str]) -> list[str]:
    errors = []
    content = "docs/src/content/docs/"
    for name in files:
        if not name.endswith((".md", ".mdx")) or "node_modules" in name:
            continue
        if name.startswith(content):
            parts = name[len(content) :].split("/")
            if len(parts) > 1 and parts[0] not in DOC_SECTIONS:
                errors.append(
                    f"{name}: put docs pages in one of {sorted(DOC_SECTIONS)} (Divio)"
                )
        path = root / name
        if not path.is_file():
            continue
        fenced = False
        for number, line in enumerate(path.read_text().splitlines(), 1):
            if FENCE.match(line):
                fenced = not fenced
            elif not fenced and NUMBERED_ITEM.match(line):
                errors.append(
                    f"{name}:{number}: numbered list. Use 'Step 1:', 'Step 2:' or headings"
                )
            elif not fenced and LETTERED_STEP.search(re.sub(r"`[^`]*`", "", line)):
                errors.append(
                    f"{name}:{number}: lettered step. Renumber the steps, "
                    "or use a heading without a step number"
                )
    return errors


def terraform_keeps_secrets_out(root: Path, files: list[str]) -> list[str]:
    errors = [
        f"{name}: do not commit Terraform state, plans, or variable files"
        for name in files
        if name.endswith(FORBIDDEN_TRACKED)
    ]
    for name in files:
        if name.startswith("terraform/") and name.endswith(".tf"):
            text = (root / name).read_text()
            for resource in FORBIDDEN_TF_RESOURCES:
                if re.search(rf'resource\s+"{resource}"', text):
                    errors.append(
                        f"{name}: {resource} stores its secret in Terraform state. "
                        "Create it in the Tailscale admin console and keep it in Vault"
                    )
    return errors


def python_projects_use_stack(root: Path, files: list[str]) -> list[str]:
    errors = []
    for name in files:
        parts = name.split("/")
        if len(parts) != 3 or parts[0] not in ("apps", "packages"):
            continue
        if parts[2] != "pyproject.toml":
            continue
        project = (root / name).parent
        data = tomllib.loads((root / name).read_text())
        dev = " ".join(data.get("dependency-groups", {}).get("dev", []))
        for tool in ("ruff", "ty"):
            if not re.search(rf"(^|\s){tool}([<>=~ ]|$)", dev):
                errors.append(f"{name}: add {tool} to [dependency-groups] dev")
        if not (project / "uv.lock").is_file():
            errors.append(f"{rel(root, project)}: run 'uv lock' and commit uv.lock")
    return errors


RULES: list[Rule] = [
    one_resource_per_file,
    no_yaml_comments,
    secrets_come_from_vault,
    workloads_set_resources,
    containers_drop_privileges,
    cronjobs_declare_suspend,
    images_are_pinned,
    httproutes_are_reachable,
    docs_follow_structure,
    terraform_keeps_secrets_out,
    python_projects_use_stack,
]


def tracked_files(root: Path) -> list[str]:
    import subprocess

    result = subprocess.run(
        ["git", "ls-files", "--cached", "--others", "--exclude-standard"],
        cwd=root,
        capture_output=True,
        text=True,
        check=True,
    )
    return result.stdout.splitlines()


def check(root: Path, files: list[str]) -> list[str]:
    return [error for rule in RULES for error in rule(root, files)]


def main() -> int:
    errors = check(ROOT, tracked_files(ROOT))
    for error in errors:
        print(error)
    if errors:
        print(f"\n{len(errors)} repository rule violation(s)")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
