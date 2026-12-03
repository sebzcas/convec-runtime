from handlers.cluster_management.services.resource import ClusterWithMembers, Member
from orm.models.cloud import Cluster, ClusterMember


def load_cluster_with_members(
        clusters: list[Cluster], members: list[ClusterMember]
) -> dict[str, int | str | list[ClusterWithMembers]]:
    cluster_id2members: dict[str, list[ClusterMember]] = dict()
    for member in members:
        if member.cluster_id not in cluster_id2members:
            cluster_id2members[member.cluster_id] = []
        cluster_id2members[member.cluster_id].append(member)

    clusters_with_members: list[ClusterWithMembers] = []
    for cluster in clusters:
        uuid2member_map: dict[str, Member] = {cluster_member.vm_uuid: {
            "id": cluster_member.id, "cluster_id": cluster.id, "cluster_name": cluster.name,
            "uuid": cluster_member.vm_uuid, "ip": cluster_member.vm_ip,
            "platform_name": cluster_member.platform_name, "platform_type": cluster_member.platform_type, "az": None,
            "priority": None, "landscape": None,
        } for cluster_member in cluster_id2members.get(cluster.id, [])}

        clusters_with_members.append({
            "id": str(cluster.id), "name": str(cluster.name), "uuid2member_map": uuid2member_map
        })
    return {"code": 200, "data": clusters_with_members}
