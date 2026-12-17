"""
Pulumi Dynamic Providers for Pinecone resources.

These providers manage Pinecone control plane resources like environments,
service accounts, and API keys through the Pulumi resource lifecycle.
"""

import asyncio
import time
from collections.abc import Sequence
from typing import Any

import pulumi
import requests
from pulumi import Output
from pulumi.dynamic import (
    CreateResult,
    DiffResult,
    Resource,
    ResourceProvider,
    UpdateResult,
)

from .api import (
    PineconeApiInternalError,
    create_amp_access,
    create_api_key,
    create_cpgw_api_key,
    create_datadog_api_key,
    create_dns_delegation,
    create_environment,
    create_service_account,
    create_workspace,
    delete_amp_access,
    delete_api_key,
    delete_cpgw_api_key,
    delete_datadog_api_key,
    delete_dns_delegation,
    delete_environment,
    delete_service_account,
    get_workspace,
)

# =============================================================================
# Environment Resource
# =============================================================================


class EnvironmentArgs:
    """Arguments for creating a Pinecone Environment."""

    cloud: pulumi.Input[str]
    region: pulumi.Input[str]
    global_env: pulumi.Input[str]
    api_url: pulumi.Input[str]
    secret: pulumi.Input[str]
    is_public_endpoint_enabled: pulumi.Input[bool]
    is_nexus_enabled: pulumi.Input[bool]

    def __init__(
        self,
        cloud: pulumi.Input[str],
        region: pulumi.Input[str],
        global_env: pulumi.Input[str],
        api_url: pulumi.Input[str],
        secret: pulumi.Input[str],
        is_public_endpoint_enabled: pulumi.Input[bool] = True,
        is_nexus_enabled: pulumi.Input[bool] = False,
    ):
        self.cloud = cloud
        self.region = region
        self.global_env = global_env
        self.api_url = api_url
        self.secret = secret
        self.is_public_endpoint_enabled = is_public_endpoint_enabled
        self.is_nexus_enabled = is_nexus_enabled


class EnvironmentProvider(ResourceProvider):
    """Provider for managing Pinecone environments."""

    def create(self, props: dict[str, Any]) -> CreateResult:
        cloud, region, global_env, api_url, secret = (
            props["cloud"],
            props["region"],
            props["global_env"],
            props["api_url"],
            props["secret"],
        )
        is_public_endpoint_enabled = props.get("is_public_endpoint_enabled", True)
        is_nexus_enabled = props.get("is_nexus_enabled", False)
        environment = asyncio.run(
            asyncio.to_thread(
                create_environment,
                cloud=cloud,
                region=region,
                global_env=global_env,
                api_url=api_url,
                secret=secret,
                is_public_endpoint_enabled=is_public_endpoint_enabled,
                is_nexus_enabled=is_nexus_enabled,
            )
        )

        return CreateResult(
            environment.id,
            {
                **props,
                "env_name": environment.name,
                "org_id": environment.org_id,
                "org_name": environment.org_name,
            },
        )

    def diff(self, _id: str, _olds: dict[str, Any], _news: dict[str, Any]) -> DiffResult:
        # force replace if env_name is missing (state corruption)
        if not _olds.get("env_name"):
            return DiffResult(changes=True, replaces=["env_name"], delete_before_replace=True)

        # cloud is case-insensitive, don't replace on case change
        old_cloud = _olds.get("cloud", "").lower()
        new_cloud = _news.get("cloud", "").lower()
        replaces = []
        if old_cloud != new_cloud:
            replaces.append("cloud")
        if _olds.get("region") != _news.get("region"):
            replaces.append("region")
        if _olds.get("global_env") != _news.get("global_env"):
            replaces.append("global_env")
        if _olds.get("is_public_endpoint_enabled", True) != _news.get(
            "is_public_endpoint_enabled", True
        ):
            replaces.append("is_public_endpoint_enabled")
        if _olds.get("is_nexus_enabled", False) != _news.get("is_nexus_enabled", False):
            replaces.append("is_nexus_enabled")
        return DiffResult(
            changes=len(replaces) > 0 or _olds.get("cloud") != _news.get("cloud"),
            replaces=replaces,
            stables=["env_name", "org_id", "org_name"],
            delete_before_replace=True,
        )

    def update(self, _id: str, _olds: dict[str, Any], _news: dict[str, Any]) -> UpdateResult:
        # env_name, org_id, org_name are stable, carry them forward
        return UpdateResult(
            {
                **_news,
                "env_name": _olds.get("env_name"),
                "org_id": _olds.get("org_id"),
                "org_name": _olds.get("org_name"),
            }
        )

    def delete(self, _id: str, _props: dict[str, Any]) -> None:
        # skip delete if we don't have the required props (state corruption)
        if not all([_props.get("api_url"), _props.get("secret")]):
            return
        asyncio.run(
            asyncio.to_thread(
                delete_environment,
                env_id=_id,
                api_url=_props["api_url"],
                secret=_props["secret"],
            )
        )


