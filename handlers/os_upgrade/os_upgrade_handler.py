from core.handler import SyncHandler, HandlerExecutionResult
from handlers.os_upgrade.controllers import scene0_controller, opstk_controller
from modules.task_transaction.transaction_controller import execute as execute_transactions
from modules.task_transaction.txlog_service import Action, get_latest_header_txlog, update_wsn
from utils.validators import validate_required_fields

thisActions = [
    Action(
        "Check",
        execute=scene0_controller.execute_precheck),
    Action(
        "StopMonitor",
        execute=scene0_controller.execute_stop_monitor,
        rollback=scene0_controller.rollback_stop_monitor),
    Action(
        "DetachPorts",
        execute=opstk_controller.execute_detach_ports_from_source_server,
        rollback=opstk_controller.rollback_detach_ports_from_source_server),
    Action(
        "DetachVolumes",
        execute=opstk_controller.execute_detach_volumes_from_source_server,
        rollback=opstk_controller.rollback_detach_volumes_from_source_server),
    Action(
        "CreateVolumeSnapshots",
        execute=opstk_controller.execute_create_volume_snapshots,
        rollback=opstk_controller.rollback_create_volume_snapshots),
    Action(
        "CreateNewVolumes",
        execute=opstk_controller.execute_create_new_volumes,
        rollback=opstk_controller.rollback_create_new_volumes),
    Action(
        "StopSourceServer",
        execute=opstk_controller.execute_stop_source_server,
        rollback=opstk_controller.rollback_stop_source_server),
    Action(
        "CreateTargetServer",
        execute=opstk_controller.execute_create_target_server,
        rollback=opstk_controller.rollback_create_target_server),
    Action(
        "AttachVolumes",
        execute=opstk_controller.execute_attach_volumes_to_target_server,
        rollback=opstk_controller.rollback_attach_volumes_to_target_server),
    Action(
        "AttachPorts",
        execute=opstk_controller.execute_attach_ports_to_target_server,
        rollback=opstk_controller.rollback_attach_ports_to_target_server),
    Action(
        "Orchestration",
        execute=scene0_controller.execute_orchestration,
        rollback=scene0_controller.rollback_orchestration),
]


