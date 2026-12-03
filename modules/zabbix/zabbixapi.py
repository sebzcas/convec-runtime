import requests
import time

API_REQUEST_TIMEOUT = 10
API_REQUEST_RETRIES = 0
API_REQUEST_INTERVAL = 3


class ZabbixApi:
    def __init__(
            self, config: dict = None,
            retries: int = API_REQUEST_RETRIES,
            interval: float = API_REQUEST_INTERVAL,
            timeout: int = API_REQUEST_TIMEOUT
    ):
        from global_context import get_global_context
        g_ctx = get_global_context()
        config = config or g_ctx.config.get("zabbix") or dict()

        if not config or not config.get("base_url"):
            raise ValueError("Missing 'base_url' in Zabbix configuration")

        self._base_url = config["base_url"].rstrip("/")
        self._username = config.get("username")
        self._password = config.get("password")

        if not self._username or not self._password:
            raise ValueError("Missing Zabbix username or password")

        self._retries = retries
        self._interval = interval
        self._timeout = timeout

    def _request(self, method: str, route: str, **kwargs) -> dict:
        headers = kwargs.pop("headers", {"Content-Type": "application/json"})
        url = f"{self._base_url}/{route.lstrip('/')}"

        resp = {"code": 501, "message": "out of max retries"}

        for attempt in range(self._retries + 1):
            try:
                response = requests.request(method=method, url=url, headers=headers, timeout=self._timeout, **kwargs)

            except requests.exceptions.Timeout as e:
                resp = {"code": 504, "message": str(e)}

            except requests.exceptions.RequestException as e:
                resp = {"code": 502, "message": str(e)}

            else:
                try:
                    data = response.json()
                except ValueError:
                    data = response.text

                if not response.ok:
                    resp = {"code": response.status_code, "message": data}
                elif not isinstance(data, dict):
                    resp = {"code": 502, "message": "Invalid Zabbix API response", "data": data}
                else:
                    resp = {"code": 200, "data": data}

            if resp["code"] < 500:
                return resp

            if attempt >= self._retries:
                return resp

            if self._interval:
                time.sleep(self._interval)

        return resp

    def _post(self, route: str, server_id: str, server_ip: str) -> dict:
        return self._request(
            "POST", route,
            json={
                "hostname": server_id,
                "hostip": server_ip,
                "user": self._username,
                "password": self._password
            }
        )

    @staticmethod
    def _validate_response(resp: dict) -> dict:
        if resp["code"] >= 400:
            return resp

        data = resp.get("data", {})

        if data.get("result") != "OK":
            return {"code": 400, "message": data}

        result_data = data.get("data")

        if (
            not isinstance(result_data, list)
            or not result_data
            or not isinstance(result_data[0], dict)
            or result_data[0].get("result") != "OK"
        ):
            return {"code": 400, "message": data}

        return {"code": 200, "data": True}

    def _host_action(self, action: str, server_id: str, server_ip: str) -> dict:
        resp = self._post(f"/zabbix/zabbix_host_{action}s", server_id, server_ip)
        return self._validate_response(resp)

    def start_monitor(self, server_id: str, server_ip: str) -> dict:
        return self._host_action("enable", server_id, server_ip)

    def stop_monitor(self, server_id: str, server_ip: str) -> dict:
        return self._host_action("disable", server_id, server_ip)

    def delete_monitor(self, server_id: str, server_ip: str) -> dict:
        return self._host_action("delete", server_id, server_ip)

    def check_status(self, server_id: str, server_ip: str) -> dict:
        resp = self._post("/zabbix/zabbix_host_status", server_id, server_ip)
        if resp["code"] >= 400:
            return resp

        data = resp.get("data", {})
        if data.get("result") != "OK":
            return {"code": 400, "message": data}

        result_data = data.get("data")
        if not isinstance(result_data, list) or not result_data:
            return {"code": 400, "message": data}

        return {"code": 200, "data": result_data[0]}