class Environment(Resource):
    """
    A Pinecone Environment resource.

    Creates and manages a Pinecone environment in the control plane.
    """

    id: Output[str]
    env_name: Output[str]
    org_id: Output[str]
    org_name: Output[str]

    def __init__(
        self,
        name: str,
        args: EnvironmentArgs,
        opts: pulumi.ResourceOptions | None = None,
    ):
        full_args = {
            "id": None,
            "env_name": None,
            "org_id": None,  # returned from api (derived from auth context)
            "org_name": None,  # returned from api (derived from auth context)
            "cloud": args.cloud,
            "region": args.region,
            "global_env": args.global_env,
            "api_url": args.api_url,
            "secret": args.secret,
            "is_public_endpoint_enabled": args.is_public_endpoint_enabled,
            "is_nexus_enabled": args.is_nexus_enabled,
        }
        super().__init__(
            EnvironmentProvider(),
            name,
            full_args,
            opts,
        )


# =============================================================================
# ServiceAccount Resource
# =============================================================================


class ServiceAccountArgs:
    """Arguments for creating a Pinecone Service Account."""

    name: pulumi.Input[str]
    api_url: pulumi.Input[str]
    secret: pulumi.Input[str]

    def __init__(
        self,
        name: pulumi.Input[str],
        api_url: pulumi.Input[str],
        secret: pulumi.Input[str],
    ):
        self.name = name
        self.api_url = api_url
        self.secret = secret


class ServiceAccountProvider(ResourceProvider):
    """Kept for stacks installed earlier: Pulumi unpickles it by import path to delete their
    service account, so it must stay importable here with a working delete."""

    """Provider for managing Pinecone service accounts."""

    def create(self, props: dict[str, Any]) -> CreateResult:
        name, api_url, secret = (
            props["name"],
            props["api_url"],
            props["secret"],
        )
        service_account_id, client_id, client_secret = asyncio.run(
            asyncio.to_thread(
                create_service_account,
                name=name,
                api_url=api_url,
                secret=secret,
            )
        )

        return CreateResult(
            service_account_id,
            {**props, "client_id": client_id, "client_secret": client_secret},
        )

    def diff(self, _id: str, _olds: dict[str, Any], _news: dict[str, Any]) -> DiffResult:
        # force replace if client_id or client_secret is missing (state corruption)
        if not _olds.get("client_id") or not _olds.get("client_secret"):
            return DiffResult(changes=True, replaces=["client_id"], delete_before_replace=True)
        # replace if name changes
        replaces = []
        if _olds.get("name") != _news.get("name"):
            replaces.append("name")
        return DiffResult(
            changes=len(replaces) > 0,
            replaces=replaces,
            stables=["client_id", "client_secret"],
            delete_before_replace=True,
        )

    def delete(self, _id: str, _props: dict[str, Any]) -> None:
        # skip delete if missing required props (state corruption)
        if not all([_props.get("api_url"), _props.get("secret")]):
            return
        asyncio.run(
            asyncio.to_thread(
                delete_service_account,
                id=_id,
                api_url=_props["api_url"],
                secret=_props["secret"],
            )
        )


