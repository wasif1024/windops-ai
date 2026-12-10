# Contributing to WindOps AI

Thank you for helping. Bug reports, documentation fixes, fault rules, evaluation scenarios and features are all
welcome. By taking part you agree to follow the [code of conduct](CODE_OF_CONDUCT.md).

## Before you start

- **Small fixes** (typos, documents, a failing test) can go straight to a pull request.
- **Larger changes** (a new service, a change to a contract, an agent or its tools, or anything in the approval
  path) start with an issue, so the design can be agreed first. Decisions that shape the platform are recorded as
  [architecture decision records](docs/adr/README.md).
- **Security issues** are reported privately, as [SECURITY.md](SECURITY.md) describes, never in an issue.

## Set up

You need Docker Desktop, Minikube, kubectl, [uv](https://docs.astral.sh/uv/),
[Buf](https://buf.build/docs/installation/), Node.js 24 and Make. A 16 GB machine runs the whole platform.

```bash
make dev     # checks your tools, starts the cluster, deploys, seeds and serves the console
make check   # lint, formatting, types, contract checks and tests
```

`make help` lists every command, and [Getting started](README.md#getting-started) has more.

## Make the change

1. Branch from the latest `main` as `<type>/<short-description>`, such as `fix/telemetry-duplicate-labels`.
2. Write the change with its tests, including the failure paths.
3. Update the documents it affects.
4. Run `make check`. For a change to prompts, models, tools or agent workflows, also run `make eval`.
5. Commit with [Conventional Commits](https://www.conventionalcommits.org/): `<type>(<scope>): <summary>`, with the
   summary at most 72 characters.

The [coding standards](docs/coding-standards.md) cover naming, Python, service rules and the AI and agent rules in
full.

## Open a pull request

- Keep it to one concern, and give it a title in the commit format: it becomes the commit on `main`.
- Say what changed, why, and how you tested it.
- Make sure no secrets, tokens or personal data appear in code, logs or fixtures.
- CI runs lint, types, tests, the frontend, a dependency audit, an image scan, a secret scan and CodeQL. Every
  check must pass before a merge, which is always a squash.

## Ground rules the platform depends on

These are tested, and a change that weakens one will not be merged:

- Agents recommend; people decide. No agent may submit, reserve parts or approve.
- The platform never sends a command to a turbine.
- Every tenant table keeps row-level security, and the tenant comes only from a verified identity.
- Every claim an agent makes cites evidence a tool returned.
- No real personal or operational data in the repository: everything is synthetic.

## License

By contributing, you agree that your contributions are licensed under the [Apache License 2.0](LICENSE), as
section 5 of the licence describes.
