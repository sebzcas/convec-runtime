from core.handler import SyncHandler, HandlerExecutionResult
from handlers.os_upgrade.os_upgrade_handler import thisActions
from handlers.os_upgrade.controllers import scene0_controller
from modules.task_transaction.transaction_controller import rollback as rollback_transactions
from modules.task_transaction.txlog_service import update_wsn
from utils.validators import validate_required_fields


class OsUpgradeRollbackHandler(SyncHandler):
    def handle(self, parameters: dict) -> HandlerExecutionResult:
        self.add_log(f"Starting CentOS-to-Rocky Linux upgrade rollback (TaskInstanceId: {self.task_instance_id})")

        # variables -> {
        #   "platform_name": "o3"
        #   "platform_uuid": "a1e5-f633",  // server uuid
        #   "source_server_id": "a1b-e5f6",
        #   "ip": "1.1.1.1",
        # }
        variables = parameters or dict()
        self.logger.print("Variables ->", variables)

        if (resp := validate_required_fields(variables, fields := (
                "ip", "platform_name", "source_server_id"
        )))["code"] >= 400:
            self.logger.print(resp["message"])
            self.add_log(f'Invalid input parameters: required fields are {", ".join(fields)}', level="error")
            return HandlerExecutionResult.parse(resp)
        ip = variables["ip"]
        platform_name = variables["platform_name"]
        os_uuid = variables["source_server_id"]
        server_id = variables.get("platform_uuid") or os_uuid
        exe_task_execution_id = variables.get("exe_task_execution_id", "")

        mpck_parameters = {"f_check_signal": 1, "c_check_signal": 1, "t_check_signal": 1}
        mpck_parameters.update({k: variables[k] for k in mpck_parameters if k in variables})

        self.add_log('Input parameter validation completed')

        self.set_progress(5)

        prefix = "OsUpgradeRollback"
        caller = "os_upgrade"
        wsn = f'{caller}:{platform_name}:{server_id}' + (  # when execution failed
            f':{exe_task_execution_id}' if exe_task_execution_id else "")  # when execution completed

        if (resp := scene0_controller.load_dynamic_resources(self, platform_name, server_id))["code"] >= 400:
            return HandlerExecutionResult.parse(resp)
        dynamic_resourcemap: dict = resp["data"]
        contextcache = {
            "admin_opi": (admin_opi := dynamic_resourcemap["admin_opi"]),
            "opi": (opi := dynamic_resourcemap["opi"]), "mpck_parameters": mpck_parameters,
            "ansible": dynamic_resourcemap["ansible"],  "server_ip": ip,
            "delete_target_server_when_rollback": variables.get("delete_target_server_when_rollback", True),
            "delete_new_volumes_when_rollback": variables.get("delete_new_volumes_when_rollback", True),
            "delete_volume_snapshots_when_rollback": variables.get("delete_volume_snapshots_when_rollback", True),
            "continue_when_monitor_failed": variables.get("continue_when_monitor_failed", True),
            "monitor_retries": variables.get("monitor_retries", 3),
            "monitor_interval": variables.get("monitor_interval", 5),
            "ext_wsn": variables.get("req_no"),
            "platform_name": platform_name,
            "os_uuid": os_uuid,
            "server_id": server_id
        }

        self.checkpoint()

        if (resp := rollback_transactions(self, wsn, thisActions, contextcache))["code"] >= 400:
            self.logger.print(f'{prefix}.Tx.error -> {resp}')
            self.add_log(f'Transaction rollback failed: [{resp["code"]}] {resp["message"]}', level="error")
            return HandlerExecutionResult.parse({
                "code": resp["code"], "message": str(resp["message"]), "data": resp.get("data")})

        self.set_progress(90)

        new_wsn = f'{wsn}:R'
        if (u_resp := update_wsn(self.task_execution_id, wsn, new_wsn))["code"] >= 400:
            self.logger.print(f'* failed to update wsn "{wsn}" to "{new_wsn}": {u_resp}')

        self.set_progress(100)

        self.logger.print('completed')
        self.add_log("CentOS-to-Rocky Linux upgrade rollback completed")

        return HandlerExecutionResult.parse({"code": 200, "data": None})
