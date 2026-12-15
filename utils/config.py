"""配置加载器：统一处理本地 JSON、单服务环境变量和聚合环境变量。"""

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .logger import log
from .types import Account, Service


# 所有配置路径均相对项目根目录计算，避免依赖启动时的工作目录。
ROOT_PATH = Path(__file__).resolve().parents[1]
SERVICE_CONFIG_DIR = ROOT_PATH / "config"
PUSH_CONFIG = SERVICE_CONFIG_DIR / "push.json"
ACCOUNTS_BUNDLE_ENV_KEY = "AUTOCHECK_ACCOUNTS"

# 仅为站点地址在同一账号组中固定的服务声明可继承字段。
SERVICE_SHARED_FIELDS: dict[str, tuple[str, ...]] = {
    "YuChen": ("url",),
    "GlaDos": ("url",),
    "JavBus": ("url",),
}

# 用于判断同一服务中的同一账号。字段值不会写入日志，避免泄露凭据。
SERVICE_ACCOUNT_ID_FIELDS: dict[str, tuple[str, ...]] = {
    "YuChen": ("url", "username"),
    "GlaDos": ("url", "cookies"),
    "AirPort": ("base_url", "email"),
    "JavBus": ("url", "cookies"),
}


@dataclass(frozen=True)
class RuntimeConfig:
    """一次运行所需的账号、推送和 User-Agent 配置。"""

    accounts: dict[str, list[Account]]
    push: dict[str, Any]
    user_agent: str


# 兼容服务模块和外部调用方读取已加载的运行期配置。
ACCOUNT: dict[str, list[Account]] = {}
PUSH: dict[str, Any] = {}
USER_AGENT = ""


def read_json(path: Path) -> Any:
    """读取一个 JSON 文件，不存在时返回 None。"""
    if not path.exists():
        return None
    try:
        with path.open("r", encoding="utf-8") as file:
            return json.load(file)
    except json.JSONDecodeError as exc:
        raise ValueError(f"配置文件格式错误: {path}") from exc


def _shared_account_fields(value: dict[str, Any], service: str) -> dict[str, Any]:
    """提取该服务允许在账号组顶层共享的非空字段。"""
    return {
        field: value[field]
        for field in SERVICE_SHARED_FIELDS.get(service, ())
        if value.get(field)
    }


def _accounts_from_value(value: Any, source: str, service: str) -> list[Account]:
    """校验账号列表格式，并合并顶层标准共享字段。"""
    shared_fields: dict[str, Any] = {}
    if isinstance(value, dict):
        shared_fields = _shared_account_fields(value, service)
        value = value.get("accounts", [])

    if value is None:
        return []
    if not isinstance(value, list):
        log.warning("%s 的账号配置必须是列表，已跳过", source)
        return []

    accounts: list[Account] = []
    for index, account in enumerate(value, start=1):
        if not isinstance(account, dict):
            log.warning("%s 第 %s 个账号不是对象，已跳过", source, index)
            continue
        accounts.append({**shared_fields, **account})
    return accounts


def _load_accounts_bundle() -> dict[str, Any]:
    """解析可选的 AUTOCHECK_ACCOUNTS 聚合 JSON 对象。"""
    raw = os.environ.get(ACCOUNTS_BUNDLE_ENV_KEY)
    if not raw:
        return {}
    try:
        value = json.loads(raw)
    except json.JSONDecodeError:
        log.warning("环境变量 %s 不是有效 JSON，已忽略", ACCOUNTS_BUNDLE_ENV_KEY)
        return {}
    if not isinstance(value, dict):
        log.warning("环境变量 %s 必须是 JSON 对象，已忽略", ACCOUNTS_BUNDLE_ENV_KEY)
        return {}
    return value


def _account_identity(service: str, account: Account) -> str:
    """生成仅供内存比较的账号标识。"""
    fields = SERVICE_ACCOUNT_ID_FIELDS.get(service)
    if fields and all(account.get(field) for field in fields):
        value = {field: account[field] for field in fields}
    else:
        # 字段不完整时使用完整对象，避免误判不同配置为同一账号。
        value = account
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)


