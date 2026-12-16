#!/usr/bin/env python3
"""程序入口：自动发现签到服务，独立执行并汇总结果。"""

import argparse
import importlib
import pkgutil
import re
import signal
from collections.abc import Callable, Mapping
from concurrent.futures import ThreadPoolExecutor
from threading import Lock
from typing import NoReturn, cast

from utils import config, log
from utils.types import Account, Service, ServiceResult


# 仅保存本次运行中已执行服务的结果，供汇总和通知复用。
SUMMARY: dict[str, ServiceResult] = {}
SUMMARY_LOCK = Lock()
MAX_NOTIFICATION_MESSAGE_LENGTH = 300
SENSITIVE_MESSAGE_PATTERN = re.compile(
    r"(?i)\b(password|passwd|cookie|token|secret|authorization)\b\s*[:=]\s*[^\s,;，；]+"
)


def signal_handler(_sig: int, _frame: object) -> NoReturn:
    """收到终止信号时以正常退出码结束当前进程。"""
    log.info("收到中断信号，正在退出...")
    raise SystemExit(0)


def empty_result() -> ServiceResult:
    """返回统一的空结果结构，供未配置服务使用。"""
    return {"total": 0, "success": 0, "failed": 0, "details": []}


def _service_from_module(module_name: str, default_name: str) -> Service:
    """导入服务模块并读取其元数据，失败时返回默认定义。"""
    default_filename = f"{default_name}.json"
    default_env_key = f"{default_name.upper()}_ACCOUNTS"
    try:
        module = importlib.import_module(module_name)
    except Exception:
        log.exception("发现签到模块 %s 时出错", module_name)
        return Service(default_name, module_name, default_filename, default_env_key)

    return Service(
        name=getattr(module, "SERVICE_NAME", default_name),
        module=module_name,
        config_filename=getattr(module, "CONFIG_FILENAME", default_filename),
        env_key=getattr(module, "ENV_KEY", default_env_key),
    )


def discover_services() -> list[Service]:
    """扫描 ``checkin`` 包，将公开模块转换为服务定义。"""
    import checkin

    services: list[Service] = []
    service_names: set[str] = set()
    for module_info in pkgutil.iter_modules(checkin.__path__):
        if module_info.name.startswith("_"):
            continue

        module_name = f"checkin.{module_info.name}"
        service = _service_from_module(module_name, module_info.name)
        if service.name in service_names:
            log.error("签到服务名称重复：%s，已跳过模块 %s", service.name, module_name)
            continue

        service_names.add(service.name)
        services.append(service)
    return services


def _failed_result(account_count: int, message: str) -> ServiceResult:
    """构造服务导入或执行异常时使用的统一失败结果。"""
    return {
        "total": account_count,
        "success": 0,
        "failed": account_count,
        "details": [{"success": False, "message": message}],
    }


def run_task(service: Service, accounts: list[Account]) -> ServiceResult:
    """执行一个服务，并将导入或实现异常转换为该服务的失败结果。"""
    if not accounts:
        log.info("%s 没有配置账号，跳过", service.name)
        return empty_result()

    log.info("========== %s 开始签到 (共 %s 个账号) ==========", service.name, len(accounts))
    try:
        module = importlib.import_module(service.module)
        task_func = cast(Callable[[list[Account]], ServiceResult], getattr(module, "run"))
        result = task_func(accounts)
        if not is_valid_result(result, len(accounts)):
            raise TypeError("服务 run() 必须返回完整且有效的结果字典")
    except Exception as exc:
        log.exception("%s 任务异常", service.name)
        result = _failed_result(len(accounts), str(exc))

    with SUMMARY_LOCK:
        SUMMARY[service.name] = result
    log.info(
        "========== %s 签到完成: 成功 %s/%s ==========",
        service.name,
        result.get("success", 0),
        result.get("total", 0),
    )
    return result


def is_valid_result(result: object, expected_total: int) -> bool:
    """校验服务结果结构，避免无效结果被误判为成功。"""
    if not isinstance(result, dict):
        return False

    required = ("total", "success", "failed", "details")
    if not all(key in result for key in required):
        return False

    total = result["total"]
    success = result["success"]
    failed = result["failed"]
    details = result["details"]
    return (
        isinstance(total, int)
        and isinstance(success, int)
        and isinstance(failed, int)
        and isinstance(details, list)
        and total == expected_total
        and success >= 0
        and failed >= 0
        and success + failed == total
    )


