# AWS Lambda

How to run the API server on AWS Lambda, what works there and what does not. Docker
Compose or any container host stays the default way to deploy; this is an option for a
small or irregular load.

The files are in [`deploy/aws-lambda/`](../../deploy/aws-lambda):

- `Dockerfile` adds the [AWS Lambda Web Adapter](https://github.com/aws/aws-lambda-web-adapter)
  to the application image. The adapter turns each Lambda event into an ordinary HTTP
  request to the uvicorn process in the image, so the application code is unchanged.
- `template.yaml` is an [AWS SAM](https://docs.aws.amazon.com/serverless-application-model/)
  template with the function, its execution role, an API Gateway HTTP API and a log group.

**Nobody has deployed this template to AWS yet.** See [What was tested](#what-was-tested),
and try it in a separate AWS account first.

## What works

One Lambda instance serves one request at a time. After the response AWS freezes the
instance, and it may delete the instance at any time.

| Part | On Lambda |
|---|---|
| REST API, customer login, AI usage ledger | Works. `/v1/...` and `/api/v1/...` both answer |
| Server-sent events (`streaming_chat` example) | Arrive in one piece. See [Streaming](#streaming) |
| LLM routes | Work if the answer takes less than 29 seconds. A call cut off there is still billed by the provider, but missing from the usage ledger. They need the `pydantic-ai` extra and a way to the internet |
| Background tasks (`BROKER_TYPE=inmemory`) | **Do not rely on them.** A task stops with the response and continues only when the same instance gets another request. A large document sent to `POST /v1/docs/documents` can therefore stay without chunks |
| Document search with the in-memory vector store | **Does not work.** Every instance has its own store. Use `VECTOR_STORE_TYPE=s3vectors`, which needs the `aws` extra and the `S3VECTORS_*` settings |
| Slack and Discord error alerts | Can arrive late, or never |
| OpenTelemetry traces | Can arrive late, or never ([#507](https://github.com/Mr-DooSun/fastapi-agent-blueprint/issues/507)) |
| Admin UI, WebSocket | **Do not work.** Both need a connection that stays open. Run the admin server as a container |
| Taskiq worker and scheduler, MCP server | Not part of this template. Run them as containers |

For background tasks, set `BROKER_TYPE=sqs` and run the worker as a container. The
`AWS_SQS_*` settings need an access key: the application does not use the role of the
function for SQS.

## Limits

| Limit | Value | Where it comes from |
|---|---|---|
| Time per request | 29 seconds | The template. An HTTP API waits 30 seconds at most, and AWS does not raise that |
| Request body | 4 MiB | `MAX_REQUEST_BODY_BYTES` in the template. Lambda accepts 6 MB including the event around the body, in which a binary body is a third larger |
| Response body | 6 MB | Lambda |
| Requests at the same time | 10 | `ReservedConcurrentExecutions` in the template |
| Request rate | 20 per second, bursts of 40 | The template. AWS applies it on a best-effort basis |
| Start of an instance | 10 seconds | Lambda. It then starts the instance again within the first request |
| All environment variables | 4 KB | Lambda |

## Before the first deployment

You need the AWS CLI, the SAM CLI, Docker, and these resources in one region:

1. **An ECR repository** for the image.
2. **A VPC** with private subnets and a security group for the function.
3. **A PostgreSQL database** that accepts connections from that security group.
4. **A Secrets Manager secret** in JSON with exactly these keys. The three signing
   secrets must be different random values of at least 32 characters:

   ```json
   {
     "DATABASE_USER": "...",
     "DATABASE_PASSWORD": "...",
     "JWT_SECRET_KEY": "...",
     "ADMIN_JWT_SECRET_KEY": "...",
     "ADMIN_STORAGE_SECRET": "..."
   }
   ```

A function in a VPC has no way to the internet, not even in a public subnet. To call an
LLM or a webhook, the private subnets need a NAT gateway, which is billed by the hour.

An AWS account must keep 100 concurrent executions unreserved. In a new account with a
low quota the deployment fails until AWS raises it, or until you remove
`ReservedConcurrentExecutions`. Without that line nothing but the request rate limits
the cost and the number of database connections.

## Deploy

Use a new image tag every time, and keep this order.

**1. Build and push the image.** Sign Docker in to your ECR repository first.
`--provenance=false` is required: without it Docker creates an image index, which Lambda
does not accept. For `arm64`, change both platforms and add `Architecture=arm64` to the
parameters in step 3.

```bash
REPOSITORY=123456789012.dkr.ecr.ap-northeast-2.amazonaws.com/fastapi-agent-blueprint
TAG=2026-12-27

docker build --platform linux/amd64 --provenance=false \
  -f _docker/docker.Dockerfile -t fastapi-agent-blueprint:$TAG .
docker build --platform linux/amd64 --provenance=false \
  -f deploy/aws-lambda/Dockerfile \
  --build-arg APP_IMAGE=fastapi-agent-blueprint:$TAG \
  -t $REPOSITORY:$TAG deploy/aws-lambda
docker push $REPOSITORY:$TAG
```

These commands need Docker's default builder. A `docker-container` builder, which
`docker/setup-buildx-action` creates in CI, cannot see local images: push the first image
to ECR as well and pass its address as `APP_IMAGE`.

To call an LLM, add `--build-arg EXTRAS="--extra sqs --extra rabbitmq --extra pydantic-ai"`
to the first build, and the `LLM_*` settings to the template.

**2. Run the migrations.** The function never runs them. Run them once from a place that
reaches the database, such as a CI job or an ECS task in the VPC, with the image you just
built:

```bash
docker run --rm --env-file migration.env $REPOSITORY:$TAG alembic upgrade head
```

`migration.env` holds the same `DATABASE_*` values as the function and
`PGSSLMODE=require`. Keep it out of git.
The old version keeps serving requests until step 3 ends, so the migration must work with
both versions; see [rdb-migrations.md](rdb-migrations.md).

**3. Deploy the stack.**

```bash
sam deploy \
  --template-file deploy/aws-lambda/template.yaml \
  --stack-name my-api \
  --region ap-northeast-2 \
  --capabilities CAPABILITY_IAM \
  --image-repository $REPOSITORY \
  --parameter-overrides \
    ImageUri=$REPOSITORY:$TAG \
    SubnetIds=subnet-aaa,subnet-bbb \
    SecurityGroupIds=sg-aaa \
    AppSecretArn=arn:aws:secretsmanager:ap-northeast-2:123456789012:secret:my-api-AbCdEf \
    DatabaseHost=my-db.example.ap-northeast-2.rds.amazonaws.com \
    DatabaseName=my_db \
    AllowOrigins=https://app.example.com
```

**4. Check it, then narrow the hosts.** The stack prints `ApiUrl`. Open `$ApiUrl/health`
and `$ApiUrl/health/db`; only the second one needs the database. Then deploy again with
your own address added to the parameters:
`AllowedHosts=abc123.execute-api.ap-northeast-2.amazonaws.com`. Until then the
application accepts any API Gateway address in the region. Separate several hosts or
origins with commas, without spaces. A parameter you leave out keeps its value from the last
deployment; `'AllowedHosts=""'` empties it.

To go back, deploy the previous tag again. That does not undo a migration.

## Security

- **Secret values are visible in the function's configuration.** CloudFormation reads the
  secret at deployment and stores the values as environment variables. Whoever may call
  `lambda:GetFunctionConfiguration` sees them, so limit who may.
- **A changed secret does not reach the function by itself.** CloudFormation reads the
  secret again only when the function changes, for example with a new image tag.
- **Use TLS to the database.** The template sets `PGSSLMODE=require`: the connection fails
  if the server has no TLS, but the server's certificate is not checked. To check it as
  well, copy the
  [certificate bundle for your region](https://docs.aws.amazon.com/AmazonRDS/latest/UserGuide/UsingWithRDS.SSL.html)
  into the image, and set `PGSSLMODE=verify-full` and `PGSSLROOTCERT` to its path. Use the
  same two values for the migrations.
- **The execution role has two AWS managed policies**, for writing logs and for joining the
  VPC. The second one may create and delete network interfaces in the whole account. Add
  permissions only for the resources you add.
- **The API is public.** API Gateway does not authenticate anyone; the application does.
- **The caller's IP address is not logged anywhere.** Turn on
  [API Gateway access logs](https://docs.aws.amazon.com/apigateway/latest/developerguide/http-api-logging.html)
  if you need it.

## Database connections

An instance normally holds one connection, so the number of connections follows the
number of instances: about 10 here. Raise `ReservedConcurrentExecutions` only as far as
the database allows. The template does not use RDS Proxy, and it was not tested.

An instance does not notice when its connection is lost while it is frozen:

- If the database closed the connection, the next request opens a new one.
- If the connection was dropped silently, the next request can hang until the function
  times out ([#505](https://github.com/Mr-DooSun/fastapi-agent-blueprint/issues/505)).
  `DATABASE_POOL_RECYCLE=300` prevents this for connections older than five minutes, not
  for younger ones.

## Cost

You pay for Lambda, API Gateway, the logs, the ECR storage, the secret, the database and,
if you have one, the NAT gateway. The rate limit and the concurrency limit reduce what
someone can cost you by sending many requests, but they are not a spending limit.

Create an [AWS Budgets](https://docs.aws.amazon.com/cost-management/latest/userguide/budgets-managing-costs.html)
alert before you publish the address. Its figures are updated up to three times a day, so
it arrives after the cost. Set a spending limit at your LLM provider too.

The logs are kept for 14 days (`RetentionInDays`).

## Streaming

An HTTP API cannot stream. To send server-sent events piece by piece you need both:

1. `AWS_LWA_INVOKE_MODE: response_stream` in the function's environment.
2. An API Gateway **REST API** whose
   [response transfer mode](https://docs.aws.amazon.com/apigateway/latest/developerguide/response-transfer-mode.html)
   is `STREAM`. A stream may last 15 minutes, so raise the function's `Timeout` too. It
   ends after 5 minutes without data, or 30 seconds on an edge-optimized endpoint.

A Lambda function URL also streams, but
[not for a function in a VPC](https://docs.aws.amazon.com/lambda/latest/dg/configuration-response-streaming.html).
The template contains neither. A stream keeps an instance busy until it ends.

## Troubleshooting

| What you see | Likely cause |
|---|---|
| `400 Invalid host header` | The address is not in `AllowedHosts` |
| One `400` for `/health` in the log at each start | Normal: the adapter's readiness check uses a local address as host |
| `404` for every path | A named stage such as `/prod` in the address. Use the `$default` stage |
| The function does not start | A setting was rejected. The log names it |
| Requests end after 29 seconds | The database is not reachable (security group, subnet), or a dropped connection |
| `413` | The body is larger than 4 MiB |
| `Init Duration` in the log comes close to 10 seconds | Raise `MemorySize`; the CPU grows with it |

## Google Cloud Run

Cloud Run starts the ordinary application image from `_docker/docker.Dockerfile`; it needs
neither the adapter nor this folder. This was read in the Google documentation and not
tried:

- Set the port: `gcloud run deploy --image IMAGE --port 8000`. The default is 8080, and
  the image always listens on 8000.
- A request may take 5 minutes by default and
  [60 minutes at most](https://cloud.google.com/run/docs/configuring/request-timeout).
  Streaming and [WebSocket](https://cloud.google.com/run/docs/triggering/websockets) work
  within that time.
- With request-based billing, the default, an instance without a request gets no CPU, so
  background tasks, alerts and traces have the same problem as on Lambda. Instance-based
  billing avoids it while the instance runs.
- One instance serves many requests at once, so size `DATABASE_POOL_SIZE` and the maximum
  number of instances together.

## What was tested

With the final image in a local container, frozen with `docker pause` after every
response, the environment from the template, PostgreSQL 16 and a local stand-in for the
Lambda API:

- Starting as an unprivileged user on a read-only file system, on `arm64` and `amd64`.
- Registration, login, both path forms, allowed and rejected hosts, the body limit, and
  server-sent events in both modes.
- Background tasks and alerts across a freeze, and a request right after a `500`.
- One connection after eight requests, a connection closed by the server, one that was
  dropped silently, and TLS with and without certificate checks.
- The template with `cfn-lint` and `sam validate --lint`, without an AWS account.

Not tested, because it needs an AWS account: whether AWS accepts the template, the real
start time, the permissions, the VPC, the request limits, the headers API Gateway sends,
the REST API for streaming, and the cost.
