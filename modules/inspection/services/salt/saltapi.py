import requests


API_REQUEST_TIMEOUT = 10


class SaltApi:
    def __init__(
        self, host: str, port: int = 8001, username: str = None, password: str = None,
        token: str = None, verify_ssl: bool = True, timeout: int = API_REQUEST_TIMEOUT,
    ):
        self._base_url = f"https://{host}:{port}"
        self._username = username
        self._password = password
        self._token = token
        self._verify_ssl = verify_ssl
        self._timeout = timeout
        self._session = requests.Session()

    def _request(self, method: str, route: str = "", **kwargs) -> dict:
        try:
            response = self._session.request(
                method, f"{self._base_url}/{route.lstrip('/')}",
                verify=self._verify_ssl, timeout=self._timeout, **kwargs
            )
            response.raise_for_status()

            try:
                return {"code": 200, "data": response.json()}
            except ValueError:
                return {"code": 502, "message": "Invalid JSON response from Salt API"}

        except requests.RequestException as e:
            return {"code": 502, "message": str(e)}

    def login(self) -> dict:
        if self._token:
            return {"code": 200, "data": self._token}

        if not self._username or not self._password:
            return {"code": 401, "message": "Salt API credentials are not configured"}

        resp = self._request(
            "POST", "/login",
            json={"username": self._username, "password": self._password, "eauth": "pam"},
        )
        if resp["code"] >= 400:
            return resp

        try:
            self._token = resp["data"]["return"][0]["token"]
        except (KeyError, IndexError, TypeError):
            return {"code": 502, "message": "Salt API did not return a valid token"}

        return {"code": 200, "data": self._token}

    def cmd(
            self, client: str, saltkeys: list[str],
            func: str, args: tuple | list = None, kwargs: dict = None, target_type: str = "list", timeout: int = None,
    ) -> dict:
        if not saltkeys:
            return {"code": 400, "message": "saltkeys cannot be empty"}

        if not self._token:
            resp = self.login()
            if resp["code"] >= 400:
                return resp

        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json",
            "X-Auth-Token": self._token,
        }

        return self._request(
            "POST", "/",
            headers=headers,
            json={
                "client": client,
                "tgt": list(saltkeys),
                "tgt_type": target_type,
                "fun": func,
                "arg": list(args) if args else [],
                "kwarg": kwargs or {},
            },
            timeout=timeout or self._timeout,
        )

    @property
    def base_url(self) -> str:
        return self._base_url

    def close(self):
        self._session.close()
