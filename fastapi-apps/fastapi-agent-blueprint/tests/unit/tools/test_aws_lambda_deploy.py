"""The reference AWS Lambda deployment must fit the application it starts (#6).

`cfn-lint` accepts a misspelled environment variable, and the application ignores an
unknown one, so a typo in the template would silently drop a setting. Nothing here
proves that AWS accepts the template.
"""

import json
import os
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
import yaml
from pydantic import ValidationError

from src._core.config import Settings
from src._core.infrastructure.persistence.rdb.config import DatabaseConfig

ROOT = Path(__file__).resolve().parents[3]
TEMPLATE = ROOT / "deploy/aws-lambda/template.yaml"


def _instructions(path: str) -> str:
    """A Dockerfile without its comments, which repeat names and values."""
    lines = (ROOT / path).read_text(encoding="utf-8").splitlines()
    return "\n".join(line for line in lines if not line.lstrip().startswith("#"))


ADAPTER_DOCKERFILE = _instructions("deploy/aws-lambda/Dockerfile")
APP_DOCKERFILE = _instructions("_docker/docker.Dockerfile")

# Read by asyncpg and psycopg themselves.
DRIVER_VARIABLES = {"PGSSLMODE"}
SECRET_VARIABLES = {
    "DATABASE_USER",
    "DATABASE_PASSWORD",
    "JWT_SECRET_KEY",
    "ADMIN_JWT_SECRET_KEY",
    "ADMIN_STORAGE_SECRET",
}
SECRET_REFERENCE = re.compile(
    r"\{\{resolve:secretsmanager:\$\{AppSecretArn\}:SecretString:([A-Z_]+)\}\}"
)
LAMBDA_PAYLOAD_LIMIT = 6 * 1024 * 1024


class _Loader(yaml.SafeLoader):
    """Reads `!Ref x` as `{"Ref": x}`, and so on for each short form."""


def _intrinsic(loader: yaml.SafeLoader, name: str, node: yaml.Node) -> dict[str, Any]:
    if isinstance(node, yaml.ScalarNode):
        return {name: loader.construct_scalar(node)}
    assert isinstance(node, yaml.SequenceNode)
    return {name: loader.construct_sequence(node, deep=True)}


_Loader.add_multi_constructor("!", _intrinsic)


def _template() -> dict[str, Any]:
    return yaml.load(TEMPLATE.read_text(encoding="utf-8"), _Loader)  # noqa: S506


def _function() -> dict[str, Any]:
    return _template()["Resources"]["ServerFunction"]["Properties"]


def _variables() -> dict[str, Any]:
    return _function()["Environment"]["Variables"]


def _resolve(value: Any, names: Mapping[str, Any], conditions: dict[str, Any]) -> Any:
    """Evaluate the few CloudFormation functions the template uses."""

    def inner(item: Any) -> Any:
        return _resolve(item, names, conditions)

    if not isinstance(value, dict):
        return value
    ((name, argument),) = value.items()
    match name:
        case "Ref":
            return names[argument]
        case "Join":
            return argument[0].join(inner(argument[1]))
        case "Split":
            return inner(argument[1]).split(argument[0])
        case "Equals":
            return inner(argument[0]) == inner(argument[1])
        case "If":
            return inner(argument[1 if inner(conditions[argument[0]]) else 2])
        case "Sub":
            text, extra = argument if isinstance(argument, list) else (argument, {})
            if secret := SECRET_REFERENCE.fullmatch(text):
                return f"{secret[1]}-from-secrets-manager-0123456789"
            known = {**names, **{key: inner(item) for key, item in extra.items()}}
            return re.sub(r"\$\{([^}]+)\}", lambda m: str(known[m[1]]), text)
    raise AssertionError(f"unsupported function: {name}")


def _environment(**parameters: Any) -> dict[str, str]:
    template = _template()
    names: dict[str, Any] = {
        "AWS::Region": "eu-west-1",
        "AWS::URLSuffix": "amazonaws.com",
    }
    for name, parameter in template["Parameters"].items():
        names[name] = parameter.get("Default", f"a-{name}")
    names |= {"DatabaseHost": "db.example.com"} | parameters
    return {
        name: str(_resolve(value, names, template["Conditions"]))
        for name, value in _variables().items()
    }


