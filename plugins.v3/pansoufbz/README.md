# 盘搜订阅入库（PanSouFBZ）

按 MoviePilot 原生订阅，定时调用**盘搜（PanSou）**搜索 115 网盘资源，把挑出来的分享链接推送到 **FBZ（videohack.shop）**做「115 免转存分享入库」；再定时巡检 FBZ 挂载，分享失效就重新搜索并换新链接，结果走 MoviePilot 原生通知。

> 插件不下载、不改媒体文件、不依赖 Playwright，纯 HTTP 调用。

## 它解决什么

以前是：MP 订阅 → MP 自己找站下载 → 入库。
这套流程里 115 分享是「免转存」的，FBZ 只需要一条 115 分享链接就能挂载进媒体库。所以插件把中间那段换成：

1. 读 MP 订阅（列表就是你的「想看清单」）；
2. 用标题+年份（+季）去盘搜搜 115；
3. 按标题/年份/季/合集/分辨率打分，挑最合适的；
4. 交给 FBZ `preview-batch` 校验 → `import-batch` 入库；
5. 记住「订阅 ↔ 分享 ↔ 挂载」的对应关系；
6. 每 10 分钟读一次 FBZ 挂载列表，发现 `status=expired`（或过期时间已到、挂载消失）就重搜、重入库、换掉旧链接。

## 配置项

| 分组 | 项 | 说明 |
| --- | --- | --- |
| 基本 | 启用插件 | 关闭时不注册定时任务，页面按钮也会拒绝执行 |
| 基本 | 完成后发送通知 | 走 MP 原生通知渠道（`post_message`） |
| 基本 | 保存后立即搜索一次 | 保存配置时触发一次，方便验证 |
| 定时 | 定时搜索入库 | 5 位 cron，默认 `0 */6 * * *` |
| 定时 | 定时失效巡检 | 5 位 cron，默认 `*/10 * * * *` |
| 盘搜 | 盘搜地址 | 留空用内置社区实例 `https://so.252035.xyz`；建议自建后填自己地址 |
| 盘搜 | 盘搜访问令牌 | 自建实例没开鉴权就留空，会以 `Authorization: Bearer` 发送 |
| 盘搜 | 指定频道 / 指定插件源 | 留空用盘搜默认；填了只搜这些源 |
| 盘搜 | 单请求超时 / 每个订阅试几个候选 | 默认 20 秒 / 3 个 |
| FBZ | FBZ 地址 | 形如 `http://192.168.10.8:8888`，不要带路径 |
| FBZ | FBZ API Token | 后台「通用与系统 → API 令牌」生成，勾 **admin**（导入接口在 `/api/admin/*` 下） |
| FBZ | 入库库类型 / NFO 来源 / 重复策略 | 默认 `mixed` / `cloud` / `keep_best` |
| FBZ | 每轮最多处理订阅数 | 防止一次打太多请求，默认 20 |
| FBZ | 分享失效自动换新链接 | 关掉就只记录失效不处理 |
| 匹配 | 严格匹配 | 年份或季与订阅不一致直接淘汰；不确定时再放宽 |
| 匹配 | 关键词带季标记 | 剧集会拼成 `名称 年份 S02` |
| 匹配 | 套用订阅的包含/排除/分辨率规则 | 复用 MP 订阅里已配的 `include`/`exclude`/`resolution` |
| 匹配 | 最低分线 | 标题命中 4 分，年份 +2，季 +2，合集 +1，近 120 天 +1 |

## FBZ 侧准备

1. 后台 → 通用与系统 → **API 令牌** → 生成，场景选「完整后台管理」（`admin`），复制明文（只显示一次）。
2. 115 免转存分享要在 `storage/cloud115` 里启用，并建议打开 FBZ 自己的巡检（`autoUnmountExpired=true`），这样过期挂载由 FBZ 自己卸载，插件只负责补新链接。
3. 插件只调三个接口：
   - `GET /api/admin/storage/cloud115-share/mounts`
   - `POST /api/admin/storage/cloud115-share/preview-batch`
   - `POST /api/admin/storage/cloud115-share/import-batch`
   鉴权头：`X-Emby-Token: <token>`（`Authorization: Bearer` 也支持）。

## 盘搜（PanSou）侧准备

公开实例不保证稳定，推荐自建（一条命令）：

```bash
docker run -d --name pansou -p 8888:8888 \
  -v pansou-cache:/app/cache \
  -e CACHE_ENABLED=true -e ASYNC_PLUGIN_ENABLED=true \
  ghcr.io/fish2018/pansou:latest
```

然后「盘搜地址」填 `http://NAS_IP:8888`。项目地址：<https://github.com/fish2018/pansou>。

插件按 `POST /api/search`（`kw`、`res=merge`、`cloud_types=["115"]`，可选 `channels`/`plugins`）调用，兼容裸返回与 `{code,message,data:{...}}` 包装两种形态，并会从 `merged_by_type.115` 或 `results[].links[]` 里提取 115 链接与提取码。

## 关于 FBZ 的出站 Webhook

FBZ 的自动化规则里确实有触发事件 `115 分享链接失效 (storage.share.expired)`，动作类型是「触发站外 Webhook（SSRF 防护）」，但这条路要求接收端是**公网可访问地址**（内网/回环被拦，除非在 FBZ 里把 MP 加进信任内部服务），并且 MP 的插件接口需要带鉴权头。

所以本插件第一版不做 webhook 接收，改成**拉取式巡检**：FBZ 自己的巡检发现失效后会把 `status`/`lastError`/`expiredAt` 写进挂载列表，插件每 10 分钟读一次就能立刻补链接。这样不依赖任何公网暴露，也不需要改 FBZ 的 SSRF 白名单。

## 页面

- 立即搜索入库 / 立即巡检失效 / 连通性探测 / 刷新状态 / 清空日志
- 统计条：订阅、搜索、新入库、已存在、无资源、失败（巡检页换为挂载、巡检、失效、已换链接、失败）
- 明细表：订阅 / 搜索关键词 / 分享码 / 结果 / 说明（评分与命中理由）
- 运行日志折叠面板（最多 400 行滚动保留）

## 已知边界

- 盘搜只负责「找到 115 链接」，链接是否还能打开由 FBZ `preview-batch` 判定，预览不通过会换下一个候选。
- 同一个分享码只会给一个订阅用；不同订阅要同一部片时只入库一次，另一个记「已存在挂载」。
- 剧集季匹配依赖资源标题里的 `S02` / `第2季` 标记，没有标记的候选在严格模式下会被淘汰，可关掉严格匹配放宽。
- 换链接时不会主动删除旧挂载，交给 FBZ 的 `autoUnmountExpired` 处理；如需立刻清理，在 FBZ 后台手动卸载。
