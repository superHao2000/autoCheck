"""Sub2API-compatible daily check-in for panels exposing the redeem API."""

from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any
from urllib.parse import urlparse

import requests

from utils import config
from utils.http import CHECKIN_TIMEOUT, DEFAULT_USER_AGENT
from utils.service_runner import run_accounts
from utils.types import Account, CheckinResult, ServiceResult


SERVICE_NAME = "Sub2API"
CONFIG_FILENAME = "sub2api.json"
ENV_KEY = "SUB2API_ACCOUNTS"
ACCOUNT_FIELDS = ("url", "email", "password")
TIMEZONE = "Asia/Shanghai"
SHANGHAI_TZ = timezone(timedelta(hours=8))
AUTH_FAILURE_STATUSES = {401, 403}
ALREADY_CHECKED_MARKERS = (
    "already checked",
    "already_checked",
    "checkin_already_done",
    "already signed",
    "已签到",
    "已签过",
)


def _response_data(response: requests.Response) -> tuple[dict[str, Any] | None, str | None]:
    """Read a Sub2API JSON envelope without exposing its response body in logs."""
    try:
        body = response.json()
    except (requests.exceptions.JSONDecodeError, ValueError):
        return None, "站点返回了无法识别的响应"

    if not isinstance(body, dict):
        return None, "站点返回了无法识别的响应"

    code = body.get("code")
    if code not in (None, 0, "0"):
        message = str(body.get("message") or body.get("error") or "")
        return None, f"{code} {message}".strip() or "站点请求失败"

    data = body.get("data", body)
    if not isinstance(data, dict):
        return None, "站点返回了无法识别的响应"
    return data, None


def _already_checked(message: str) -> bool:
    """Recognize duplicate check-in responses from compatible panels."""
    lowered = message.lower()
    return any(marker in lowered for marker in ALREADY_CHECKED_MARKERS)


def _format_reward(value: object) -> str:
    """Format a returned reward without unnecessary decimal zeroes."""
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return str(value)
    return format(number.normalize(), "f")


def _format_balance(value: object) -> str:
    """Format the account balance with exactly two fractional digits."""
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return str(value)
    if not number.is_finite():
        return str(value)
    return format(number.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP), ".2f")


def _success_message(data: dict[str, Any], already_checked: bool = False) -> str:
    reward = data.get("reward")
    consecutive_days = data.get("consecutive_days")
    balance = data.get("account_balance")
    details: list[str] = []
    if reward is not None:
        details.append(f"奖励 {_format_reward(reward)} 元")
    if consecutive_days is not None:
        details.append(f"连续签到 {consecutive_days} 天")
    if balance is not None:
        details.append(f"当前余额 {_format_balance(balance)} 元")

    prefix = "今日已签到" if already_checked else "签到成功"
    return f"{prefix}，{'，'.join(details)}" if details else prefix


def _current_balance(
    session: requests.Session,
    api_url: str,
    headers: dict[str, str],
) -> Decimal | None:
    """Read only the balance field from the authenticated account endpoint."""
    try:
        response = session.get(
            f"{api_url}/auth/me",
            params={"timezone": TIMEZONE},
            headers=headers,
            timeout=CHECKIN_TIMEOUT,
        )
        if response.status_code >= 400:
            return None
        data, _ = _response_data(response)
        if data is None or data.get("balance") is None:
            return None
        balance = Decimal(str(data["balance"]))
        return balance if balance.is_finite() else None
    except (requests.RequestException, InvalidOperation, ValueError):
        return None


def _validate_base_url(url: str) -> str | None:
    """Return a normalized base URL when it has an HTTP(S) origin."""
    base_url = url.strip().rstrip("/")
    parsed = urlparse(base_url)
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or parsed.username
        or parsed.password
        or parsed.query
        or parsed.fragment
    ):
        return None
    return base_url


