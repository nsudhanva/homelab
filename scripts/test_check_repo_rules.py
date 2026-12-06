import importlib.util
import tempfile
import textwrap
import unittest
from pathlib import Path

SPEC = importlib.util.spec_from_file_location(
    "check_repo_rules", Path(__file__).with_name("check-repo-rules.py")
)
assert SPEC and SPEC.loader
rules = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(rules)

COREFILE = textwrap.dedent(
    """\
    apiVersion: v1
    kind: ConfigMap
    metadata:
      name: tailscale-dns
    data:
      Corefile: |
        template IN A {
            match "^(good)[.]sudhanva[.]me[.]$"
        }
    """
)
HOMER = 'apiVersion: v1\nkind: ConfigMap\ndata:\n  config.yml: |\n    url: "https://good.sudhanva.me"\n'
RESOURCES = """
          securityContext:
            allowPrivilegeEscalation: false
            capabilities: {drop: [ALL]}
          resources:
            requests: {cpu: 10m, memory: 16Mi}
            limits: {cpu: 100m, memory: 64Mi}"""


def deployment(image: str = "nginx:1.29.0", resources: str = RESOURCES) -> str:
    return (
        textwrap.dedent(
            f"""\
        apiVersion: apps/v1
        kind: Deployment
        metadata:
          name: web
        spec:
          template:
            spec:
              containers:
                - name: web
                  image: {image}"""
        )
        + resources
        + "\n"
    )


def route(host: str, gateway: str = "tailscale-gateway") -> str:
    return textwrap.dedent(
        f"""\
        apiVersion: gateway.networking.k8s.io/v1
        kind: HTTPRoute
        metadata:
          name: web
        spec:
          parentRefs:
            - name: {gateway}
              namespace: tailscale
          hostnames:
            - {host}
        """
    )


class RuleTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.write("infrastructure/tailscale-dns/configmap.yaml", COREFILE)
        self.write("apps/homer/configmap.yaml", HOMER)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def write(self, name: str, text: str) -> None:
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    def errors(self, rule) -> list[str]:
        files = [
            str(p.relative_to(self.root)) for p in self.root.rglob("*") if p.is_file()
        ]
        return rule(self.root, files)

    def test_clean_repo_passes(self) -> None:
        self.write("apps/web/deployment.yaml", deployment())
        self.write("apps/web/httproute.yaml", route("good.sudhanva.me"))
        self.assertEqual(
            rules.check(
                self.root,
                [
                    str(p.relative_to(self.root))
                    for p in self.root.rglob("*")
                    if p.is_file()
                ],
            ),
            [],
        )

    def test_multiple_documents(self) -> None:
        self.write("apps/web/all.yaml", deployment() + "---\n" + deployment())
        self.assertTrue(self.errors(rules.one_resource_per_file))

    def test_yaml_comment(self) -> None:
        self.write("apps/web/deployment.yaml", "# why\n" + deployment())
        self.assertTrue(self.errors(rules.no_yaml_comments))

    def test_hash_inside_block_scalar_is_not_a_comment(self) -> None:
        self.write(
            "apps/web/configmap.yaml",
            "apiVersion: v1\nkind: ConfigMap\ndata:\n  run.sh: |\n    # shell comment\n    echo '#x'\n",
        )
        self.assertEqual(self.errors(rules.no_yaml_comments), [])

    def test_plain_secret(self) -> None:
        self.write(
            "apps/web/secret.yaml",
            "apiVersion: v1\nkind: Secret\nstringData:\n  a: b\n",
        )
        self.assertTrue(self.errors(rules.secrets_come_from_vault))

    def test_service_account_token_secret_is_allowed(self) -> None:
        self.write(
            "apps/web/secret.yaml",
            "apiVersion: v1\nkind: Secret\ntype: kubernetes.io/service-account-token\n",
        )
        self.assertEqual(self.errors(rules.secrets_come_from_vault), [])

    def test_external_secret_must_use_vault(self) -> None:
        self.write(
            "apps/web/external-secret.yaml",
            "apiVersion: external-secrets.io/v1\nkind: ExternalSecret\nspec:\n"
            "  secretStoreRef: {kind: SecretStore, name: other}\n",
        )
        self.assertTrue(self.errors(rules.secrets_come_from_vault))

    def test_missing_limits(self) -> None:
        self.write("apps/web/deployment.yaml", deployment(resources=""))
        self.assertEqual(len(self.errors(rules.workloads_set_resources)), 4)

    def test_unhardened_container(self) -> None:
        self.write(
            "apps/web/deployment.yaml",
            deployment(resources="\n          resources: {}"),
        )
        self.assertTrue(self.errors(rules.containers_drop_privileges))

    def test_lettered_step(self) -> None:
        self.write(
            "docs/src/content/docs/how-to/x.md", "### Step 4a: more\nSee `Step 4b`.\n"
        )
        self.assertEqual(len(self.errors(rules.docs_follow_structure)), 1)

    def test_cronjob_without_suspend(self) -> None:
        self.write(
            "apps/web/cronjob.yaml",
            "apiVersion: batch/v1\nkind: CronJob\nspec:\n  schedule: '* * * * *'\n",
        )
        self.assertTrue(self.errors(rules.cronjobs_declare_suspend))

    def test_unpinned_images(self) -> None:
        self.write("apps/a/deployment.yaml", deployment("nginx"))
        self.write("apps/b/deployment.yaml", deployment("docker.io/nginx:latest"))
        self.write(
            "apps/c/deployment.yaml", deployment("ghcr.io/nsudhanva/homelab-x:latest")
        )
        self.write("apps/d/deployment.yaml", deployment("localhost:5000/nginx"))
        self.assertEqual(len(self.errors(rules.images_are_pinned)), 3)

    def test_route_must_resolve_and_be_on_dashboard(self) -> None:
        self.write("apps/web/httproute.yaml", route("new.sudhanva.me"))
        self.assertEqual(len(self.errors(rules.httproutes_are_reachable)), 2)

    def test_route_must_use_tailscale_gateway(self) -> None:
        self.write("apps/web/httproute.yaml", route("good.sudhanva.me", "envoy"))
        self.assertTrue(self.errors(rules.httproutes_are_reachable))

    def test_ingress_is_rejected(self) -> None:
        self.write(
            "apps/web/ingress.yaml", "apiVersion: networking.k8s.io/v1\nkind: Ingress\n"
        )
        self.assertTrue(self.errors(rules.httproutes_are_reachable))

    def test_numbered_list_in_docs(self) -> None:
        self.write(
            "docs/src/content/docs/how-to/x.md", "1. first\n```\n1. in code\n```\n"
        )
        self.assertEqual(len(self.errors(rules.docs_follow_structure)), 1)

    def test_docs_outside_divio_sections(self) -> None:
        self.write("docs/src/content/docs/notes/x.md", "text\n")
        self.assertTrue(self.errors(rules.docs_follow_structure))

    def test_terraform_secrets(self) -> None:
        self.write(
            "terraform/tailscale/key.tf", 'resource "tailscale_tailnet_key" "k" {}\n'
        )
        self.write("terraform/tailscale/terraform.tfstate", "{}")
        self.assertEqual(len(self.errors(rules.terraform_keeps_secrets_out)), 2)

    def test_python_project_stack(self) -> None:
        self.write(
            "apps/py/pyproject.toml",
            '[project]\nname = "py"\n[dependency-groups]\ndev = ["ruff>=0.17", "pytest"]\n',
        )
        self.assertEqual(len(self.errors(rules.python_projects_use_stack)), 2)


if __name__ == "__main__":
    unittest.main()
