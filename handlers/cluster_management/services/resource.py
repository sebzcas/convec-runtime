import typing


class Member(typing.TypedDict):
    id: str

    cluster_id: str
    cluster_name: str | None

    uuid: str
    ip: str
    name: str
    platform_name: str
    platform_type: str | None
    az: str

    priority: str
    landscape: str


class ClusterWithMembers(typing.TypedDict):
    id: str
    name: str | None

    uuid2member_map: dict[str, Member]