class ServiceAccount(Resource):
    """
    A Pinecone Service Account resource.

    Creates and manages a service account for programmatic access to Pinecone.
    """

    id: Output[str]
    client_id: Output[str]
    client_secret: Output[str]

    def __init__(
        self,
        name: str,
        args: ServiceAccountArgs,
        opts: pulumi.ResourceOptions | None = None,
    ):
        full_args = {
            "id": None,
            "client_id": None,
            "client_secret": None,
            "name": args.name,
            "api_url": args.api_url,
            "secret": args.secret,
        }
        super().__init__(
            ServiceAccountProvider(),
            name,
            full_args,
            opts,
        )


# =============================================================================
# ApiKey Resource
# =============================================================================


class ApiKeyArgs:
    org_id: pulumi.Input[str]
    project_name: pulumi.Input[str]
    key_name: pulumi.Input[str]
    api_url: pulumi.Input[str]
    auth0_domain: pulumi.Input[str]
    auth0_client_id: pulumi.Input[str]
    auth0_client_secret: pulumi.Input[str]

    def __init__(
        self,
        org_id: pulumi.Input[str],
        project_name: pulumi.Input[str],
        key_name: pulumi.Input[str],
        api_url: pulumi.Input[str],
        auth0_domain: pulumi.Input[str],
        auth0_client_id: pulumi.Input[str],
        auth0_client_secret: pulumi.Input[str],
    ):
        self.org_id = org_id
        self.project_name = project_name
        self.key_name = key_name
        self.api_url = api_url
        self.auth0_domain = auth0_domain
        self.auth0_client_id = auth0_client_id
        self.auth0_client_secret = auth0_client_secret


class ApiKeyProvider(ResourceProvider):
    """Kept for stacks installed earlier: Pulumi unpickles it by import path when it reads their
    state, so it must stay importable here."""

    def create(self, props: dict[str, Any]) -> CreateResult:
        from .api import Auth0Config

        auth0 = Auth0Config(
            domain=props["auth0_domain"],
            client_id=props["auth0_client_id"],
            client_secret=props["auth0_client_secret"],
        )
        api_key_response = asyncio.run(
            asyncio.to_thread(
                create_api_key,
                org_id=props["org_id"],
                project_name=props["project_name"],
                key_name=props["key_name"],
                api_url=props["api_url"],
                auth0=auth0,
            )
        )

        return CreateResult(
            api_key_response.key.project_id,
            {
                **props,
                "api_key_id": api_key_response.key.id,
                "value": api_key_response.value,
                "project_id": api_key_response.key.project_id,
            },
        )

    def diff(self, _id: str, _olds: dict[str, Any], _news: dict[str, Any]) -> DiffResult:
        # force replace if value is missing (state corruption / key not recoverable)
        if not _olds.get("value"):
            return DiffResult(changes=True, replaces=["value"], delete_before_replace=True)

        # replace if project_name, key_name, or auth credentials change
        replaces = []
        if _olds.get("project_name") != _news.get("project_name"):
            replaces.append("project_name")
        if _olds.get("key_name") != _news.get("key_name"):
            replaces.append("key_name")
        if _olds.get("org_id") != _news.get("org_id"):
            replaces.append("org_id")
        # credentials change means service account was replaced - must recreate
        if _olds.get("auth0_client_id") != _news.get("auth0_client_id"):
            replaces.append("auth0_client_id")
        if _olds.get("auth0_client_secret") != _news.get("auth0_client_secret"):
            replaces.append("auth0_client_secret")
        return DiffResult(
            changes=len(replaces) > 0,
            replaces=replaces,
            stables=["value", "api_key_id", "project_id"],
            delete_before_replace=True,
        )

    def delete(self, _id: str, _props: dict[str, Any]) -> None:
        from .api import Auth0Config, PineconeApiError

        # skip delete if missing required props (state corruption)
        if not all(
            [
                _props.get("auth0_domain"),
                _props.get("auth0_client_id"),
                _props.get("auth0_client_secret"),
                _props.get("api_url"),
            ]
        ):
            return

        auth0 = Auth0Config(
            domain=_props["auth0_domain"],
            client_id=_props["auth0_client_id"],
            client_secret=_props["auth0_client_secret"],
        )
        try:
            asyncio.run(
                asyncio.to_thread(
                    delete_api_key,
                    project_id=_id,
                    api_url=_props["api_url"],
                    auth0=auth0,
                )
            )
        except PineconeApiError as e:
            if e.code == 404:
                return
            raise


