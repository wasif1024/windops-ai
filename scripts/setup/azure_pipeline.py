#!/usr/bin/env python3
"""Create the Azure DevOps pipeline's identity in Azure, once (docs/azure-devops.md).

    make azure-pipeline-identity

Azure DevOps shows the issuer and subject when you create the windops-staging service connection
with "Workload identity federation (manual)". Put them in .env as AZURE_PIPELINE_ISSUER and
AZURE_PIPELINE_SUBJECT, or pass --issuer and --subject. New connections use Entra's issuer,
https://login.microsoftonline.com/<tenant>/v2.0, with a /eid1/... subject; older ones used
https://vstoken.dev.azure.com/<organization> with sc://<organization>/<project>/<connection>.
Both are accepted. This makes, with your az login:

- a user-assigned managed identity, id-windops-pipeline, in rg-windops-pipeline: both free;
- a federated credential that trusts only that service connection, so no secret exists anywhere;
- Contributor on the subscription, to create the resources;
- Role Based Access Control Administrator, with a condition: it may grant and remove only the
  built-in roles the Bicep uses, so the pipeline can never make anyone an Owner.

It prints the values to paste back into the service connection and the windops-staging variable
group. It asks before creating anything.

When the Bicep grants a new role, the condition must name it too, or the deploy is refused:

    make azure-pipeline-roles

rewrites the condition from the roles the Bicep uses now, again only after asking.
"""

import argparse
import json
import re
import sys
import tempfile
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from scripts.lib import settings
from scripts.setup.azure_deploy import AzureError, az, az_json, confirm

REPOSITORY = Path(__file__).resolve().parents[2]
BICEP = REPOSITORY / "infrastructure" / "azure" / "bicep"
GROUP = "rg-windops-pipeline"
IDENTITY = "id-windops-pipeline"
CONTRIBUTOR = "b24988ac-6180-42a0-ab88-20f7382dd24c"
RBAC_ADMINISTRATOR = "f58310d9-a9f6-439a-9e8d-f62e7b41a168"
GUID = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
ISSUER = re.compile(
    rf"^https://(?:vstoken\.dev\.azure\.com/{GUID}/?"
    rf"|login\.microsoftonline\.com/(?P<tenant>{GUID})/v2\.0)$"
)
SUBJECT = re.compile(
    rf"^(?:sc://[^/\s]+/[^/\s]+/[^/\s]+"
    rf"|/eid1/c/pub/t/[\w-]+/a/[\w-]+/sc/{GUID}/{GUID})$"
)


def federation(issuer: str, subject: str, tenant: str) -> tuple[str, str]:
    """The issuer and subject, checked: an Entra issuer must be this subscription's tenant."""
    issuer, subject = issuer.strip(), subject.strip()
    match = ISSUER.match(issuer)
    if not match:
        raise AzureError(f"Not an Azure DevOps issuer: {issuer}")
    if not SUBJECT.match(subject):
        raise AzureError(f"Not a service connection subject: {subject}")
    if match["tenant"] and match["tenant"] != tenant:
        raise AzureError(f"The issuer's tenant is {match['tenant']}, the subscription's {tenant}")
    return (issuer if match["tenant"] else issuer.rstrip("/")), subject


def bicep_roles() -> list[str]:
    """Every built-in role the Bicep grants, so the pipeline may grant those and no others."""
    source = "\n".join(path.read_text() for path in sorted(BICEP.rglob("*.bicep")))
    found = re.findall(r"'([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})'", source)
    return sorted(set(found))


def assignment_condition(roles: Sequence[str]) -> str:
    """Azure's ABAC condition: role assignments are written and deleted only for these roles."""
    allowed = ", ".join(roles)
    return (
        "((!(ActionMatches{'Microsoft.Authorization/roleAssignments/write'})) OR "
        "(@Request[Microsoft.Authorization/roleAssignments:RoleDefinitionId] "
        f"ForAnyOfAnyValues:GuidEquals {{{allowed}}})) AND "
        "((!(ActionMatches{'Microsoft.Authorization/roleAssignments/delete'})) OR "
        "(@Resource[Microsoft.Authorization/roleAssignments:RoleDefinitionId] "
        f"ForAnyOfAnyValues:GuidEquals {{{allowed}}}))"
    )


def with_condition(assignment: dict[str, Any], roles: Sequence[str]) -> dict[str, Any]:
    """The role assignment, its condition naming exactly these roles."""
    return {**assignment, "condition": assignment_condition(roles), "conditionVersion": "2.0"}


