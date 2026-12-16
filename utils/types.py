"""项目中共享的运行时类型定义。"""

from dataclasses import dataclass
from typing import Any, Callable, TypeAlias


Account: TypeAlias = dict[str, Any]
CheckinResult: TypeAlias = dict[str, Any]
ServiceResult: TypeAlias = dict[str, Any]
CheckinFunction: TypeAlias = Callable[..., CheckinResult]


@dataclass(frozen=True)
class Service:
    """可被自动执行的签到服务及其配置定位信息。"""

    name: str
    module: str
    config_filename: str
    env_key: str
