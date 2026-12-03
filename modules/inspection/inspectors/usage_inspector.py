import re

from modules.inspection.services.salt.salt_inspection_adapter import inspect_salt_outputs
from modules.inspection.resource import UsageInfo, EnrichedServer, ServerType
from modules.cloud.providers.cloud_provider import CloudProvider

USAGE_COMMAND = (
    "top -b -n1 | grep Cpu | awk '{print $8}'; "
    "free -g | grep Mem"
)


class UsageExtractor:
    @staticmethod
    def extract(output: str) -> UsageInfo | None:
        if not output or not isinstance(output, str):
            return None

        lines = output.strip("\n").split("\n", 1)
        if len(lines) != 2:
            return None

        output_cpu, output_mem = lines
        usage_info = UsageInfo()

        try:
            usage_info.cpu_usage = round(1 - float(output_cpu) / 100, 4)
        except (TypeError, ValueError):
            return None

        try:
            matched = re.match(
                r"^Mem: *(?P<total>[\d.]+) *(?P<used>[\d.]+) *(?P<free>[\d.]+)"
                r" *(?P<shared>[\d.]+) *(?P<buffers>[\d.]+) *(?P<cached>[\d.]+)$",
                output_mem.strip()
            )

            if not matched:
                return None

            groupdict = matched.groupdict()
            mem_total = float(groupdict["total"])
            mem_used = float(groupdict["used"])

            if mem_total <= 0:
                return None

            usage_info.mem_usage = round(mem_used / mem_total, 4)
            usage_info.mem_used = mem_used
            usage_info.mem_total = mem_total

        except (TypeError, ValueError, ZeroDivisionError):
            return None

        return usage_info


async def inspect_servers(opi: CloudProvider, servers: list[ServerType]) -> list[EnrichedServer]:
    gid2enriched_server_map, gid2output_map = await inspect_salt_outputs(opi, servers, USAGE_COMMAND)

    for global_id, output in gid2output_map.items():
        usage_info = UsageExtractor.extract(output)
        if usage_info:
            gid2enriched_server_map[global_id].usage_info = usage_info

    return list(gid2enriched_server_map.values())
