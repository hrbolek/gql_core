# syntax=docker/dockerfile:1
#
# auth_core - C# implementation, production image.
#
# Multi-stage: the SDK compiles and publishes, the runtime image only carries the
# published output. The build context is `implementations/dotnet`.
#
# Build:
#
#   docker build -t auth_core-dotnet:rc1 implementations/dotnet

ARG DOTNET_SDK=10.0
ARG DOTNET_RUNTIME=10.0

###############################################################
# Compile and publish
###############################################################
FROM mcr.microsoft.com/dotnet/sdk:${DOTNET_SDK} AS build

WORKDIR /src

# Restore first, on its own layer: a change to the source does not invalidate
# the package cache.
COPY AuthCore/AuthCore.csproj AuthCore/
RUN dotnet restore AuthCore/AuthCore.csproj

COPY AuthCore/ AuthCore/
RUN dotnet publish AuthCore/AuthCore.csproj \
        --configuration Release \
        --no-restore \
        --output /app/publish \
        /p:UseAppHost=false

###############################################################
# Runtime
###############################################################
FROM mcr.microsoft.com/dotnet/aspnet:${DOTNET_RUNTIME} AS runtime

ENV DOTNET_RUNNING_IN_CONTAINER=true \
    ASPNETCORE_URLS=http://0.0.0.0:8000 \
    ASPNETCORE_ENVIRONMENT=Production

# curl is used by the compose healthcheck.
RUN apt-get update \
    && apt-get install -y --no-install-recommends curl \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY --from=build /app/publish ./

# The base image already carries an unprivileged `app` user; running as it keeps
# the container from writing to its own binaries.
USER app

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD curl --fail --silent --show-error http://127.0.0.1:8000/health || exit 1

ENTRYPOINT ["dotnet", "AuthCore.dll"]