def _safe_notification_message(message: object) -> str:
    """清理账号结果信息，避免服务端回显的凭据进入第三方通知。"""
    text = re.sub(r"\s+", " ", str(message or "未提供结果")).strip()
    text = SENSITIVE_MESSAGE_PATTERN.sub(r"\1=已隐藏", text)
    if len(text) > MAX_NOTIFICATION_MESSAGE_LENGTH:
        return f"{text[:MAX_NOTIFICATION_MESSAGE_LENGTH]}…"
    return text


def format_notification(summary: Mapping[str, ServiceResult]) -> str:
    """将已执行服务的统一结果格式化为安全通知正文。"""
    sections: list[str] = []
    total_success = 0
    total_failed = 0

    for service_name, result in summary.items():
        total = result.get("total", 0)
        success = result.get("success", 0)
        failed = result.get("failed", 0)
        total_success += success
        total_failed += failed

        heading = f"{service_name}：成功 {success}/{total}"
        if failed:
            heading += f"，失败 {failed}"
        lines = [heading]

        for detail in result.get("details", []):
            account_name = detail.get("username") or "账号"
            state = "✓" if detail.get("success") else "✗"
            if detail.get("success"):
                message = _safe_notification_message(detail.get("message"))
            else:
                message = "签到失败"
            lines.append(f"  {state} {account_name}：{message}")

        sections.append("\n".join(lines))

    sections.append(f"签到汇总：成功 {total_success}，失败 {total_failed}")
    return "\n\n".join(sections)


def send_notification() -> None:
    """在全部签到结束后发送汇总，推送失败不会改变签到结果。"""
    if not config.PUSH:
        return

    try:
        from utils.sendNotify import send

        send("AutoCheck 签到结果", format_notification(SUMMARY))
    except Exception:
        log.exception("推送通知失败")


def _run_services(services: list[Service], accounts: dict[str, list[Account]], parallel: bool) -> None:
    """按配置依次或并行执行服务，并恢复通知中的服务顺序。"""
    if not parallel or len(services) < 2:
        for service in services:
            run_task(service, accounts.get(service.name, []))
        return

    with ThreadPoolExecutor(max_workers=len(services)) as executor:
        futures = [
            executor.submit(run_task, service, accounts.get(service.name, []))
            for service in services
        ]
        for future in futures:
            future.result()

    ordered_summary = {
        service.name: SUMMARY[service.name]
        for service in services
        if service.name in SUMMARY
    }
    with SUMMARY_LOCK:
        SUMMARY.clear()
        SUMMARY.update(ordered_summary)


def main(local_only: bool = False, notify: bool = True, parallel: bool = False) -> int:
    """加载配置、依次执行已发现服务，并返回适合调度器的退出码。"""
    log.info("========== AutoCheck 开始 ==========")
    services = discover_services()
    runtime_config = config.load_all_configs(services, local_only=local_only)
    SUMMARY.clear()
    signal.signal(signal.SIGINT, signal_handler)
    signal.signal(signal.SIGTERM, signal_handler)

    _run_services(services, runtime_config.accounts, parallel)

    total_success = sum(result.get("success", 0) for result in SUMMARY.values())
    total_failed = sum(result.get("failed", 0) for result in SUMMARY.values())
    log.info("========== 签到汇总：成功 %s，失败 %s ==========", total_success, total_failed)
    if notify:
        send_notification()
    return 0 if total_failed == 0 else 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="执行 AutoCheck 签到任务")
    parser.add_argument("--local-only", action="store_true", help="只读取本地 JSON 配置，不读取环境变量")
    parser.add_argument("--no-notify", action="store_true", help="不发送汇总通知")
    parser.add_argument("--parallel", action="store_true", help="并行执行不同服务，缩短整体等待时间")
    arguments = parser.parse_args()
    notify = not (arguments.no_notify or arguments.local_only)
    raise SystemExit(main(local_only=arguments.local_only, notify=notify, parallel=arguments.parallel))