def _settings(environment: dict[str, str]) -> Settings:
    with patch.dict(os.environ, environment, clear=True):
        return Settings(_env_file=None)  # type: ignore[call-arg]


def test_every_variable_is_one_the_application_reads():
    known = {
        choice
        for field in Settings.model_fields.values()
        for choice in getattr(
            field.validation_alias, "choices", [field.validation_alias]
        )
    }
    assert set(_variables()) - known == DRIVER_VARIABLES


def test_the_application_starts_with_the_defaults():
    settings = _settings(_environment())
    assert settings.env == "prod"
    assert settings.database_engine == "postgresql"
    assert settings.allowed_hosts == ["*.execute-api.eu-west-1.amazonaws.com"]
    assert settings.allow_origins == []


REGIONAL_HOSTS = ["*.execute-api.eu-west-1.amazonaws.com"]


# One list at a time as well: with both filled in, swapped conditions go unnoticed.
@pytest.mark.parametrize(
    ("hosts", "origins", "expected_hosts", "expected_origins"),
    [
        ("", "", REGIONAL_HOSTS, []),
        ("api.example.com", "", ["api.example.com"], []),
        ("", "https://a.example.com", REGIONAL_HOSTS, ["https://a.example.com"]),
        (
            "api.example.com,b.example.com",
            "https://a.example.com,http://localhost:3000",
            ["api.example.com", "b.example.com"],
            ["https://a.example.com", "http://localhost:3000"],
        ),
    ],
)
def test_host_and_origin_lists_reach_the_application(
    hosts: str, origins: str, expected_hosts: list[str], expected_origins: list[str]
):
    for name, value in {"AllowedHosts": hosts, "AllowOrigins": origins}.items():
        assert re.fullmatch(_template()["Parameters"][name]["AllowedPattern"], value)
    environment = _environment(AllowedHosts=hosts, AllowOrigins=origins)
    assert json.loads(environment["ALLOWED_HOSTS"]) == expected_hosts
    assert json.loads(environment["ALLOW_ORIGINS"]) == expected_origins
    settings = _settings(environment)
    assert settings.allowed_hosts == expected_hosts
    assert settings.allow_origins == expected_origins


@pytest.mark.parametrize(
    ("name", "item"),
    [("AllowedHosts", "a.example.com"), ("AllowOrigins", "https://a.example.com")],
)
@pytest.mark.parametrize(
    "value",
    ["{0},", ",{0}", ",", "{0},,{0}", "{0}, {0}", " {0}", "{0} ", " "]
    + ['"{0}"', '{0}","{0}', "'{0}'", '["{0}"]', "*", "{0},*", "{0}/path", "{0}\n{0}"],
)
def test_a_malformed_list_is_rejected(name: str, item: str, value: str):
    # CloudFormation checks the whole value, and nothing checks the items later.
    parameter = _template()["Parameters"][name]
    assert parameter["Type"] == "String"
    assert not re.fullmatch(parameter["AllowedPattern"], value.format(item))
    assert parameter["ConstraintDescription"]


def test_conditions_use_only_the_functions_cloudformation_allows_there():
    # `cfn-lint` accepts others, such as `Fn::Join`, that the documentation does not list.
    def functions(item: Any) -> set[str]:
        if isinstance(item, dict):
            return set(item).union(*map(functions, item.values()))
        return set().union(*map(functions, item)) if isinstance(item, list) else set()

    used = set().union(*map(functions, _template()["Conditions"].values()))
    assert used <= {"Ref", "FindInMap", "Condition", "And", "Equals", "Not", "Or"}


@pytest.mark.parametrize("name", sorted(SECRET_VARIABLES - {"DATABASE_USER"}))
def test_the_application_refuses_to_start_without_each_secret(name: str):
    environment = _environment()
    del environment[name]
    with pytest.raises(ValidationError, match=name.lower()):
        _settings(environment)


def test_secrets_are_references_to_their_own_key():
    references = {
        name: match[1]
        for name, value in _variables().items()
        if isinstance(value, dict)
        and isinstance(value.get("Sub"), str)
        and (match := SECRET_REFERENCE.fullmatch(value["Sub"]))
    }
    assert references == {name: name for name in SECRET_VARIABLES}
    looks_secret = {
        name
        for name in _variables()
        if re.search(r"SECRET|PASSWORD|TOKEN|_KEY$|WEBHOOK", name)
    }
    assert looks_secret <= SECRET_VARIABLES