class ApiKey(Resource):
    id: Output[str]
    api_key_id: Output[str]
    value: Output[str]
    project_id: Output[str]

    def __init__(
        self,
        name: str,
        args: ApiKeyArgs,
        opts: pulumi.ResourceOptions | None = None,
    ):
        full_args = {
            "id": None,
            "api_key_id": None,
            "value": None,
            "project_id": None,
            "org_id": args.org_id,
            "project_name": args.project_name,
            "key_name": args.key_name,
            "api_url": args.api_url,
            "auth0_domain": args.auth0_domain,
            "auth0_client_id": args.auth0_client_id,
            "auth0_client_secret": args.auth0_client_secret,
        }
        super().__init__(
            ApiKeyProvider(),
            name,
            full_args,
            opts,
        )


class RetiredApiKeyProvider(ResourceProvider):
    """Holds the state entry of an earlier installer's `ApiKey`, whose delete removed the cell's
    whole SLI project, so Pulumi never runs that delete. The gateway adopts that project."""

    def create(self, props: dict[str, Any]) -> CreateResult:
        return CreateResult(id_="retired", outs={})

    def diff(self, _id: str, _olds: dict[str, Any], _news: dict[str, Any]) -> DiffResult:
        return DiffResult(changes=False)

    def update(self, _id: str, _olds: dict[str, Any], _news: dict[str, Any]) -> UpdateResult:
        return UpdateResult(outs={})

    def delete(self, _id: str, _props: dict[str, Any]) -> None:
        return None


class RetiredApiKey(Resource):
    def __init__(self, name: str, opts: pulumi.ResourceOptions | None = None):
        super().__init__(RetiredApiKeyProvider(), name, {}, opts)


class DnsDelegationArgs:
    """Arguments for creating a DNS delegation."""

    subdomain: pulumi.Input[str]
    nameservers: pulumi.Input[Sequence[str]]
    api_url: pulumi.Input[str]
    cpgw_api_key: pulumi.Input[str]

    def __init__(
        self,
        subdomain: pulumi.Input[str],
        nameservers: pulumi.Input[Sequence[str]],
        api_url: pulumi.Input[str],
        cpgw_api_key: pulumi.Input[str],
    ):
        self.subdomain = subdomain
        self.nameservers = nameservers
        self.api_url = api_url
        self.cpgw_api_key = cpgw_api_key


class DnsDelegationProvider(ResourceProvider):
    def create(self, props: dict[str, Any]) -> CreateResult:
        result = asyncio.run(
            asyncio.to_thread(
                create_dns_delegation,
                subdomain=props["subdomain"],
                nameservers=props["nameservers"],
                api_url=props["api_url"],
                cpgw_api_key=props["cpgw_api_key"],
            )
        )

        return CreateResult(
            result.fqdn,
            {**props, "fqdn": result.fqdn, "change_id": result.change_id},
        )

    def diff(self, _id: str, _olds: dict[str, Any], _news: dict[str, Any]) -> DiffResult:
        # force replace if subdomain changes
        replaces = []
        if _olds.get("subdomain") != _news.get("subdomain"):
            replaces.append("subdomain")
        changes = len(replaces) > 0 or _olds.get("nameservers") != _news.get("nameservers")
        return DiffResult(changes=changes, replaces=replaces, delete_before_replace=True)

    def update(self, _id: str, _olds: dict[str, Any], _news: dict[str, Any]) -> UpdateResult:
        # re-create delegation with new nameservers
        result = asyncio.run(
            asyncio.to_thread(
                create_dns_delegation,
                subdomain=_news["subdomain"],
                nameservers=_news["nameservers"],
                api_url=_news["api_url"],
                cpgw_api_key=_news["cpgw_api_key"],
            )
        )
        return UpdateResult({**_news, "fqdn": result.fqdn, "change_id": result.change_id})

    def delete(self, _id: str, _props: dict[str, Any]) -> None:
        # skip delete if we don't have the required props (state corruption)
        if not all(
            [
                _props.get("subdomain"),
                _props.get("nameservers"),
                _props.get("api_url"),
                _props.get("cpgw_api_key"),
            ]
        ):
            return
        asyncio.run(
            asyncio.to_thread(
                delete_dns_delegation,
                subdomain=_props["subdomain"],
                nameservers=_props["nameservers"],
                api_url=_props["api_url"],
                cpgw_api_key=_props["cpgw_api_key"],
            )
        )


