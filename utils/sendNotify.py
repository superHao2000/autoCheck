"""可选通知渠道。"""

import base64
import hashlib
import hmac
import time
import urllib.parse
from collections.abc import Callable
from typing import Any

import requests

from . import config
from .http import NOTIFICATION_TIMEOUT
from .logger import log


JsonRequest = Callable[..., requests.Response]


def _value(name: str, default: str = "") -> str:
    """读取当前推送配置，避免缓存导入时尚未加载的旧配置。"""
    return str(config.PUSH.get(name, default) or default)


def _report(channel: str, response: dict[str, Any], success: bool) -> None:
    """记录渠道返回的推送状态。"""
    if success:
        log.info("%s 推送成功", channel)
    else:
        log.warning("%s 推送失败: %s", channel, response)


def _request_json(
    channel: str,
    request: JsonRequest,
    url: str,
    **kwargs: Any,
) -> dict[str, Any] | None:
    """执行一次 JSON 请求，并隔离网络或响应格式异常。"""
    try:
        response = request(url, timeout=NOTIFICATION_TIMEOUT, **kwargs)
        payload = response.json()
    except (requests.RequestException, ValueError) as exc:
        log.warning("%s 推送请求失败: %s", channel, exc)
        return None

    if not isinstance(payload, dict):
        log.warning("%s 推送失败: 响应格式错误", channel)
        return None
    return payload


def bark(title: str, content: str) -> None:
    """通过官方 Bark 服务推送 URL 编码后的标题和正文。"""
    token = _value("BARK")
    if not token:
        return

    response = _request_json(
        "Bark",
        requests.get,
        f"https://api.day.app/{token}/{urllib.parse.quote(title)}/{urllib.parse.quote(content)}",
    )
    if response is not None:
        _report("Bark", response, response.get("code") == 200)


def bark_push(title: str, content: str) -> None:
    """通过自建 Bark 服务推送。"""
    endpoint = _value("BARK_PUSH").rstrip("/")
    if not endpoint:
        return

    response = _request_json(
        "自建 Bark",
        requests.get,
        f"{endpoint}/{urllib.parse.quote(title)}/{urllib.parse.quote(content)}",
    )
    if response is not None:
        _report("自建 Bark", response, response.get("code") == 200)


def serverJ(title: str, content: str) -> None:
    """使用 Server 酱旧版接口发送 Markdown 正文。"""
    key = _value("PUSH_KEY")
    if not key:
        return

    response = _request_json(
        "Server 酱",
        requests.post,
        f"https://sc.ftqq.com/{key}.send",
        data={"text": title, "desp": content.replace("\n", "\n\n")},
    )
    if response is not None:
        data = response.get("data")
        success = isinstance(data, dict) and data.get("errno") == 0
        _report("Server 酱", response, success)


def telegram_bot(title: str, content: str) -> None:
    """调用 Telegram Bot API，配置代理时同时用于 HTTP 和 HTTPS。"""
    token, chat_id = _value("TG_BOT_TOKEN"), _value("TG_USER_ID")
    if not token or not chat_id:
        return

    host = _value("TG_API_HOST") or "https://api.telegram.org"
    if not host.startswith("http"):
        host = f"https://{host}"

    proxy_host, proxy_port = _value("TG_PROXY_IP"), _value("TG_PROXY_PORT")
    proxies = None
    if proxy_host and proxy_port:
        proxy = f"http://{proxy_host}:{proxy_port}"
        proxies = {"http": proxy, "https": proxy}

    response = _request_json(
        "Telegram",
        requests.post,
        f"{host.rstrip('/')}/bot{token}/sendMessage",
        data={
            "chat_id": chat_id,
            "text": f"{title}\n\n{content}",
            "disable_web_page_preview": "true",
        },
        proxies=proxies,
    )
    if response is not None:
        _report("Telegram", response, response.get("ok") is True)


def dingding_bot(title: str, content: str) -> None:
    """生成钉钉签名并发送文本机器人消息。"""
    token, secret = _value("DD_BOT_TOKEN"), _value("DD_BOT_SECRET")
    if not token or not secret:
        return

    timestamp = str(round(time.time() * 1000))
    signature = base64.b64encode(
        hmac.new(secret.encode(), f"{timestamp}\n{secret}".encode(), hashlib.sha256).digest()
    ).decode()
    url = (
        "https://oapi.dingtalk.com/robot/send"
        f"?access_token={token}&timestamp={timestamp}"
        f"&sign={urllib.parse.quote_plus(signature)}"
    )
    response = _request_json(
        "钉钉",
        requests.post,
        url,
        json={"msgtype": "text", "text": {"content": f"{title}\n\n{content}"}},
    )
    if response is not None:
        _report("钉钉", response, response.get("errcode") == 0)


