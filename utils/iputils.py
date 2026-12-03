import socket
import ipaddress
import time


def validate_ipaddress(s: str, ipv4_only: bool = False) -> bool:
    try:
        s = ipaddress.ip_address(s)
        if ipv4_only and s.version == 6:
            return False
    except ValueError:
        return False
    else:
        return True


def get_local_ipaddress() -> str:
    ip = "127.0.0.1"
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    except OSError:
        return ip
    try:
        s.connect(("10.255.255.255", 1))
        ip = s.getsockname()[0]
    except Exception as e:
        _ = e
    finally:
        s.close()
    return ip


def validate_netmask(s: str | int) -> bool:
    try:
        ipv4 = str(ipaddress.ip_address(s))
    except ValueError:
        return False
    if ipv4.count(":"):
        return False
    try:
        ss = [bin(int(x)).replace('0b', '') for x in ipv4.split(".") if x.isdigit()]
    except ValueError:
        return False
    if len(ss) != 4:
        return False
    return "".join(ss).find('01') == -1


def private_ipv4_class(s: str) -> str | None:
    if s.startswith("10."):  # A: 10.0.0.0 ~ 10.255.255.255
        return "A"
    if s.startswith("192.168"):  # C: 192.168.0.0 ~ 192.168.255.255
        return "C"
    if 2886729728 <= int.from_bytes(socket.inet_aton(s), "big") <= 2887778303:  # B: 172.16.0.0 ~ 172.31.255.255
        return "B"
    return None


def ping(ip: str, port: int = 22, max_retries: int = 30, interval: float = 1, timeout: int = 9) -> dict:
    last_error = None

    for attempt in range(max_retries):
        try:
            with socket.create_connection((ip, port), timeout=timeout):
                return {"code": 200, "data": None}
        except OSError as e:
            last_error = str(e)

        if attempt < max_retries - 1 and interval > 0:
            time.sleep(interval)

    return {"code": 504, "message": f"Ping failed after {max_retries} attempts: {last_error}"}