class DnsDelegation(Resource):
    id: Output[str]
    fqdn: Output[str]
    change_id: Output[str]

    def __init__(
        self,
        name: str,
        args: DnsDelegationArgs,
        opts: pulumi.ResourceOptions | None = None,
    ):
        full_args = {
            "id": None,
            "fqdn": None,
            "change_id": None,
            "subdomain": args.subdomain,
            "nameservers": args.nameservers,
            "api_url": args.api_url,
            "cpgw_api_key": args.cpgw_api_key,
        }
        super().__init__(
            DnsDelegationProvider(),
            name,
            full_args,
            opts,
        )


# =============================================================================
# DatadogApiKey Resource
# =============================================================================

# Written as the datadog-api-key secret when minting is disabled: the DB
# platform's envoy-stats-relay requires DATADOG_API_KEY to start, but no stats
# are shipped. 32 chars to match the real key shape.
DATADOG_DISABLED_PLACEHOLDER = "0" * 32


class DatadogApiKeyArgs:
    """Arguments for creating a Datadog API Key via cpgw."""

    api_url: pulumi.Input[str]
    cpgw_api_key: pulumi.Input[str]

    def __init__(
        self,
        api_url: pulumi.Input[str],
        cpgw_api_key: pulumi.Input[str],
    ):
        self.api_url = api_url
        self.cpgw_api_key = cpgw_api_key


class DatadogApiKeyProvider(ResourceProvider):
    """Provider for managing Datadog API keys via cpgw."""

    def create(self, props: dict[str, Any]) -> CreateResult:
        result = asyncio.run(
            asyncio.to_thread(
                create_datadog_api_key,
                api_url=props["api_url"],
                cpgw_api_key=props["cpgw_api_key"],
            )
        )

        return CreateResult(
            result.key_id,
            {**props, "api_key": result.api_key, "key_id": result.key_id},
        )

    def diff(self, _id: str, _olds: dict[str, Any], _news: dict[str, Any]) -> DiffResult:
        # Datadog keys are immutable - no changes supported
        return DiffResult(
            changes=False,
            replaces=[],
            stables=["api_key", "key_id"],
            delete_before_replace=True,
        )

    def delete(self, _id: str, _props: dict[str, Any]) -> None:
        # skip delete if we don't have the required props (state corruption)
        if not all([_props.get("key_id"), _props.get("api_url"), _props.get("cpgw_api_key")]):
            return
        asyncio.run(
            asyncio.to_thread(
                delete_datadog_api_key,
                key_id=_props["key_id"],
                api_url=_props["api_url"],
                cpgw_api_key=_props["cpgw_api_key"],
            )
        )


class DatadogApiKey(Resource):
    """
    A Datadog API Key resource managed via cpgw.

    Creates a per-environment Datadog API key for sending metrics and traces.
    """

    id: Output[str]
    api_key: Output[str]
    key_id: Output[str]

    def __init__(
        self,
        name: str,
        args: DatadogApiKeyArgs,
        opts: pulumi.ResourceOptions | None = None,
    ):
        full_args = {
            "id": None,
            "api_key": None,
            "key_id": None,
            "api_url": args.api_url,
            "cpgw_api_key": args.cpgw_api_key,
        }
        super().__init__(
            DatadogApiKeyProvider(),
            name,
            full_args,
            opts,
        )


