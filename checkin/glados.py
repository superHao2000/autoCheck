"""GlaDos（Railgun）签到服务：使用站点地址和登录 Cookie 获取积分。"""

from decimal import Decimal, InvalidOperation
from typing import Any
from urllib.parse import urlparse

import requests

from utils import config
from utils.http import CHECKIN_TIMEOUT, DEFAULT_USER_AGENT
from utils.service_runner import run_accounts
from utils.types import Account, CheckinResult, ServiceResult


# 自动发现服务时使用的元数据，url 可由 JSON 顶层共享给多个账号。
SERVICE_NAME = "GlaDos"
CONFIG_FILENAME = "glados.json"
ENV_KEY = "GLADOS_ACCOUNTS"
ACCOUNT_FIELDS = ("url", "cookies")
AUTH_FAILURE_MARKERS = (
    "cookie",
    "未登录",
    "登录失效",
    "unauthorized",
    "forbidden",
    "not logged",
    "please login",
)


def _format_points(value: object) -> str:
    """去除积分数值无意义的小数尾零，保留非数值内容。"""
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return str(value)
    return format(number.normalize(), "f")


def _points_message(data: dict[str, Any]) -> str:
    """从签到记录中提取本次获得积分和当前积分。"""
    message = str(data.get("message") or "签到成功")
    records = data.get("list")
    latest = records[0] if isinstance(records, list) and records and isinstance(records[0], dict) else {}
    gained = latest.get("change", data.get("points"))
    balance = latest.get("balance")
    details: list[str] = []
    if gained is not None:
        details.append(f"本次获得 {_format_points(gained)} 积分")
    if balance is not None:
        details.append(f"当前总积分 {_format_points(balance)}")
    return f"{message}，{'，'.join(details)}" if details else message


def _is_auth_failure(message: str) -> bool:
    """判断接口是否明确提示 Cookie 失效。"""
    lowered = message.lower()
    return any(marker in lowered for marker in AUTH_FAILURE_MARKERS)


def _is_already_checked(message: str) -> bool:
    """判断站点是否报告当天已经签到。"""
    lowered = message.lower()
    return "already checked" in lowered or "已签到" in message or "observation logged" in lowered


def checkin(url: str, cookies: str) -> CheckinResult:
    """调用 Railgun 签到接口，并从最新记录返回积分信息。"""
    base_url = url.rstrip("/")
    hostname = urlparse(base_url).hostname
    if not hostname:
        return {"success": False, "message": "GlaDos 站点地址无效"}

    headers = {
        "User-Agent": config.USER_AGENT or DEFAULT_USER_AGENT,
        "Cookie": cookies,
        "Referer": f"{base_url}/",
    }
    try:
        response = requests.post(
            f"{base_url}/api/user/checkin",
            json={"token": hostname},
            headers=headers,
            timeout=CHECKIN_TIMEOUT,
        )
        if response.status_code in (401, 403):
            return {"success": False, "message": "GlaDos Cookie 已失效", "retryable": False}
        response.raise_for_status()
        data = response.json()
    except requests.exceptions.JSONDecodeError:
        return {"success": False, "message": "GlaDos 接口返回的 JSON 格式错误"}
    except requests.RequestException as exc:
        return {"success": False, "message": f"请求失败: {exc}"}

    if not isinstance(data, dict):
        return {"success": False, "message": "GlaDos 接口响应格式错误"}

    message = str(data.get("message") or "签到失败")
    if data.get("code") == 0 or _is_already_checked(message):
        return {"success": True, "message": _points_message(data)}

    result = {"success": False, "message": message}
    if _is_auth_failure(message):
        result["retryable"] = False
    return result


def run(accounts: list[Account]) -> ServiceResult:
    """使用公共执行器逐账号完成 GlaDos 自动签到。"""
    return run_accounts(SERVICE_NAME, accounts, ACCOUNT_FIELDS, checkin)