def _merge_accounts(
    service: str,
    sources: list[tuple[str, list[Account]]],
) -> list[Account]:
    """按来源优先级合并账号，并跳过重复账号。"""
    accounts: list[Account] = []
    identities: set[str] = set()
    for source, source_accounts in sources:
        for account in source_accounts:
            identity = _account_identity(service, account)
            if identity in identities:
                log.info("%s 检测到重复账号，已跳过来自 %s 的低优先级配置", service, source)
                continue
            identities.add(identity)
            accounts.append(account)
    return accounts


def load_service_accounts(service: str, filename: str, env_key: str) -> list[Account]:
    """合并三类账号来源，高优先级账号优先。"""
    sources: list[tuple[str, list[Account]]] = []

    environment_value = os.environ.get(env_key)
    if environment_value:
        source = f"环境变量 {env_key}"
        try:
            value = json.loads(environment_value)
        except json.JSONDecodeError:
            log.warning("环境变量 %s 不是有效 JSON，已跳过该来源", env_key)
        else:
            sources.append((source, _accounts_from_value(value, source, service)))

    bundle = _load_accounts_bundle()
    bundle_key = next(
        (key for key in (Path(filename).stem, service, env_key) if key in bundle),
        None,
    )
    if bundle_key is not None:
        source = f"环境变量 {ACCOUNTS_BUNDLE_ENV_KEY}.{bundle_key}"
        sources.append((source, _accounts_from_value(bundle[bundle_key], source, service)))

    config_path = SERVICE_CONFIG_DIR / filename
    try:
        local_value = read_json(config_path)
    except ValueError as exc:
        # 本地文件损坏不应使可用的环境变量账号失效。
        log.warning("%s 配置加载失败，已跳过该来源：%s", service, exc)
    else:
        if local_value is not None:
            source = str(config_path)
            sources.append((source, _accounts_from_value(local_value, source, service)))

    return _merge_accounts(service, sources)


def load_local_service_accounts(service: str, filename: str) -> list[Account]:
    """只从指定本地 JSON 文件加载账号。"""
    config_path = SERVICE_CONFIG_DIR / filename
    local_value = read_json(config_path)
    if local_value is None:
        return []
    return _accounts_from_value(local_value, str(config_path), service)


def load_push_config() -> dict[str, Any]:
    """加载推送配置，环境变量 PUSH_CONFIG 优先于本地文件。"""
    raw = os.environ.get("PUSH_CONFIG")
    if raw:
        try:
            value = json.loads(raw)
        except json.JSONDecodeError:
            log.warning("环境变量 PUSH_CONFIG 不是有效 JSON，已忽略")
            return {}
        return value if isinstance(value, dict) else {}

    value = read_json(PUSH_CONFIG)
    return value if isinstance(value, dict) else {}


def load_all_configs(services: list[Service], local_only: bool = False) -> RuntimeConfig:
    """为已发现服务刷新运行期配置，并隔离单个服务的配置错误。"""
    global ACCOUNT, PUSH, USER_AGENT

    accounts_by_service: dict[str, list[Account]] = {}
    for service in services:
        try:
            if local_only:
                accounts = load_local_service_accounts(service.name, service.config_filename)
            else:
                accounts = load_service_accounts(
                    service.name,
                    service.config_filename,
                    service.env_key,
                )
        except ValueError as exc:
            log.error("%s 配置加载失败，已跳过：%s", service.name, exc)
            accounts = []
        accounts_by_service[service.name] = accounts

    push = {} if local_only else load_push_config()
    configured_user_agent = "" if local_only else os.environ.get("USER_AGENT") or push.get("USER_AGENT", "")
    runtime_config = RuntimeConfig(
        accounts={name: accounts for name, accounts in accounts_by_service.items() if accounts},
        push=push,
        user_agent=str(configured_user_agent) if configured_user_agent else "",
    )

    ACCOUNT = runtime_config.accounts
    PUSH = runtime_config.push
    USER_AGENT = runtime_config.user_agent
    log.debug("已加载账号数: %s", {name: len(accounts) for name, accounts in accounts_by_service.items()})
    return runtime_config