# =============================================================================
# AmpAccess Resource
# =============================================================================


class AmpAccessArgs:
    """Arguments for creating AMP access for a BYOC environment."""

    workload_role_arn: pulumi.Input[str]
    api_url: pulumi.Input[str]
    cpgw_api_key: pulumi.Input[str]

    def __init__(
        self,
        workload_role_arn: pulumi.Input[str],
        api_url: pulumi.Input[str],
        cpgw_api_key: pulumi.Input[str],
    ):
        self.workload_role_arn = workload_role_arn
        self.api_url = api_url
        self.cpgw_api_key = cpgw_api_key


class AmpAccessProvider(ResourceProvider):
    def create(self, props: dict[str, Any]) -> CreateResult:
        # retry with exponential backoff for IAM eventual consistency
        # (cross-account principal validation can fail if the role was just created)
        max_retries = 5
        last_error = None

        for attempt in range(max_retries):
            if attempt > 0:
                delay = 2**attempt  # 2s, 4s, 8s, 16s
                time.sleep(delay)

            try:
                result = asyncio.run(
                    asyncio.to_thread(
                        create_amp_access,
                        workload_role_arn=props["workload_role_arn"],
                        api_url=props["api_url"],
                        cpgw_api_key=props["cpgw_api_key"],
                    )
                )

                return CreateResult(
                    props["workload_role_arn"],
                    {
                        **props,
                        "pinecone_role_arn": result.pinecone_role_arn,
                        "amp_remote_write_endpoint": result.amp_remote_write_endpoint,
                        "amp_region": result.amp_region,
                    },
                )
            except PineconeApiInternalError as e:
                last_error = e
                continue

        raise last_error or Exception("AmpAccess creation failed after retries")

    def diff(self, _id: str, _olds: dict[str, Any], _news: dict[str, Any]) -> DiffResult:
        # Replace if workload_role_arn changes
        changes = _olds.get("workload_role_arn") != _news.get("workload_role_arn")
        return DiffResult(
            changes=changes,
            replaces=[],
            stables=["pinecone_role_arn", "amp_remote_write_endpoint", "amp_region"],
            delete_before_replace=True,
        )

    def update(self, _id: str, _olds: dict[str, Any], _news: dict[str, Any]) -> UpdateResult:
        # retry with exponential backoff for IAM eventual consistency
        max_retries = 5
        last_error = None

        for attempt in range(max_retries):
            if attempt > 0:
                delay = 2**attempt
                time.sleep(delay)

            try:
                result = asyncio.run(
                    asyncio.to_thread(
                        create_amp_access,
                        workload_role_arn=_news["workload_role_arn"],
                        api_url=_news["api_url"],
                        cpgw_api_key=_news["cpgw_api_key"],
                    )
                )
                return UpdateResult(
                    {
                        **_news,
                        "pinecone_role_arn": result.pinecone_role_arn,
                        "amp_remote_write_endpoint": result.amp_remote_write_endpoint,
                        "amp_region": result.amp_region,
                    }
                )
            except PineconeApiInternalError as e:
                last_error = e
                continue

        raise last_error or Exception("AmpAccess update failed after retries")

    def delete(self, _id: str, _props: dict[str, Any]) -> None:
        if not all([_props.get("api_url"), _props.get("cpgw_api_key")]):
            return
        asyncio.run(
            asyncio.to_thread(
                delete_amp_access,
                api_url=_props["api_url"],
                cpgw_api_key=_props["cpgw_api_key"],
            )
        )


