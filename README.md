# AutoCheck

轻量的多服务签到工具。目前内置 YuChen、GlaDos、AirPort、JavBus 与 Sub2API 兼容签到；每个服务独立运行，单个账号或服务失败不会阻断其余任务。

## 支持的网站

| 网站/服务 | 网站用途                                       | 本项目执行的操作               | 认证方式                 |
| --------- | ---------------------------------------------- | ------------------------------ | ------------------------ |
| YuChen    | 提供账号登录的 iOS 资源服务站点。              | 登录后调用每日签到接口。 | 账号、密码与站点首页 URL |
| GlaDos    | Railgun 网络服务与用户账户管理平台。           | 调用官方签到接口并显示积分。   | 站点首页 URL、登录 Cookie |
| AirPort   | 泛指机场订阅服务面板；具体站点由用户自行填写。 | 登录面板后请求用户签到接口。   | 站点地址、邮箱、密码     |
| JavBus    | 影片资料检索网站。                             | 向站点签到地址发送已登录会话。 | 站点地址与登录 Cookie    |
| Sub2API   | 使用 Sub2API 签到接口的 AI 中转站面板。       | 登录后读取签到状态，再领取每日奖励。 | 站点地址、邮箱、密码 |

> 不同 AirPort 站点的接口实现可能不同；本项目当前适配 `/auth/login` 和 `/user/checkin` 路径。请仅对你有权使用的账户和站点执行签到。
> Sub2API 衍生站点也可能修改签到路由；当前适配 `/api/v1/auth/login` 与 `/api/v1/redeem/checkin`，可用于 APIFuli 及采用相同接口的站点。它使用登录访问令牌，创建模型调用用的 API Key 不能代替登录凭据。若站点启用了验证码或额外验证，自动登录会明确失败，不会尝试绕过验证。

## 快速开始

要求：Python 3.10+。

```powershell
cd E:\Code\Github\autoCheck
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe main.py
```

不同服务之间可以并行执行，以减少多个站点连续等待造成的总耗时：

```powershell
.\.venv\Scripts\python.exe main.py --parallel
```

同一服务内的账号仍按顺序执行，并保留重试和账号切换等待。

程序会自动发现 `checkin/` 下的服务模块：已配置账号的服务会执行，未配置的服务会跳过。

## 配置

运行期配置统一使用 JSON。真实配置已被 Git 忽略，仓库只保留可安全提交的 `*.example.json` 模板。

```text
config/
├── <服务>.json                 # 本地真实配置，Git 忽略
├── push.json                   # 本地真实推送配置，Git 忽略
└── services/
    ├── yuchen.example.json
    ├── glados.example.json
    ├── airport.example.json
    ├── javbus.example.json
    ├── sub2api.example.json
    └── push.example.json
```

先复制需要的模板，再填写本地账号。例如 YuChen：

```powershell
Copy-Item config/services/yuchen.example.json config/yuchen.json
```

Sub2API 兼容站点使用对应模板：

```powershell
Copy-Item config/services/sub2api.example.json config/sub2api.json
```

```json
{
  "url": "https://your-yuchen-site.example/",
  "accounts": [
    {
      "username": "your_username",
      "password": "your_password"
    }
  ]
}
```

其他服务的账号字段如下：

| 服务    | 本地文件         | 必填字段                              |
| ------- | ---------------- | ------------------------------------- |
| YuChen  | `config/yuchen.json`  | `url`、`username`、`password`   |
| GlaDos  | `config/glados.json`  | `url`、`cookies`                    |
| AirPort | `config/airport.json` | `base_url`、`email`、`password` |
| JavBus  | `config/javbus.json`  | `url`、`cookies`                  |
| Sub2API | `config/sub2api.json` | `url`、`email`、`password`       |

每个文件均支持多账号：将多个对象加入 `accounts` 数组即可。

YuChen 的多个账号共用同一站点时，可将 `url` 写在顶层；账号内单独填写的 `url` 会覆盖顶层值。

GlaDos 的多个账号同样可将 `url` 写在顶层（例如 `https://railgun.info`），各账号只需填写 `cookies`；账号内单独填写的 `url` 会覆盖顶层值。签到成功日志会显示本次获得积分和当前总积分。

