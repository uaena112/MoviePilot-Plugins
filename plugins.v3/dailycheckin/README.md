# 每日签到（MoviePilot V3 插件）

每天定时为 **re0.me**（普通签到 / 赌狗签到）与 **115 网盘**（枫叶签到）签到；结果通过 MoviePilot 原生通知渠道推送，Cookie 失效会提醒，替换 Cookie 保存即恢复，详情页支持 **115 扫码登录** 直接更新 Cookie。

- 插件 ID：`DailyCheckIn`
- 插件目录：`plugins.v3/dailycheckin/`（插件 ID 全小写）
- 版本：1.0.4
- 作者：uaena112
- 适用：MoviePilot V3 / V3 Lite（纯 HTTP 请求，**不依赖 Playwright / 无头浏览器**）
- 无第三方 Python 依赖（仅使用 `httpx`，MoviePilot 自带）

## 一、它做什么

1. **re0.me 签到**：复刻浏览器里的 Next.js Server Action 请求（`POST https://re0.me/`，Header `next-action`、`next-router-state-tree`，Body 普通签名为 `[false]`、赌狗签名为 `[true]`）。
   - 站点限制**普通签到与赌狗签到每天只能签一种**：配置里三选一（关闭 / 普通签到 / 赌狗签到），默认普通签到，赌狗签到会消耗积分。
   - 签到返回 409 时：若是站点刚更新部署导致 Server Action 过期，会自动不带缓存重新探测 action ID，并按「失败自动重试次数」与「重试间隔」重试；其它 409 会把站点响应体写进日志方便排查。
   - 每次执行前自动从站点首页的 layout chunk 里探测最新的 Server Action ID，探测失败回退到内置值，站点更新后无需改代码。
   - re0.me 常态化屏蔽大陆 IP，且 `cf_clearance` 与出口 IP、User-Agent 绑定：需填写 **HTTP 代理** 并粘贴 **与代理出口 IP 一致的完整 Cookie**（含 `cf_clearance`），UA 默认 Edge 桌面版。
2. **115 枫叶签到**：使用**安卓端 Cookie**（含 `UID`）请求 `points_sign` 接口。先 GET 判断今日是否已签，未签则按 `sha1("{UID}-Points_Sign@#115-{时间戳}")` 生成 token 后 POST。
   - 注意：必须是安卓端 Cookie，**浏览器网页 Cookie 会失败**。推荐直接使用详情页的「115 扫码登录」获取安卓端 Cookie。
3. **原生通知**：每次签到结束调用 `self.post_message`（走 MoviePilot 系统通知渠道与开关）。Cookie 失效时标题为「每日签到：Cookie 已失效」，正文附带具体修复步骤。
4. **Cookie 失效与恢复**：
   - Cookie 失效（re0 返回 403/未登录、115 返回 errno 99/911/401）时，详情页顶部显示红色告警并在状态中记录。
   - 在插件「设置」中粘贴新 Cookie 保存即恢复：`init_plugin` 检测到 Cookie 摘要变化会自动清除失效标记，**无需重启**。
   - 115 也可点详情页「115 扫码登录」，手机 115 App 扫码确认后自动换取安卓端 Cookie、写入配置、清除失效标记并发送通知。
5. **详情页**：Cookie 状态告警、立即签到 / 刷新状态 / 清空日志 按钮、最近一次签到结果表、115 扫码登录卡片（二维码、扫码状态、重新生成）、运行日志（最近 120 条，可清空）。

## 二、安装

1. MoviePilot V3 插件市场添加本仓库 `https://github.com/uaena112/MoviePilot-Plugins`，搜索「每日签到」安装（或直接下载 Release 资产 `dailycheckin_v1.0.4.zip` 手动安装）。
2. 启用插件 → 填写配置 → 保存。
3. 在插件详情页点「立即签到」验证结果（或勾选「保存后立即签到一次」）。

### 发布机制

- 索引位于 `package.v3.json`（`release: true`、`system_version: ">=3.0.0"`），源码位于 `plugins.v3/dailycheckin/`。
- 推送到 main 后由 `.github/workflows/release.yml` 自动创建 Tag `DailyCheckIn_v1.0.4` 并上传资产 `dailycheckin_v1.0.4.zip`（zip 根为插件文件，`__init__.py` 在最外层）。
- MoviePilot 优先从 Release 安装，失败时回退到仓库内 `plugins.v3/dailycheckin/` 文件列表安装。

## 三、配置项

