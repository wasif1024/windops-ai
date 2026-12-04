# ADR 0059: Keycloak signs in to Azure PostgreSQL by its Entra identity, with no password

**Status:** Accepted, 2026-12-04, for Phase 15 step 2. Chosen by the project owner over a password for Keycloak alone.

## Context

On Azure, PostgreSQL takes only Microsoft Entra sign-in: password sign-in is off on the server (ADR 0006). Every
service signs in as its own managed identity, through Workload ID, so no workload is given a database password.

Keycloak signs in to its database with a password locally. Out of the box, its JDBC driver knows no other way. Two
choices:
- turn on password sign-in on the server, for Keycloak's login alone, with the password in Key Vault;
- give Keycloak a way to sign in by Entra.

The first is simpler, but it would make the server accept passwords again, for any login that has one, and add the
only exception to "no password on Azure".

## Decision

**Keycloak signs in by Entra, as every service does.**
- Its image carries Microsoft's `azure-identity-extensions` JDBC plugin, `AzurePostgresqlAuthenticationPlugin`. When
  the server asks for a password, the PostgreSQL driver asks the plugin, which gets a short-lived Entra token from
  Workload ID instead.
- Its libraries are resolved from `infrastructure/docker/keycloak/azure/pom.xml` in a build stage, and copied into
  Keycloak's providers before `kc.sh build`. Keycloak's own Netty, Jackson, SLF4J and PostgreSQL driver are kept:
  the plugin's copies are left out, and Azure's JDK HTTP client replaces its Netty one.
- Locally the libraries are present but unused, so one image serves both. `make identity-check` passes on it.
- On Azure, `id-windops-keycloak` is generated with the other workload identities, federated with the
  `windops-keycloak` service account. The provisioning Job makes it the login for `windops_keycloak`: the Job takes
  only names that start `windops_`, so the database is not `keycloak` as it is locally.
- The driver checks the server's certificate and name against the JDK's public roots (`sslmode=verify-full`).

**Its admin password is kept in Key Vault,** made once, as the stores' credentials are (ADR 0058).

## Consequences

- The PostgreSQL server still takes no passwords, and no pod is given one.
- The image is about 15 MB larger, and depends on Microsoft's plugin and its libraries: a Keycloak upgrade must
  still build with them, which the image build checks when `kc.sh build` indexes the providers.
- A local check showed the plugin loads and asks Entra for a token. That it signs in is proven only on Azure, by
  Prove: Keycloak becomes ready only once it has reached its database.