JavBus 的多个账号也支持顶层共享 `url`（模板默认 `https://www.javbus.com`），各账号只需填写 `cookies`；账号内单独填写的 `url` 会覆盖顶层值。该服务访问已登录论坛首页触发自动签到，不调用当前会返回年龄验证页面的 `/checkin` 地址。成功日志会显示本次与当前金钱/里程，以及按每日登录 `+1` 里程估算的下一等级剩余天数。

Sub2API 的多个账号也支持顶层共享 `url`，账号分别填写邮箱和密码。签到按北京时间读取当月状态，只有尚未签到时才提交领取请求。成功日志和通知会显示奖励、连续签到天数和当前余额。
账号密码会发送到配置的中转站登录接口，配置站点地址时应使用 HTTPS。

> 配置仅接受上表列出的标准字段名；`user`、`pass`、`cookie`、`site_url` 等旧字段不会自动转换，缺少标准字段的账号会被该服务跳过。

### 生产运行的配置来源优先级

每个服务会读取以下全部来源并按优先级合并账号：

1. 单服务环境变量，例如 `YUCHEN_ACCOUNTS`（最高优先级）；
2. 聚合环境变量 `AUTOCHECK_ACCOUNTS`；
3. 本地 `config/<服务>.json`（最低优先级）。

同一服务的账号会按上述顺序保留；重复账号只保留优先级更高的一项，日志会提示检测到重复账号，但不会输出账号或凭据。三个来源都没有有效账号时，服务才会被跳过。

> 此优先级仅适用于 `main.py`、GitHub Actions 和青龙的生产运行；下方的本地真实测试只读取本地 JSON，不读取环境变量。

单服务环境变量的值是 JSON 数组：

```json
[
  {"url": "https://your-site.example/checkin", "username": "user", "password": "secret"}
]
```

聚合变量适合 GitHub Actions 新增服务，无须修改工作流：

```json
{
  "yuchen": [
    {"url": "https://your-site.example/checkin", "username": "user", "password": "secret"}
  ],
  "sub2api": [
    {"url": "https://your-sub2api-panel.example", "email": "user@example.com", "password": "secret"}
  ],
  "example": [
    {"token": "secret"}
  ]
}
```

### 推送配置（可选）

复制 `config/services/push.example.json` 为 `config/push.json` 后可配置通知。支持 Bark、Telegram、钉钉、PushPlus、企业微信与飞书。未配置任何渠道时不会发送通知。

```powershell
Copy-Item config/services/push.example.json config/push.json
```

也可在调度器中使用 `PUSH_CONFIG` 环境变量传入同样的 JSON 对象。

通知正文会显示已执行服务的成功数、每个账号的签到结果，以及服务返回的积分或里程信息。失败账号会显示经过安全清理的失败原因；密码、Cookie 和 Token 不会写入通知。

## 运行与测试

`Test` 保留完整代码、测试和智能体资料，是后续开发的集成分支；`master` 保留生产文件及执行同步所需的 GitHub Actions 工作流。
所有功能、修复和重构均从 `Test` 创建开发分支，验证后先合并回 `Test`。推送到远端 `Test` 后，GitHub Actions 会在只读作业中验证该提交；测试通过后，独立的写入作业逐条生成生产镜像提交并推送到 `master`。
镜像提交保留来源提交的作者和说明，并附加来源 SHA。只修改测试或开发资料的提交会生成空镜像提交，以保留提交记录；`tests/`、`.agents/`、根目录 `AGENTS.md` 和测试专用配置不会进入 `master`。生产配置模板 `config/services/*.example.json` 会同步。
`.github/workflows/test-push-signal.yml` 位于 `Test`，只报告分支更新。`.github/workflows/sync-test-to-master.yml` 与 `.github/scripts/sync_test_to_master.py` 位于默认分支 `master`，作为可信发布自动化单独维护，不随 `Test` 文件树更新。发布工作流在只读作业中验证来源提交，再由独立写入作业把 `Test` 提交作为 Git 数据读取并推送生产镜像。