def test_database_connections_are_few_and_replaced():
    settings = _settings(_environment())
    config = DatabaseConfig.from_env(
        env=settings.env,
        engine=settings.database_engine,
        pool_size=settings.database_pool_size,
        max_overflow=settings.database_max_overflow,
        pool_recycle=settings.database_pool_recycle,
    )
    assert (config.pool_size, config.max_overflow, config.pool_recycle) == (2, 3, 300)
    assert _variables()["PGSSLMODE"] == "require"


def test_the_body_limit_answers_before_lambda_does():
    # A binary body is base64 in the event, which adds a third.
    limit = _settings(_environment()).max_request_body_bytes
    assert limit * 4 / 3 < LAMBDA_PAYLOAD_LIMIT


def test_cost_and_time_are_limited():
    resources = _template()["Resources"]
    assert resources["HttpApi"]["Properties"]["DefaultRouteSettings"] == {
        "ThrottlingRateLimit": 20,
        "ThrottlingBurstLimit": 40,
    }
    assert _function()["ReservedConcurrentExecutions"] == 10
    assert _function()["Timeout"] < 30
    assert resources["ServerLogGroup"]["Properties"]["RetentionInDays"] == 14
    assert _function()["LoggingConfig"] == {"LogGroup": {"Ref": "ServerLogGroup"}}


def test_the_http_api_is_the_only_entry_and_adds_nothing():
    # A StageName would prefix every path, CORS settings here would replace the
    # application's own, and a function URL would bypass the request rate limit.
    template = _template()
    assert "Globals" not in template
    assert set(template["Resources"]["HttpApi"]["Properties"]) == {
        "DefaultRouteSettings"
    }
    assert "FunctionUrlConfig" not in _function()
    assert _function()["Events"] == {
        "AnyRequest": {"Type": "HttpApi", "Properties": {"ApiId": {"Ref": "HttpApi"}}}
    }


def test_the_outputs_keep_the_names_the_guide_uses():
    assert set(_template()["Outputs"]) == {"ApiUrl", "LogGroupName"}


def test_the_function_runs_in_the_given_vpc():
    assert _function()["VpcConfig"] == {
        "SubnetIds": {"Ref": "SubnetIds"},
        "SecurityGroupIds": {"Ref": "SecurityGroupIds"},
    }


def test_the_function_gets_no_extra_permissions():
    assert not {"Policies", "Role"} & set(_function())
    assert set(_template()["Resources"]) == {
        "ServerLogGroup",
        "HttpApi",
        "ServerFunction",
    }


def test_the_adapter_is_pinned_by_version_and_digest():
    images = re.findall(r"^FROM (\S+)", ADAPTER_DOCKERFILE, re.MULTILINE)
    assert images[1:] == ["${APP_IMAGE}"]
    assert re.fullmatch(
        r"public\.ecr\.aws/awsguru/aws-lambda-adapter:\d+\.\d+\.\d+@sha256:[0-9a-f]{64}",
        images[0],
    )


def test_the_adapter_is_copied_to_where_lambda_starts_it():
    final_stage = ADAPTER_DOCKERFILE.split("FROM ${APP_IMAGE}\n")[1]
    assert re.findall(r"^COPY .+$", final_stage, re.MULTILINE) == [
        "COPY --from=adapter /lambda-adapter /opt/extensions/lambda-adapter"
    ]


def test_the_adapter_calls_the_port_and_path_the_image_serves():
    from src._apps.server.app import app

    adapter = dict(re.findall(r"(AWS_LWA_\w+)=(\S+)", ADAPTER_DOCKERFILE))
    commands = re.findall(r"^CMD (\[.+\])$", APP_DOCKERFILE, re.MULTILINE)
    command = json.loads(commands[-1])
    assert adapter["AWS_LWA_PORT"] == command[command.index("--port") + 1]
    assert adapter["AWS_LWA_READINESS_CHECK_PATH"] in app.openapi()["paths"]
    assert adapter["AWS_LWA_POOL_IDLE_TIMEOUT_SECONDS"] == "0"
    # The template would override what the image sets.
    assert not [name for name in _variables() if name.startswith("AWS_LWA_")]
