"""AirPort 签到服务：先登录获取会话，再调用用户签到接口。"""

from typing import Any

import requests

from utils import config
from utils.http import CHECKIN_TIMEOUT, DEFAULT_USER_AGENT
from utils.service_runner import run_accounts
from utils.types import Account, CheckinResult, ServiceResult


# 自动发现服务时使用的元数据。
SERVICE_NAME = "AirPort"
CONFIG_FILENAME = "airport.json"
ENV_KEY = "AIRPORT_ACCOUNTS"
ACCOUNT_FIELDS = ("base_url", "email", "password")
AUTH_FAILURE_MARKERS = (
    "账号或密码",
    "邮箱或密码",
    "密码错误",
    "密码不正确",
    "账号不存在",
    "用户不存在",
    "bad password",
    "invalid password",
    "invalid credentials",
    "incorrect password",
)


def _is_auth_failure(message: str) -> bool:
    """判断登录响应是否明确拒绝账号密码。"""
    lowered = message.lower()
    return any(marker in lowered for marker in AUTH_FAILURE_MARKERS)


def _login_succeeded(
    response: requests.Response,
    data: dict[str, Any] | None,
    has_json: bool,
) -> bool:
    """兼容新版 JSON 和旧版文本登录成功响应。"""
    if not has_json:
        return "登录成功" in response.text
    if data is None:
        return False

    status = data.get("success")
    if status is True:
        return True
    if status is False:
        return False
    return "登录成功" in response.text or "success" in response.text.lower()


def _login_failure(response: requests.Response) -> CheckinResult:
    """构造登录失败结果，限制旧版 HTML 正文长度。"""
    return {"success": False, "message": f"登录失败: {response.text[:50]}"}


def checkin(base_url: str, email: str, password: str) -> CheckinResult:
    """登录 AirPort 站点并签到，兼容 JSON 与旧版文本响应。"""
    base_url = base_url.rstrip("/")
    login_url = f"{base_url}/auth/login"
    checkin_url = f"{base_url}/user/checkin"
    headers = {"User-Agent": config.USER_AGENT or DEFAULT_USER_AGENT}

    session = requests.Session()
    session.headers.update(headers)
    try:
        # 登录与签到必须共享 Session，才能复用服务端设置的 Cookie。
        login_response = session.post(
            login_url,
            data={"email": email, "password": password},
            timeout=CHECKIN_TIMEOUT,
        )
        if login_response.status_code != 200:
            result = {
                "success": False,
                "message": f"登录请求失败: {login_response.status_code}",
            }
            if login_response.status_code in (401, 403):
                result["retryable"] = False
            return result

        try:
            login_data = login_response.json()
            has_login_json = True
        except requests.exceptions.JSONDecodeError:
            login_data = None
            has_login_json = False

        if has_login_json and not isinstance(login_data, dict):
            return {"success": False, "message": "登录响应格式错误"}

        if has_login_json and login_data.get("success") is False:
            message = login_data.get("message", "登录失败")
            result = {"success": False, "message": f"登录失败: {message}"}
            if _is_auth_failure(str(message)):
                result["retryable"] = False
            return result

        if not _login_succeeded(login_response, login_data, has_login_json):
            return _login_failure(login_response)

        # 仅在登录确认成功后请求签到接口。
        checkin_response = session.post(checkin_url, timeout=CHECKIN_TIMEOUT)
        try:
            checkin_data = checkin_response.json()
        except requests.exceptions.JSONDecodeError:
            if "签到成功" in checkin_response.text:
                return {"success": True, "message": "签到成功"}
            return {"success": False, "message": f"签到失败: {checkin_response.text[:50]}"}

        if not isinstance(checkin_data, dict):
            return {"success": False, "message": "签到响应格式错误"}
        if checkin_data.get("success") is True:
            return {
                "success": True,
                "message": checkin_data.get("message", "签到成功"),
            }

        message = checkin_data.get("message", checkin_data.get("msg", ""))
        if "已签到" in message:
            return {"success": True, "message": message}
        return {"success": False, "message": message or "签到失败"}
    except requests.exceptions.Timeout:
        return {"success": False, "message": "请求超时"}
    except requests.exceptions.RequestException as exc:
        return {"success": False, "message": f"请求失败: {exc}"}


def run(accounts: list[Account]) -> ServiceResult:
    """使用公共执行器逐账号完成 AirPort 登录与签到。"""
    return run_accounts(SERVICE_NAME, accounts, ACCOUNT_FIELDS, checkin, "email")