首次启用时，先将发布工作流和同步脚本单独安装到 `master`。该安装提交的说明需包含 `AutoCheck-Test-Commit: 6f2c5051ff78d5bce10e2931151677ecef21f64f`，用来把现有 `Test` 基线映射到安装提交。之后再将验证信号工作流推送到 `Test`。在 GitHub Actions 仓库设置中允许工作流令牌写入内容，并确认 `master` 的分支保护规则允许该工作流推送。修改同步机制时需单独审查并更新生产分支。
创建提交、合并提交及推送仍按 `AGENTS.md` 逐次取得授权。

### 离线测试

离线测试使用 Mock 验证请求和解析逻辑，不读取真实配置，也不会访问网站：

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -t . -v
```

### 本地真实签到

直接运行一个服务的测试文件时，只读取该服务对应的本地 JSON，不读取环境变量，也不会发送通知：

```powershell
.\.venv\Scripts\python.exe -m tests.test_yuchen
.\.venv\Scripts\python.exe -m tests.test_glados
.\.venv\Scripts\python.exe -m tests.test_airport
.\.venv\Scripts\python.exe -m tests.test_javbus
.\.venv\Scripts\python.exe -m tests.test_sub2api
```

汇总测试只读取所有本地 JSON，不读取环境变量，也不发送通知：

```powershell
.\.venv\Scripts\python.exe main.py --local-only
```

文件不存在、账号为空或 JSON 格式错误时，程序会输出原因并跳过受影响的服务。
登录或签到遇到超时、网络错误、限流、服务异常等临时失败时，每个账号最多重试 3 次；成功后立即停止重试。密码错误、Cookie 失效等明确的鉴权失败不会重试。重试及多账号切换前会随机等待 5–10 秒，通知只显示每个账号的最终结果。

## GitHub Actions 与青龙

GitHub Actions 工作流每天 UTC 00:00 执行，也支持手动触发。请在仓库的 **Settings → Secrets and variables → Actions** 中配置账号，不要提交真实 JSON 文件。

| Secret                 | 用途                   |
| ---------------------- | ---------------------- |
| `YUCHEN_ACCOUNTS`    | YuChen 账号数组        |
| `GLADOS_ACCOUNTS`    | GlaDos 账号数组        |
| `AIRPORT_ACCOUNTS`   | AirPort 账号数组       |
| `JAVBUS_ACCOUNTS`    | JavBus 账号数组        |
| `SUB2API_ACCOUNTS`   | Sub2API 账号数组       |
| `AUTOCHECK_ACCOUNTS` | 任意服务的聚合账号对象 |
| `PUSH_CONFIG`        | 推送配置对象           |
| `USER_AGENT`         | 全局 User-Agent        |

青龙同样可使用这些环境变量；未设置变量时程序会回退到本地 JSON 配置。

## 新增服务

无需修改 `main.py`：新增公开的 `checkin/example.py` 后，入口会自动发现它。服务模块必须声明元数据、标准字段，并仅在 `checkin()` 中实现本站请求和响应判断：

```python
from utils.service_runner import run_accounts

SERVICE_NAME = "Example"
CONFIG_FILENAME = "example.json"
ENV_KEY = "EXAMPLE_ACCOUNTS"
ACCOUNT_FIELDS = ("token",)


def checkin(token: str) -> dict:
    """执行本站请求并返回 success/message。"""
    return {"success": True, "message": "签到成功"}


def run(accounts: list) -> dict:
    """复用公共执行器完成账号校验、统计和失败隔离。"""
    return run_accounts(SERVICE_NAME, accounts, ACCOUNT_FIELDS, checkin)
```

再添加 `config/services/example.example.json` 模板，并为该服务补充独立离线测试。真实 `config/example.json` 会被现有 Git 忽略规则保护。`run_accounts()` 会校验标准必填字段，单账号异常不会阻断后续账号。

## 安全说明

- 不要提交 `config/*.json`；它们已在 `.gitignore` 中忽略。
- 仅提交 `*.example.json` 模板。
- 日志会显示 YuChen 用户名和 AirPort 邮箱，但不会输出密码或 Cookie。
- 不要将密码嵌入 URL，以免请求异常信息包含凭据。

## License

MIT
