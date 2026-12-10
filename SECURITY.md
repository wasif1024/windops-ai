# Security policy

WindOps AI is a reference platform, and its security controls are part of what it demonstrates. Reports that
show one of them failing are very welcome.

## Reporting a vulnerability

**Please do not open a public issue.** Report it privately through GitHub's
[private vulnerability reporting](https://github.com/wasif1024/windops-ai/security/advisories/new). Include:

- what is affected: the service, route, manifest or document;
- how to reproduce it, against a local cluster from `make dev` if you can;
- what an attacker could gain, such as another tenant's data, an approval without the right permission, or a
  command reaching a turbine.

You can expect an acknowledgement within five working days, and an assessment within fourteen. Confirmed findings
are fixed on `main`, credited to you if you wish, and recorded in the
[findings register](docs/security/findings.md).

## Supported versions

Only the latest commit on `main` is supported. There are no maintained release branches.

## Scope

In scope: the services, the gateway routes, the agents and their MCP tools, the Kubernetes and Azure manifests and
the pipelines in this repository. The [threat model](docs/security/threat-model.md) and the
[penetration test scope](docs/security/penetration-test-scope.md) describe the trust boundaries.

Out of scope: denial of service by volume, findings that need an already compromised cluster administrator, and
issues in third-party software that are not caused by how this project uses it. Report those to their projects.

Never test against an environment you do not own. The platform holds synthetic data only, so a report never needs
real personal data.