class AmpAccess(Resource):
    id: Output[str]
    pinecone_role_arn: Output[str]
    amp_remote_write_endpoint: Output[str]
    amp_region: Output[str]

    def __init__(
        self,
        name: str,
        args: AmpAccessArgs,
        opts: pulumi.ResourceOptions | None = None,
    ):
        full_args = {
            "id": None,
            "pinecone_role_arn": None,
            "amp_remote_write_endpoint": None,
            "amp_region": None,
            "workload_role_arn": args.workload_role_arn,
            "api_url": args.api_url,
            "cpgw_api_key": args.cpgw_api_key,
        }
        super().__init__(
            AmpAccessProvider(),
            name,
            full_args,
            opts,
        )


# =============================================================================
# CpgwApiKey Resource
# =============================================================================


class CpgwApiKeyArgs:
    environment: pulumi.Input[str]
    api_url: pulumi.Input[str]
    pinecone_api_key: pulumi.Input[str]

    def __init__(
        self,
        environment: pulumi.Input[str],
        api_url: pulumi.Input[str],
        pinecone_api_key: pulumi.Input[str],
    ):
        self.environment = environment
        self.api_url = api_url
        self.pinecone_api_key = pinecone_api_key


class CpgwApiKeyProvider(ResourceProvider):
    def create(self, props: dict[str, Any]) -> CreateResult:
        result = asyncio.run(
            asyncio.to_thread(
                create_cpgw_api_key,
                environment=props["environment"],
                api_url=props["api_url"],
                pinecone_api_key=props["pinecone_api_key"],
            )
        )

        return CreateResult(
            result.id,
            {**props, "key_id": result.id, "key": result.key},
        )

    def diff(self, _id: str, _olds: dict[str, Any], _news: dict[str, Any]) -> DiffResult:
        replaces = []
        if _olds.get("environment") != _news.get("environment"):
            replaces.append("environment")
        return DiffResult(
            changes=len(replaces) > 0,
            replaces=replaces,
            stables=["key_id", "key"],
            delete_before_replace=True,
        )

    def delete(self, _id: str, _props: dict[str, Any]) -> None:
        if not all([_props.get("key_id"), _props.get("api_url"), _props.get("pinecone_api_key")]):
            return
        asyncio.run(
            asyncio.to_thread(
                delete_cpgw_api_key,
                key_id=_props["key_id"],
                api_url=_props["api_url"],
                pinecone_api_key=_props["pinecone_api_key"],
            )
        )


class CpgwApiKey(Resource):
    id: Output[str]
    key_id: Output[str]
    key: Output[str]

    def __init__(
        self,
        name: str,
        args: CpgwApiKeyArgs,
        opts: pulumi.ResourceOptions | None = None,
    ):
        full_args = {
            "id": None,
            "key_id": None,
            "key": None,
            "environment": args.environment,
            "api_url": args.api_url,
            "pinecone_api_key": args.pinecone_api_key,
        }
        super().__init__(
            CpgwApiKeyProvider(),
            name,
            full_args,
            opts,
        )


# =============================================================================
# DefaultWorkspace Resource (first-run bootstrap)
# =============================================================================

DEFAULT_WORKSPACE_NAME = "default"
_WORKSPACE_READY_TIMEOUT_SECS = 900
_WORKSPACE_POLL_SECS = 15


class DefaultWorkspaceArgs:
    """Arguments for the first-run default workspace."""

    name: pulumi.Input[str]
    environment: pulumi.Input[str]
    api_url: pulumi.Input[str]
    pinecone_api_key: pulumi.Input[str]

    def __init__(
        self,
        name: pulumi.Input[str],
        environment: pulumi.Input[str],
        api_url: pulumi.Input[str],
        pinecone_api_key: pulumi.Input[str],
    ):
        self.name = name
        self.environment = environment
        self.api_url = api_url
        self.pinecone_api_key = pinecone_api_key