| 配置 | 说明 | 默认 |
| --- | --- | --- |
| 启用插件 | 总开关 | 关 |
| 签到后发送通知 | 签到结束通过 MoviePilot 原生通知渠道发送汇总 | 开 |
| 保存后立即签到一次 | 保存配置时排队执行一次签到（自动复位开关） | 关 |
| 定时签到周期 | 5 位 cron，留空不定时 | `5 8 * * *` |
| 失败自动重试次数 | 签到出现错误（网络异常 / 接口 409 等）时自动重试；可选 0~5 次；Cookie 失效、已签到不重试 | 1 次 |
| 重试间隔（秒） | 每次失败后等待多久再重试，1~600 秒 | 10 秒 |
| re0.me 签到类型 | `关闭` / `普通签到（每日签到）` / `赌狗签到（消耗积分）` 三选一（每天只能签一种，兼容旧版两个开关配置） | 普通签到 |
| 代理地址 | re0.me 必需，HTTP 代理，如 `http://127.0.0.1:7890` | 空 |
| User-Agent | 需与导出 Cookie 的浏览器一致，留空用默认 Edge UA | 默认 |
| re0 Cookie | 浏览器完整 Cookie（含 `cf_clearance`），与代理出口 IP 一致 | 空 |
| 启用 115 枫叶签到 | 115 网盘每日签到 | 开 |
| 115 Cookie（安卓端） | 安卓端 Cookie（含 `UID`），推荐扫码获取 | 空 |

## 四、115 扫码登录

1. 打开插件详情页，在「115 扫码登录」卡片点「115 扫码登录（获取 Cookie）」。
2. 页面出现二维码，用手机 115 App 扫码并在手机上确认。
3. 插件后台每 2 秒轮询一次（最长 5 分钟），确认后自动换取安卓端 Cookie（`UID/CID/SEID/KID`）写入配置并清除失效标记，同时发一条通知；页面点「刷新扫码状态」即可看到结果。
4. 二维码过期或取消后，点「获取登录二维码」重新生成。

扫码使用的是 115 的 `qrcodeapi.115.com` 接口（`android` 应用，拿到的就是安卓端 Cookie，可直接用于枫叶签到）。

## 五、接口

`/api/v1/plugin/DailyCheckIn/...`（均需 Bearer 鉴权）：

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| POST | `/run` | 立即执行签到，同步返回结果 |
| POST | `/refresh` | 刷新页面状态 |
| POST | `/clear_log` | 清空运行日志 |
| POST | `/qr_start` | 生成 115 扫码登录二维码并启动轮询 |
| POST | `/qr_check` | 手动推进一次扫码状态检查 |
| GET | `/report` | 查询最近一次签到结果与 Cookie 状态 |

数据目录：`config/plugins/dailycheckin/`，包含 `result.json`（最近结果）、`state.json`（Cookie 失效标记与摘要，不存明文）、`qr_session.json`（扫码会话）、`history.log`（运行日志，超过 64KB 裁剪到最近 300 行）。

## 六、更新记录

### v1.0.4

- 修复 re0.me 持续 409 `action_token_invalid`（“安全验证已更新，请重试”）的**真正原因**：站点签到 Server Action 要求带上 Cookie `hdh_sa_token`（安全验证令牌），该令牌由 GET 首页时服务端重新签发。插件此前把用户 Cookie 里的旧令牌原样发出，且首页探测不是文档导航请求，拿不到新令牌，因此每次都被拒。
- 首页 GET 改为标准文档导航请求（`upgrade-insecure-requests`、`sec-fetch-dest/mode/site/user`），让站点正常签发安全验证令牌并写入客户端 Cookie 罐。
- Cookie 统一交给客户端 Cookie 罐管理：写入用户 Cookie 时会**丢弃旧的 `hdh_sa_token`**，签到 POST 自动携带本次新签发的令牌。
- 日志新增诊断：打印已获取的 Cookie 名（不含值）与「安全验证 token 是否获取」；取不到时提示检查代理出口 IP 与 UA。
- 安全验证类失败不再空等重试间隔，直接重新获取令牌后立即重试；全部重试仍被拒时给出可执行提示（出口 IP 与 UA 需与抓 Cookie 时一致，或重新登录整份替换 Cookie）。
- 新增 HTTP 428（`action_token_required`）识别。

### v1.0.3

- 修复 re0.me 409 `action_token_invalid`（“安全验证已更新，请重试”）被当作普通冲突的问题：解析扁平 JSON 响应体，归类为可重试的安全验证过期。
- 探测 action 时合并站点通过 Set-Cookie 新下发的 Cookie 并带入签到 POST；探测不到 action 回退默认值时输出告警日志。

### v1.0.2

- 新增「重试间隔（秒）」配置（1~600 秒，默认 10 秒），替代原先固定的 3 秒；重试日志按实际间隔显示。

### v1.0.1

- re0.me 签到改为三选一单选（关闭 / 普通签到 / 赌狗签到），避免同时开启触发站点互斥限制；旧配置自动迁移。
- 新增「失败自动重试次数」设置（0~3 次，间隔 3 秒，默认 1 次）：re0 与 115 签到出现错误时自动重试，re0 每次重试都重新探测 action ID；Cookie 失效、已签到不重试。
- 修复 409：识别「Server Action 已过期」，重试时重新探测 action ID；非过期的 409 把站点响应体写入日志 / 提示。
- 探测 action 时首页带 `cache-control: no-cache`、chunk 加时间戳查询参数，避免 CDN 缓存旧部署资源导致 409。

### v1.0.0

- 首次发布：re0.me 普通签到 + 赌狗签到（独立开关）、115 枫叶签到；原生通知；Cookie 失效告警与替换即恢复；115 扫码登录；详情页结果、扫码卡片与日志。