def coolpush_bot(title: str, content: str) -> None:
    """通过 Qmsg/Cool Push 发送纯文本消息。"""
    key, mode = _value("QQ_SKEY"), _value("QQ_MODE")
    if not key or not mode:
        return

    response = _request_json(
        "Cool Push",
        requests.post,
        f"https://qmsg.zendee.cn/{mode}/{key}",
        data={"msg": f"{title}\n\n{content}"},
    )
    if response is not None:
        _report("Cool Push", response, response.get("code") == 0)


def pushplus_bot(title: str, content: str) -> None:
    """使用 PushPlus Token 发送签到结果。"""
    token = _value("PUSH_PLUS_TOKEN")
    if not token:
        return

    response = _request_json(
        "PushPlus",
        requests.post,
        "https://www.pushplus.plus/send",
        json={"token": token, "title": title, "content": content},
    )
    if response is not None:
        _report("PushPlus", response, response.get("code") == 200)


def wecom_key(title: str, content: str) -> None:
    """通过企业微信群机器人发送文本消息。"""
    key = _value("QYWX_KEY")
    if not key:
        return

    response = _request_json(
        "企业微信群机器人",
        requests.post,
        f"https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key={key}",
        json={"msgtype": "text", "text": {"content": f"{title}\n{content}"}},
    )
    if response is not None:
        _report("企业微信群机器人", response, response.get("errcode") == 0)


def fs_key(title: str, content: str) -> None:
    """通过飞书群机器人 Webhook 发送文本消息。"""
    key = _value("FS_KEY")
    if not key:
        return

    response = _request_json(
        "飞书",
        requests.post,
        f"https://open.feishu.cn/open-apis/bot/v2/hook/{key}",
        json={"msg_type": "text", "content": {"text": f"{title}\n{content}"}},
    )
    if response is not None:
        success = response.get("StatusCode") == 0 or response.get("code") == 0
        _report("飞书", response, success)


class WeCom:
    """企业微信应用消息客户端，负责 Token 获取和消息提交。"""

    def __init__(self, corpid: str, corpsecret: str, agentid: str) -> None:
        self.corpid = corpid
        self.corpsecret = corpsecret
        self.agentid = agentid

    def get_access_token(self) -> str:
        """获取企业微信应用访问令牌。"""
        response = requests.get(
            "https://qyapi.weixin.qq.com/cgi-bin/gettoken",
            params={"corpid": self.corpid, "corpsecret": self.corpsecret},
            timeout=NOTIFICATION_TIMEOUT,
        ).json()
        return response["access_token"]

    def send_text(self, message: str, touser: str) -> dict[str, Any]:
        """向指定成员或 @all 发送企业微信应用文本。"""
        return requests.post(
            "https://qyapi.weixin.qq.com/cgi-bin/message/send"
            f"?access_token={self.get_access_token()}",
            json={
                "touser": touser,
                "msgtype": "text",
                "agentid": self.agentid,
                "text": {"content": message},
            },
            timeout=NOTIFICATION_TIMEOUT,
        ).json()


def wecom_app(title: str, content: str) -> None:
    """按 QYWX_AM 的 corpid,corpsecret,touser,agentid 格式发送消息。"""
    parts = [part.strip() for part in _value("QYWX_AM").split(",") if part.strip()]
    if not parts:
        return
    if len(parts) != 4:
        log.warning("QYWX_AM 应包含 corpid,corpsecret,touser,agentid 四项")
        return

    try:
        response = WeCom(parts[0], parts[1], parts[3]).send_text(
            f"{title}\n\n{content}",
            parts[2],
        )
        _report("企业微信应用", response, response.get("errcode") == 0)
    except (KeyError, requests.RequestException, ValueError) as exc:
        log.warning("企业微信应用请求失败: %s", exc)


def one() -> str:
    """获取一条一言文本。"""
    response = _request_json(
        "一言",
        requests.get,
        "https://v1.hitokoto.cn/",
    )
    if response is None:
        raise ValueError("一言接口未返回有效响应")
    return f"{response['hitokoto']}\n————{response['from']}"


def _run_channel(channel: Callable[[str, str], None], title: str, content: str) -> None:
    """隔离单个通知渠道的意外异常。"""
    try:
        channel(title, content)
    except Exception:
        channel_name = getattr(channel, "__name__", channel.__class__.__name__)
        log.exception("通知渠道 %s 执行失败", channel_name)


def send(title: str, content: str) -> None:
    """将同一签到汇总分发到所有已配置的通知渠道。"""
    if _value("HITOKOTO"):
        try:
            content = f"{content}\n\n{one()}"
        except (KeyError, ValueError) as exc:
            log.warning("获取一言失败，继续发送原通知: %s", exc)

    channels = (
        bark,
        bark_push,
        serverJ,
        telegram_bot,
        dingding_bot,
        coolpush_bot,
        pushplus_bot,
        wecom_app,
    )
    for channel in channels:
        _run_channel(channel, title, content)

    if _value("QYWX_KEY"):
        for start in range(0, len(content) or 1, 2000):
            _run_channel(wecom_key, title, content[start : start + 2000])
    _run_channel(fs_key, title, content)