class DefaultWorkspaceProvider(ResourceProvider):
    """First-run bootstrap: create the workspace, wait for Ready, then never touch it.

    Not a lifecycle-managed resource: diff() never reports changes (later ups skip
    it even if inputs drift) and delete() only warns — it cannot actually delete the
    workspace, since removing one after its cell is gone needs a gCPS cell-absence
    force path that doesn't exist yet, and raising here would abort the whole
    `pulumi destroy` and wedge teardown. So destroy strands the workspace record and
    delete() emits a loud, actionable warning to prompt the manual gCPS cleanup.
    A failed create (gate 403, InitializationFailed, Ready timeout) means the
    resource never enters state, so the next `pulumi up` retries from scratch.
    """

    def create(self, props: dict[str, Any]) -> CreateResult:
        ws = asyncio.run(
            asyncio.to_thread(
                create_workspace,
                api_key=props["pinecone_api_key"],
                api_url=props["api_url"],
                name=props["name"],
                environment=props["environment"],
            )
        )

        deadline = time.monotonic() + _WORKSPACE_READY_TIMEOUT_SECS
        state = ws.status.state
        while state != "Ready":
            if state == "InitializationFailed":
                raise Exception(f"workspace '{props['name']}' failed to initialize")
            if time.monotonic() >= deadline:
                raise Exception(
                    f"timed out after {_WORKSPACE_READY_TIMEOUT_SECS}s waiting for "
                    f"workspace '{props['name']}' to become Ready "
                    f"(last state: {state}). The in-cell Nexus operation poller "
                    "drains workspace Create ops once the cell is healthy; "
                    "re-running `pulumi up` retries this step."
                )
            time.sleep(_WORKSPACE_POLL_SECS)
            # A transient blip at, say, minute 14 of a 15-minute Ready wait must
            # not abort a ~30-minute install: re-up recovery exists but is
            # expensive (retries create_workspace from scratch). Swallow
            # transient errors here and keep polling; 4xx PineconeApiErrors
            # (e.g. auth/gate failures) are not transient and still propagate.
            try:
                ws = asyncio.run(
                    asyncio.to_thread(
                        get_workspace,
                        api_key=props["pinecone_api_key"],
                        api_url=props["api_url"],
                        name=props["name"],
                    )
                )
                state = ws.status.state
            except (requests.RequestException, PineconeApiInternalError):
                continue

        # Don't echo the API key into resource state: outs are persisted in the
        # Pulumi stack state, and this resource never needs to read it back
        # (diff()/delete() are no-ops).
        outs = {k: v for k, v in props.items() if k != "pinecone_api_key"}
        # /contexts, not the bare root: the cell edge short-circuits `/` on
        # workspace hosts (health-check route), so only /contexts reliably
        # lands in the console.
        return CreateResult(
            props["name"],
            {**outs, "host": ws.host, "url": f"https://{ws.host}/contexts"},
        )

    def diff(self, _id: str, _olds: dict[str, Any], _news: dict[str, Any]) -> DiffResult:
        # First-run-only semantics: never replace, never update.
        return DiffResult(changes=False, replaces=[], stables=["host", "url"])

    def delete(self, _id: str, _props: dict[str, Any]) -> None:
        # Can't delete the workspace here (no gCPS cell-absence force path yet) and
        # must not raise (that would abort the whole destroy), so warn loudly instead:
        # a silent no-op strands the record and later wedges re-deploys with no signal.
        name = _props.get("name", "<unknown>")
        environment = _props.get("environment", "<unknown>")
        host = _props.get("host")
        host_note = f" (host {host})" if host else ""
        pulumi.log.warn(
            f"default workspace '{name}'{host_note} is NOT deleted by destroy — "
            f"it remains registered in gCPS and will wedge a later re-deploy into "
            f"this environment. Delete it manually in gCPS, filtered by environment "
            f"'{environment}', or it strands."
        )


class DefaultWorkspace(Resource):
    """The first-run `default` workspace, created once and never managed again."""

    id: Output[str]
    host: Output[str]
    url: Output[str]

    def __init__(
        self,
        name: str,
        args: DefaultWorkspaceArgs,
        opts: pulumi.ResourceOptions | None = None,
    ):
        full_args = {
            "id": None,
            "host": None,
            "url": None,
            "name": args.name,
            "environment": args.environment,
            "api_url": args.api_url,
            "pinecone_api_key": args.pinecone_api_key,
        }
        super().__init__(
            DefaultWorkspaceProvider(),
            name,
            full_args,
            opts,
        )
