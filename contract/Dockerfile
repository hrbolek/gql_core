# syntax=docker/dockerfile:1
#
# Schema image for the auth_core stacks.
#
# The `migrate` service of every implementation applies `schema.sql` before the
# API starts. Baking the file into an image instead of bind-mounting it from the
# host is what makes `docker-compose.yml` self-sufficient: a test deployment
# needs no checkout on the host, only the published images.
#
# Build:
#
#   docker build -t ghcr.io/hrbolek/auth_core-schema:latest contract

FROM postgres:17-alpine

COPY schema.sql /contract/schema.sql

# The image is only a carrier for the file; the compose file supplies the
# command that runs psql against the database.
CMD ["true"]
