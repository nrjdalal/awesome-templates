# syntax=docker/dockerfile:1
#
# The application image plus the AWS Lambda Web Adapter, which turns a Lambda
# event into an ordinary HTTP request to the uvicorn process the image already
# starts. No application code changes. Guide: docs/operations/aws-lambda.md.
#
# APP_IMAGE is the image `_docker/docker.Dockerfile` builds. It has no default on
# purpose: a default would silently deploy whichever build carries that tag.
ARG APP_IMAGE

# Pinned by version and digest: the adapter sees every request and every secret in
# the environment. The digest is the multi-architecture index, so it also resolves
# for arm64. Change both parts together.
FROM public.ecr.aws/awsguru/aws-lambda-adapter:1.1.0@sha256:17cfd08eff1dfea3f6a9a1e9c65fdac80aa4919b6085e746615530f43f57d2f1 AS adapter

FROM ${APP_IMAGE}

# Lambda starts every executable in /opt/extensions next to the image's own CMD.
COPY --from=adapter /lambda-adapter /opt/extensions/lambda-adapter

# The port and path belong to the application image, so they are set here and not
# in the template. Unset, the adapter would look for the application on port 8080.
#
# AWS_LWA_POOL_IDLE_TIMEOUT_SECONDS=0 opens a new local connection per request.
# uvicorn closes the connection after an unhandled exception, and an adapter that
# reuses it can fail the next request.
ENV AWS_LWA_PORT=8000 \
    AWS_LWA_READINESS_CHECK_PATH=/health \
    AWS_LWA_POOL_IDLE_TIMEOUT_SECONDS=0