def checkin(url: str, email: str, password: str) -> CheckinResult:
    """Log in and check in through the Sub2API redeem endpoint.

    API keys created for model requests are not account access tokens. This
    adapter uses the panel's email/password login to obtain a short-lived
    bearer access token for the status and check-in calls.
    """
    base_url = _validate_base_url(url)
    if not base_url:
        return {"success": False, "message": "Sub2API 站点地址无效", "retryable": False}

    api_url = f"{base_url}/api/v1"
    headers = {
        "Accept": "application/json",
        "User-Agent": config.USER_AGENT or DEFAULT_USER_AGENT,
        "Referer": f"{base_url}/",
    }

    try:
        with requests.Session() as session:
            login_response = session.post(
                f"{api_url}/auth/login",
                json={"email": email, "password": password},
                headers=headers,
                timeout=CHECKIN_TIMEOUT,
            )
            if login_response.status_code in AUTH_FAILURE_STATUSES:
                return {"success": False, "message": "Sub2API 登录失败，请检查账号密码", "retryable": False}
            if login_response.status_code == 429 or login_response.status_code >= 500:
                login_response.raise_for_status()

            login_data, login_error = _response_data(login_response)
            if login_data is None:
                lowered = login_error.lower() if login_error else ""
                if any(marker in lowered for marker in ("captcha", "turnstile", "verification", "验证码", "二次验证")):
                    message = "Sub2API 登录需要验证码或额外验证，暂不支持自动完成"
                else:
                    message = "Sub2API 登录失败，请检查账号密码或站点登录要求"
                return {"success": False, "message": message, "retryable": False}
            if login_response.status_code >= 400:
                return {"success": False, "message": "Sub2API 登录失败，请检查账号密码或站点登录要求", "retryable": False}

            access_token = login_data.get("access_token")
            if not access_token:
                if login_data.get("temp_token") or login_data.get("requires_email_verification"):
                    message = "Sub2API 登录需要额外验证，暂不支持自动完成"
                else:
                    message = "Sub2API 登录响应中缺少访问令牌"
                return {"success": False, "message": message, "retryable": False}

            auth_headers = {**headers, "Authorization": f"Bearer {access_token}"}
            month = datetime.now(SHANGHAI_TZ).strftime("%Y-%m")
            status_response = session.get(
                f"{api_url}/redeem/checkin",
                params={
                    "month": month,
                    "page": 1,
                    "page_size": 20,
                    "timezone": TIMEZONE,
                },
                headers=auth_headers,
                timeout=CHECKIN_TIMEOUT,
            )
            if status_response.status_code in AUTH_FAILURE_STATUSES:
                return {"success": False, "message": "Sub2API 登录状态无效", "retryable": False}
            if status_response.status_code == 429 or status_response.status_code >= 500:
                status_response.raise_for_status()
            if status_response.status_code >= 400:
                return {"success": False, "message": "Sub2API 签到状态读取失败", "retryable": False}

            status_data, status_error = _response_data(status_response)
            if status_data is None:
                return {"success": False, "message": f"Sub2API 签到状态读取失败：{status_error}"}
            if status_data.get("enabled") is False:
                return {"success": False, "message": "Sub2API 站点当前未开放签到", "retryable": False}
            if not isinstance(status_data.get("checked_in"), bool):
                return {"success": False, "message": "Sub2API 签到状态格式不兼容", "retryable": False}
            if status_data["checked_in"]:
                status_data = {**status_data, "account_balance": _current_balance(session, api_url, auth_headers)}
                return {"success": True, "message": _success_message(status_data, already_checked=True)}

            checkin_response = session.post(
                f"{api_url}/redeem/checkin",
                json={},
                headers=auth_headers,
                timeout=CHECKIN_TIMEOUT,
            )
            if checkin_response.status_code in AUTH_FAILURE_STATUSES:
                return {"success": False, "message": "Sub2API 登录状态无效", "retryable": False}
            if checkin_response.status_code == 429 or checkin_response.status_code >= 500:
                checkin_response.raise_for_status()

            checkin_data, checkin_error = _response_data(checkin_response)
            if checkin_response.status_code == 409 and _already_checked(checkin_error or ""):
                balance = _current_balance(session, api_url, auth_headers)
                return {
                    "success": True,
                    "message": _success_message({"account_balance": balance}, already_checked=True),
                }
            if checkin_data is None:
                if _already_checked(checkin_error or ""):
                    balance = _current_balance(session, api_url, auth_headers)
                    return {
                        "success": True,
                        "message": _success_message({"account_balance": balance}, already_checked=True),
                    }
                if checkin_response.status_code >= 400:
                    return {"success": False, "message": "Sub2API 签到请求失败", "retryable": False}
                return {"success": False, "message": "Sub2API 签到请求失败"}

            if checkin_response.status_code >= 400:
                return {"success": False, "message": "Sub2API 签到请求失败", "retryable": False}

            checkin_data = {**checkin_data, "account_balance": _current_balance(session, api_url, auth_headers)}
            return {"success": True, "message": _success_message(checkin_data)}
    except requests.RequestException as exc:
        # Request exception text does not contain the email or password because
        # credentials are sent in a JSON body rather than in the request URL.
        return {"success": False, "message": f"Sub2API 请求失败：{exc}"}


def run(accounts: list[Account]) -> ServiceResult:
    """Run configured accounts through the shared executor."""
    return run_accounts(SERVICE_NAME, accounts, ACCOUNT_FIELDS, checkin)
