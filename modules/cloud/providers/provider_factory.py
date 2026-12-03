from modules.cloud.providers.cloud_provider import CloudProvider
from modules.cloud.providers.openstack.provider import OpenStackProvider
from modules.cloud.providers.aws.provider import AWSProvider
from orm.models.cloud import CloudPlatform
from utils.encryptutils import CredentialCipher


def create_connected(
        cloud_platform_or_name: CloudPlatform | str, provider_type: CloudPlatform.Type = None,
        config: dict = None, credential: dict | str = None, encryption_key: str = None,
        retries: int = 0, interval: float = 3
) -> CloudProvider:
    if isinstance(cloud_platform_or_name, str):
        platform_name = cloud_platform_or_name

        from orm.dbtools import new_session
        with new_session(CloudPlatform) as session:
            cloud_platform = session.query(CloudPlatform).filter_by(
                name=platform_name, **(dict(provider=provider_type) if provider_type is not None else dict()),
                enabled=True, deleted_at=None
            ).first()
        if not cloud_platform:
            raise LookupError(
                f"CloudPlatform not found: {platform_name}"
                + (f' ({provider_type})' if provider_type else '')
            )
    else:
        cloud_platform = cloud_platform_or_name

    if not encryption_key:
        from global_context import get_global_context
        g_ctx = get_global_context()
        encryption_key = g_ctx.config["cloud"]["security"]

    config = dict(config or cloud_platform.config or dict())

    credential = credential or cloud_platform.credential
    if isinstance(credential, str):
        credential = CredentialCipher.decrypt(credential, encryption_key)

    provider_type = str(cloud_platform.provider).upper()

    if provider_type == CloudPlatform.Type.OPENSTACK:
        provider = OpenStackProvider(platform_name=cloud_platform.name, config=config, credential=credential)

    elif provider_type == CloudPlatform.Type.AWS:
        provider = AWSProvider(platform_name=cloud_platform.name, config=config, credential=credential)

    else:
        raise NotImplementedError(f"Unsupported cloud provider: {cloud_platform.provider}")

    try:
        provider.connect(retries=retries, interval=interval)
        return provider
    except Exception as e:
        provider.close()
        raise ConnectionError(f'Failed to connect to platform {cloud_platform.name}: {e}') from e
