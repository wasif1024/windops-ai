# Build Keycloak's settings into the image, so it starts quickly on a read-only filesystem.
#   docker build -t localhost:5000/windops-keycloak:local infrastructure/docker/keycloak

# On Azure, Keycloak signs in to PostgreSQL with its Entra Workload ID, never a password (ADR 0059).
# Microsoft's JDBC plugin does that. Its libraries, resolved from azure/pom.xml, become providers.
# Locally they are present but unused: Keycloak signs in with its password, as before.
FROM maven:3.9.11-eclipse-temurin-21@sha256:6fdc855a6ed81d288ca7ca37ac6ff5e9308b612485c0801d70b25a858c83d237 AS entra
WORKDIR /build
COPY azure/pom.xml .
RUN mvn --batch-mode --quiet dependency:copy-dependencies \
      -DincludeScope=runtime -DoutputDirectory=/build/providers

FROM quay.io/keycloak/keycloak:26.8.1@sha256:3f3c5f8e03c614774b4bd9173b88391fefa4153bfc010d8012d59ad825377332
COPY --from=entra /build/providers/ /opt/keycloak/providers/
# Under /auth, behind the gateway. Health and metrics stay at / on the management port.
RUN /opt/keycloak/bin/kc.sh build --db=postgres --health-enabled=true --metrics-enabled=true --event-metrics-user-enabled=true \
    --http-relative-path=/auth --http-management-relative-path=/
ENTRYPOINT ["/opt/keycloak/bin/kc.sh"]
CMD ["start", "--optimized"]