def refresh_roles(subscription: str) -> int:
    """Let the pipeline grant exactly the roles the Bicep uses now, and no others."""
    principal = az("identity", "show", "--name", IDENTITY, "--resource-group", GROUP,
                   "--subscription", subscription, "--query", "principalId",
                   "--output", "tsv")  # fmt: skip
    scope = f"/subscriptions/{subscription}"
    found = az_json("role", "assignment", "list", "--assignee", principal, "--role",
                    RBAC_ADMINISTRATOR, "--scope", scope)  # fmt: skip
    if len(found) != 1:
        raise AzureError(
            f"Expected one Role Based Access Control Administrator, found {len(found)}"
        )
    roles = bicep_roles()
    current = set(re.findall(GUID, found[0].get("condition") or ""))
    added, removed = sorted(set(roles) - current), sorted(current - set(roles))
    if not added and not removed:
        print(f"{IDENTITY} may already grant exactly the {len(roles)} roles the Bicep uses")
        return 0
    print(
        f"{IDENTITY} may then also grant {added or 'nothing more'}, and no longer {removed or '-'}"
    )
    confirm("Change the condition?")
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as file:
        json.dump(with_condition(found[0], roles), file)
    try:
        az("role", "assignment", "update", "--role-assignment", f"@{file.name}", "--output", "none")
    finally:
        Path(file.name).unlink()
    print(f"{IDENTITY} may grant the {len(roles)} roles the Bicep uses")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--issuer", help="from the service connection (or AZURE_PIPELINE_ISSUER)")
    parser.add_argument("--subject", help="from the service connection (or AZURE_PIPELINE_SUBJECT)")
    parser.add_argument("--refresh-roles", action="store_true",
                        help="rewrite the role-granting condition from the Bicep")  # fmt: skip
    arguments = parser.parse_args(argv)
    if arguments.refresh_roles:
        try:
            settings.load()
            return refresh_roles(settings.get("AZURE_SUBSCRIPTION_ID"))
        except (AzureError, RuntimeError) as error:
            print(error, file=sys.stderr)
            return 1
    try:
        values = settings.load()
        subscription = settings.get("AZURE_SUBSCRIPTION_ID")
        issuer = arguments.issuer or values.get("AZURE_PIPELINE_ISSUER") or ""
        subject = arguments.subject or values.get("AZURE_PIPELINE_SUBJECT") or ""
        if not issuer or not subject:
            raise AzureError("Set AZURE_PIPELINE_ISSUER and AZURE_PIPELINE_SUBJECT in .env")
        tenant = az("account", "show", "--subscription", subscription, "--query", "tenantId",
                    "--output", "tsv")  # fmt: skip
        issuer, subject = federation(issuer, subject, tenant)
        location = values.get("AZURE_LOCATION") or "swedencentral"
        scope = f"/subscriptions/{subscription}"
        print(f"This creates {IDENTITY} in {GROUP} ({location}), free, trusting only")
        print(f"{subject}, with Contributor and limited role granting on {scope}.")
        confirm("Create it?")
        az(
            "group", "create", "--name", GROUP, "--location", location,
            "--subscription", subscription, "--tags", "project=windops", "--output", "none",
        )  # fmt: skip
        identity = az_json("identity", "create", "--name", IDENTITY, "--resource-group", GROUP,
                           "--subscription", subscription, "--tags", "project=windops")  # fmt: skip
        az("identity", "federated-credential", "create", "--name", "azure-devops",
           "--identity-name", IDENTITY, "--resource-group", GROUP, "--subscription", subscription,
           "--issuer", issuer, "--subject", subject,
           "--audiences", "api://AzureADTokenExchange", "--output", "none")  # fmt: skip
        principal = identity["principalId"]
        az("role", "assignment", "create", "--assignee-object-id", principal,
           "--assignee-principal-type", "ServicePrincipal", "--role", CONTRIBUTOR,
           "--scope", scope, "--output", "none")  # fmt: skip
        az("role", "assignment", "create", "--assignee-object-id", principal,
           "--assignee-principal-type", "ServicePrincipal", "--role", RBAC_ADMINISTRATOR,
           "--scope", scope, "--condition", assignment_condition(bicep_roles()),
           "--condition-version", "2.0", "--output", "none")  # fmt: skip
        operator = az("ad", "signed-in-user", "show", "--query", "id", "--output", "tsv")
        print("\nIn the service connection, enter:")
        print(json.dumps({"Subscription ID": subscription, "Service Principal Id (client ID)":
                          identity["clientId"], "Tenant ID": tenant}, indent=2))  # fmt: skip
        print("\nIn the windops-staging variable group, add:")
        variables = {
            "AZURE_SUBSCRIPTION_ID": subscription,
            "AZURE_OPERATOR_OBJECT_ID": operator,
            "AZURE_PIPELINE_PRINCIPAL_ID": principal,
        }
        print(json.dumps(variables, indent=2))
        return 0
    except (AzureError, RuntimeError) as error:
        print(error, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