class OsUpgradeHandler(SyncHandler):
    def handle(self, parameters: dict) -> HandlerExecutionResult:
        # variables -> {
        #   "server_id": "a1e5-f633",  // server uuid
        #   "platform_name": "o3",
        #   "server_ip": "1.1.1.1",
        #   "vip": "1.1.1.2",
        #   "new_account": "admin",
        #   "is_new_disk": true,
        #   "new_mountpoint": "/data",
        #   "old_mountpoint": "/data1",
        #   "target_os": "Rocky Linux release 8 (x86_64)",
        #   "target_image_name": "rocky-8-dbss-release",  // image name or uuid
        # }
        variables = parameters or dict()
        self.logger.print(f"Variables -> {variables}")
        self.add_log(f"Starting CentOS-to-Rocky Linux upgrade (TaskInstanceId: {self.task_instance_id})")

        if (resp := validate_required_fields(variables, fields := (
                "platform_name", "server_id", "server_ip", "target_os", "target_image_name"
        )))["code"] >= 400:
            self.logger.print(resp["message"])
            self.add_log(f'Invalid input parameters: required fields are {", ".join(fields)}', level="error")
            return HandlerExecutionResult.parse(resp)
        platform_name = variables["platform_name"]
        server_id = variables["server_id"]
        server_ip = variables["server_ip"]
        target_os = variables["target_os"]
        target_image_name = variables["target_image_name"]
        mount_ignore = variables.get("mount_ignore", "")
        account_name = variables.get("new_account", "")
        account_password = variables.get("new_account_password", "")
        check_signal = 0 if str(mount_ignore).lower() == "true" else 1
        mpck_parameters = {
            "f_check_signal": check_signal,
            "c_check_signal": check_signal,
            "t_check_signal": check_signal
        }

        if not isinstance(target_hostnames := variables.get("target_hostnames") or [], list):
            return HandlerExecutionResult.parse({
                "code": 400, "message": f'`target_hostnames` must be a list of strings'
            })

        is_new_disk = variables.get("is_new_disk", False)
        new_mountpoint = variables.get("new_mountpoint")
        old_mountpoint = variables.get("old_mountpoint")
        if is_new_disk and new_mountpoint and old_mountpoint:
            volumes_operation_mode = "1"
        elif is_new_disk and new_mountpoint and not old_mountpoint:
            volumes_operation_mode = "2"
        elif not is_new_disk and not new_mountpoint:
            volumes_operation_mode = "3"
        else:
            self.add_log(
                f'Unable to parse '
                f'is_new_disk = {is_new_disk}, new_mountpoint = {new_mountpoint}, old_mountpoint = {old_mountpoint} '
                f' to determine the disk operation scenario', level="error")
            return HandlerExecutionResult.parse({
                "code": 400,
                "message": (
                    f'failed to extract `volumes_operation_mode` from '
                    f'is_new_disk = {is_new_disk}, '
                    f'new_mountpoint = {new_mountpoint}, '
                    f'old_mountpoint = {old_mountpoint}'
                )})
        self.add_log(
            f'Parsed disk operation scenario from '
            f'is_new_disk = {is_new_disk}, new_mountpoint = {new_mountpoint}, old_mountpoint = {old_mountpoint}: '
            f'{volumes_operation_mode}')

        if (orchestration_target := variables.get("orchestration_target", "db")) not in ("vm", "db"):
            return HandlerExecutionResult.parse({
                "code": 400, "message": f'`orchestration_target` must be "vm", "db"'})

        disk_parameters = {
            "is_new_disk": variables.get("is_new_disk", False),
            "new_mountpoint": variables.get("new_mountpoint") or "",
            "old_mountpoint": variables.get("old_mountpoint") or ""
        }
        disk_parameters.update({k: variables[k] for k in mpck_parameters if k in variables})

        self.add_log('Input parameter validation completed')

        self.set_progress(5)

        prefix = "OsUpgrade"
        caller = "os_upgrade"

        wsn = f'{caller}:{platform_name}:{server_id}'

        if (resp := scene0_controller.load_dynamic_resources(self, platform_name, server_id))["code"] >= 400:
            return HandlerExecutionResult.parse(resp)
        dynamic_resourcemap: dict = resp["data"]
        contextcache = {
            "admin_opi": (admin_opi := dynamic_resourcemap["admin_opi"]),
            "opi": (opi := dynamic_resourcemap["opi"]),
            "ansible": dynamic_resourcemap["ansible"],
            "disk_parameters": disk_parameters,
            "mpck_parameters": mpck_parameters,
            "account_name": account_name,
            "account_password": account_password,
            "orchestration_target": orchestration_target,
            "target_os_volume_size": variables.get("target_os_volume_size", 100),
            "target_os_volume_type": variables.get("target_os_volume_type"),
            "target_hostnames": target_hostnames,
            "target_server_az": variables.get("target_server_az"),
            "target_volume_az": variables.get("target_volume_az"),
            "target_port_az": variables.get("target_port_az"),
            "volumes_operation_mode": volumes_operation_mode,
            "delete_failed_target_server": variables.get("delete_failed_target_server", False),
            "delete_failed_target_os_volume": variables.get("delete_failed_target_os_volume", False),
            "continue_when_monitor_failed": variables.get("continue_when_monitor_failed", True),
            "monitor_retries": variables.get("monitor_retries", 3),
            "monitor_interval": variables.get("monitor_interval", 5),
            "create_target_server_from_volume": variables.get("create_target_server_from_volume", True),
            "try_to_use_existed_target_os_volume": variables.get("try_to_use_existed_target_os_volume", False),

            "platform_name": platform_name,
            "server_id": server_id,
            "server_ip": server_ip
        }

        contextdata = dict()
        if not get_latest_header_txlog(self.task_execution_id, wsn, raise_exception=False):
            if (resp := scene0_controller.load_static_resources(
                    self, admin_opi, opi, server_id, server_ip, target_image_name))["code"] >= 400:
                return HandlerExecutionResult.parse(resp)
            static_resourcemap: dict = resp["data"]

            contextdata = {
                "source_server": static_resourcemap["source_server"].to_dict(),
                "os_volumes": [x.to_dict() for x in static_resourcemap["os_volumes"]],
                "data_volumes": [x.to_dict() for x in static_resourcemap["data_volumes"]],
                "ports": [{**x.to_dict(), "id_": x.id} for x in static_resourcemap["ports"]],
                "floating_ips": [x.to_dict() for x in static_resourcemap["floating_ips"]],
                "source_flavor": {
                    "id": static_resourcemap["source_flavor"].id, "name": static_resourcemap["source_flavor"].name},
                "target_image": {
                    "id": static_resourcemap["target_image"].id, "name": static_resourcemap["target_image"].name},
                "volumes_operation_mode": volumes_operation_mode, "target_os": target_os,
                "server_ip": server_ip, "vip": variables.get("vip"),
                "asset_server": static_resourcemap["asset_server"].dict(),
                "orchestration_target": orchestration_target,
            }

        self.checkpoint()

        if (resp := execute_transactions(
                self, wsn, thisActions, contextcache, global_contextdata=contextdata, progress_range=(10, 90)
        ))["code"] >= 400:
            self.logger.print(f'{prefix}.Tx.error -> {resp}')
            self.add_log(f'Transaction execution failed: [{resp["code"]}] {resp["message"]}', level="error")
            return HandlerExecutionResult.parse({
                "code": resp["code"], "message": str(resp["message"]), "data": resp.get("data")
            })

        new_wsn = f'{wsn}:{self.task_execution_id}'
        update_wsn(self.task_execution_id, wsn, new_wsn)

        self.set_progress(100)

        self.logger.print('completed')
        self.add_log("CentOS-to-Rocky Linux upgrade completed")

        return HandlerExecutionResult.parse({"code": 200, "data": None})


if __name__ == '__main__':
    from modules.debugger.debug_handler import DebugHandler
    debugHandler = DebugHandler()
    # debugHandler.task_instance_id = "123"
    # debugHandler.notifications = []  # [load_notification("tESt")["data"]]
    # print(OsUpgradeHandler.handle(debugHandler, dict(
    #     platform_name="o3",
    #     server_ip="10.195.96.228",
    #     old_os_uuid="831f5448-f73d-433f-ac83-38334928c71d",
    #     target_hostnames=["o3-j12"],
    #     # is_new_disk="Y", new_mountpoint="/data", old_mountpoint="/data1",  # 1
    #     # is_new_disk="Y", new_mountpoint="/data", old_mountpoint="",  # 2
    #     # is_new_disk="N", new_mountpoint="", old_mountpoint="/data",  # 3
    #     is_new_disk="N", new_mountpoint="", old_mountpoint="",  # 4
    #     target_image_name="rocky-8-release",
    #     target_os="Rocky Linux release 8 (x86_64)",
    #     orchestration_target="vm",
    #     # new_account="admin",
    #     # new_account_password="abcd-1234",
    #     continue_when_monitor_failed=True,
    #     delete_failed_target_server=True,
    #     delete_failed_target_os_volume=True,
    #     create_target_server_from_volume=True,
    # )))
