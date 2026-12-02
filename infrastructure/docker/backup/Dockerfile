# Backs up and restores PostgreSQL and Qdrant (DAT-003, ADR 0055).
#   docker build -t localhost:5000/windops-backup:local infrastructure/docker/backup
# The server's own image, so pg_dump and pg_restore are its exact version, with curl and jq for
# Qdrant's snapshot API, each at a pinned version.
FROM postgres:18.6-alpine3.24@sha256:10a5c69a83035ab5239f5620d708520e8b28f5aa1f2b20143e6024532edadfb5
RUN apk add --no-cache curl=8.23.0-r0 jq=1.8.2-r0
COPY --chmod=0555 backup.sh /usr/local/bin/windops-backup
COPY --chmod=0555 restore.sh /usr/local/bin/windops-restore
COPY --chmod=0555 verify.sh /usr/local/bin/windops-verify
USER 70:70
ENTRYPOINT []
CMD ["windops-backup"]
