"""多账号签到服务的公共执行器。"""

import random
import time
from collections.abc import Collection, Mapping
from typing import Any

from .logger import log
from .types import Account, CheckinFunction, CheckinResult, ServiceResult


AccountFields = Collection[str]
MAX_RETRIES = 3
MIN_DELAY_SECONDS = 5
MAX_DELAY_SECONDS = 10


def _standard_account(account: Mapping[str, Any], fields: AccountFields) -> Account:
    """只读取标准字段，返回供站点 checkin 使用的参数字典。"""
    return {name: account.get(name, "") for name in fields}


def _wait_random_delay(service_name: str, reason: str) -> None:
    """在重试或账号切换前随机等待，降低连续请求对站点的压力。"""
    delay = random.randint(MIN_DELAY_SECONDS, MAX_DELAY_SECONDS)
    log.info("%s %s，等待 %s 秒", service_name, reason, delay)
    time.sleep(delay)


def _account_name(values: Account, display_field: str | None, index: int) -> str:
    """生成日志和通知中使用的账号显示名。"""
    if display_field and values.get(display_field):
        return str(values[display_field])
    return f"账号{index}"


def _run_with_retries(
    service_name: str,
    display_name: str,
    values: Account,
    checkin: CheckinFunction,
) -> CheckinResult:
    """执行单个账号，并按服务返回的 retryable 标记决定是否重试。"""
    max_attempts = MAX_RETRIES + 1
    for attempt in range(1, max_attempts + 1):
        try:
            result = checkin(**values)
            if not isinstance(result, dict):
                raise TypeError("checkin() 必须返回字典")
            result = dict(result)
        except Exception as exc:
            log.exception("%s %s 第 %s 次签到执行异常", service_name, display_name, attempt)
            result = {"success": False, "message": f"执行异常: {exc}"}

        should_stop = (
            result.get("success")
            or result.get("retryable") is False
            or attempt >= max_attempts
        )
        if should_stop:
            return result

        log.warning(
            "%s %s 第 %s/%s 次签到失败，准备重试: %s",
            service_name,
            display_name,
            attempt,
            max_attempts,
            result.get("message", "未知错误"),
        )
        _wait_random_delay(service_name, "准备重试")

    raise RuntimeError("签到重试流程未返回结果")


def run_accounts(
    service_name: str,
    accounts: list[Account],
    fields: AccountFields,
    checkin: CheckinFunction,
    display_field: str | None = None,
) -> ServiceResult:
    """逐账号执行签到，并隔离配置或单账号错误。"""
    results: ServiceResult = {
        "total": len(accounts),
        "success": 0,
        "failed": 0,
        "details": [],
    }
    required_names = "/".join(sorted(fields))
    has_run_account = False

    for index, account in enumerate(accounts, start=1):
        values = _standard_account(account, fields)
        display_name = _account_name(values, display_field, index)
        if not all(values.values()):
            result = {
                "username": display_name,
                "success": False,
                "message": f"缺少必要配置 ({required_names})",
            }
            results["failed"] += 1
            results["details"].append(result)
            log.warning("%s %s 配置不完整，跳过", service_name, display_name)
            continue

        if has_run_account:
            _wait_random_delay(service_name, "切换到下一个账号")
        has_run_account = True
        log.info("%s 开始签到: %s", service_name, display_name)

        result = _run_with_retries(service_name, display_name, values, checkin)
        result.pop("retryable", None)
        result["username"] = display_name
        results["details"].append(result)

        if result.get("success"):
            results["success"] += 1
            log.info(
                "%s 签到成功: %s - %s",
                service_name,
                display_name,
                result.get("message", "签到成功"),
            )
        else:
            results["failed"] += 1
            log.warning(
                "%s 签到失败: %s - %s",
                service_name,
                display_name,
                result.get("message", "未知错误"),
            )

    return results
