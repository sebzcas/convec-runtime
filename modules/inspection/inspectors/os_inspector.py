import re
import shlex

from modules.inspection.services.salt.salt_inspection_adapter import inspect_salt_outputs
from modules.inspection.resource import OSInfo, EnrichedServer, ServerType
from modules.cloud.providers.cloud_provider import CloudProvider


OS_COMMAND = (
    "cat /etc/os-release; "
    "printf '\\n__KERNEL_VERSION__\\n'; "
    "uname -r"
)


class OSExtractor:
    @staticmethod
    def extract(output: str) -> OSInfo | None:
        if not output or not isinstance(output, str):
            return None

        try:
            os_release, kernel_version = output.rsplit("\n__KERNEL_VERSION__\n", 1)

            values = dict()

            for line in os_release.splitlines():
                matched = re.match(r'^([A-Z_]+)=(.*)$', line.strip())

                if not matched:
                    continue

                key, value = matched.groups()
                parsed = shlex.split(value)

                values[key] = parsed[0] if parsed else ""

            os_type = values.get("ID")
            os_version = values.get("VERSION_ID")
            kernel_version = kernel_version.strip()

            if not os_type and not os_version and not kernel_version:
                return None

            return OSInfo(
                os_type=os_type,
                os_version=os_version,
                kernel_version=kernel_version or None
            )

        except (ValueError, IndexError):
            return None


async def inspect_servers(opi: CloudProvider, servers: list[ServerType]) -> list[EnrichedServer]:
    gid2enriched_server_map, gid2output_map = await inspect_salt_outputs(opi, servers, OS_COMMAND)

    for global_id, output in gid2output_map.items():
        os_info = OSExtractor.extract(output)

        if os_info:
            gid2enriched_server_map[global_id].os_info = os_info

    return list(gid2enriched_server_map.values())
