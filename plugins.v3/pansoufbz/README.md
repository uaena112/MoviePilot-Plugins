# 盘搜订阅入库（PanSouFBZ）

按 MoviePilot 原生订阅自动搜索入库，支持两种搜索来源：**盘搜（PanSou）的 115 分享链接**，或 **FBZ 0.2.64+ 资源源（HDHive 缺集补缺/订阅转存）**；入库方式可选「115 免转存分享入库」或「自动转存到网盘」。同时提供侧栏独立搜索页做手动搜索、复制、分享入库与转存，并定时巡检 FBZ 挂载失效换链。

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
| 盘搜 | 盘搜地址 | 可填多个，逗号/换行分隔，按顺序自动降级；留空用内置社区实例 `https://so.252035.xyz`；建议自建后填自己地址 |
| 盘搜 | 盘搜代理 | 可选，如 `http://192.168.1.2:7890`；公开实例被运营商拦截时用它绕过去 |
| 盘搜 | 盘搜访问令牌 | 自建实例没开鉴权就留空，会以 `Authorization: Bearer` 发送 |
| 盘搜 | 指定频道 / 指定插件源 | 留空用盘搜默认；填了只搜这些源 |
| 盘搜 | 单请求超时 / 每个订阅试几个候选 | 默认 20 秒 / 3 个 |
| FBZ | FBZ 地址 | 形如 `http://192.168.10.8:8888`，不要带路径 |
| FBZ | FBZ API Token | 后台「通用与系统 → API 令牌」生成，勾 **admin**（导入接口在 `/api/admin/*` 下） |
| FBZ | 入库库类型 / NFO 来源 / 重复策略 | 默认 `mixed` / `cloud` / `keep_best` |
| FBZ | 每轮最多处理订阅数 | 防止一次打太多请求，默认 20 |
| FBZ | 分享失效自动换新链接 | 关掉就只记录失效不处理 |
| 115 原生转存 | 115 Cookie | 包含 `UID`、`CID`、`SEID` 的 115 网页 Cookie，用于盘搜来源的「转存到 115 网盘」（手动或自动转存）；只走 FBZ 资源源时可不填 |
| 115 原生转存 | 转存目标目录 ID | 115 目标文件夹 `cid`，默认 `0`（根目录）；建议填 FBZ 已挂载媒体库对应的目录 |
| 搜索与入库 | 默认搜索来源 | `pansou` 盘搜 115 分享（可复制真实链接）或 `fbz` FBZ 资源源（HDHive 缺集补缺）；手动搜索页可临时切换，自动订阅搜索沿用此值 |
| 搜索与入库 | 自动入库方式 | `share` 免转存分享入库，或 `transfer` 自动转存到网盘；盘搜来源的转存用 115 Cookie，FBZ 来源走 FBZ `fulfill` |
| 搜索与入库 | FBZ 资源源插件 ID | 可选，如 `community.source.hdhive`，留空自动选 FBZ 里第一个可用资源补全插件 |
| 搜索与入库 | FBZ 云盘账号 | 可选，`refKind:账号ID`（如 `v1:123`）；留空自动按入库方式挑第一个支持转存/免转存的账号 |
| 搜索与入库 | FBZ 目标媒体库 ID | 可选，留空按电影/剧集自动匹配 `movies`/`tvshows`/`mixed` |
| 搜索与入库 | FBZ 目标目录 ID | FBZ 所选云盘账号里的保存目录 ID，默认 `0`（根目录） |
| 匹配 | 严格匹配 | 年份或季与订阅不一致直接淘汰；年份取 MP 原生 TMDB（`media_id`）的上映年与订阅年份两者，命中任一即可（容差 ±1），资源没标年份时严格模式直接跳过 |
| 匹配 | 关键词带季标记 | 剧集第 2 季起拼成 `名称 S02`；年份不放进关键词（放进去会搜不到），交给打分判定 |
| 匹配 | 套用订阅的包含/排除/分辨率规则 | 复用 MP 订阅里已配的 `include`/`exclude`/`resolution` |
| 匹配 | 最低分线 | 标题命中 4 分，年份 +2，季 +2，合集 +1，近 120 天 +1；同分时新帖优先 |
| 匹配 | TMDB 别名 | 标题比对直接用 MP 自带的 `TmdbApi.get_info` 返回的全部译名（港台/英文名都能命中），TMDB 不可用时退回只比订阅名 |

## FBZ 侧准备

1. 后台 → 通用与系统 → **API 令牌** → 生成，场景选「完整后台管理」（`admin`），复制明文（只显示一次）。
2. 115 免转存分享要在 `storage/cloud115` 里启用，并建议打开 FBZ 自己的巡检（`autoUnmountExpired=true`），这样过期挂载由 FBZ 自己卸载，插件只负责补新链接。
3. 插件只调三个接口：
   - `GET /api/admin/storage/cloud115-share/mounts`
   - `POST /api/admin/storage/cloud115-share/preview-batch`
   - `POST /api/admin/storage/cloud115-share/import-batch`
   鉴权头：`X-Emby-Token: <token>`（`Authorization: Bearer` 也支持）。

## FBZ 资源源（缺集补缺/订阅转存，v1.2.0 起）

FBZ 0.2.64+ 新增的「缺集与订阅」不是把逻辑写死在 FBZ 里，而是由资源补全插件（如社区插件 `community.source.hdhive`，即 HDHive / RE:0 资源补全与订阅）通过 FBZ 提供的 `/api/resource-sources/*` 管理接口驱动。插件直接调用这些接口，因此不需要自己抓 HDHive / 115 账号，也不需要 115 Cookie：

- 搜索：`GET /api/resource-sources/providers` 选资源源 → `GET /api/resource-sources/titles?q=...` 匹配 TMDB 条目 → `POST /api/resource-sources/{provider}/search`（`mediaType`、`tmdbId`、`seriesId`、`missingEpisodes`）拿资源卡片；
- 入库：`GET /api/resource-sources/accounts`、`GET /api/resource-sources/libraries` 选账号和库 → `POST /api/resource-sources/{provider}/fulfill`，body 含 `slug`、`resourceTitle`、`panType`、`expectedPoints`、`deliveryMode`（`share_full`/`transfer_full`，ED2K 自动用 `offline_ed2k`）、`accountRefKind`、`accountId`、`targetLibraryId`、`targetDirId`、`subfolderName` 等；
- 鉴权：与之前相同的 `X-Emby-Token`，必须勾 **admin** 权限（这些接口在 FBZ 里是管理员接口）。

使用前提：FBZ 已安装并启用 HDHive 资源补全插件、该插件已登录 HDHive 账号且有足够积分、FBZ「缺集与订阅 → 资源来源」里已绑定 115（或光鸭/123）云盘账号并建好媒体库。插件连通性探测里会显示 `fbz_resource` 是否可用、识别到哪个资源源、绑定了几个云盘账号。

两种触发方式：

1. **手动搜索**：左侧栏「盘搜搜索」切到「FBZ 资源源」，输入片名 → 插件按 TMDB 匹配最多 3 个条目并展开全部资源卡片。卡片可「复制资源信息」、「转存到云盘」或「免转存分享入库」；非 115 资源只有转存，不提供免转存分享（FBZ 只有 115 支持免转存）。
2. **自动订阅搜索**：默认搜索来源选 `fbz`，定时任务读取 MP 原生订阅，直接用订阅的 TMDB ID（非 TMDB 源会先按标题查 FBZ `/titles` 补 ID）调用资源源搜索，按 `auto_delivery` 选 `share_full`/`transfer_full` 提交入库；成功后记录 `source=fbz`、jobId、slug，不重复处理。自动模式只处理 115/光鸭/123 的普通网盘资源，ED2K/磁力仅手动转存时走离线。

> 兼容说明：盘搜来源保留原有完整能力——手动搜索返回真实 115 链接可复制，自动入库可选免转存分享或 115 Cookie 自动转存；定时巡检换链仍走 FBZ `mounts/{mountId}/replace` 原地替换。

## 盘搜（PanSou）侧准备

公开实例不保证稳定（实测会出现 403 拦截页、404、504），**强烈建议自建**。飞牛 / NAS 上直接建项目，粘这段：

```yaml
services:
  pansou:
    image: ghcr.io/fish2018/pansou-web:latest
    container_name: pansou
    restart: unless-stopped
    ports:
      - "18111:80"
    environment:
      - TZ=Asia/Shanghai
    volumes:
      - ./data:/app/data
      - ./logs:/app/logs
      - ./cache:/app/cache
    healthcheck:
      test: ["CMD", "curl", "-f", "http://localhost/api/health"]
      interval: 30s
      timeout: 10s
      retries: 3
      start_period: 40s
```

`pansou-web` 是前后端一体包，网页在 80 端口；要搜 TG 源再补 `PROXY=socks5://代理地址:端口`。纯后端包是 `ghcr.io/fish2018/pansou:latest`，端口 8888，接口是 `/api/search`。

建好后「盘搜地址」填 `http://NAS_IP:18111`（web 包）或 `http://NAS_IP:8888`（后端包），两个包接口路径一致。项目地址：<https://github.com/fish2018/pansou>。

插件按 `POST /api/search`（`kw`、`res=merge`、`cloud_types=["115"]`，可选 `channels`/`plugins`）调用，兼容裸返回与 `{code,message,data:{...}}` 包装两种形态，并会从 `merged_by_type.115` 或 `results[].links[]` 里提取 115 链接与提取码。

## 常见报错

**`返回 HTTP 403：<html>...网页禁止访问`**
这不是插件的问题，是公开实例在你这条网络（运营商/网关）被拦了。三种解法任选：

1. 自建盘搜（推荐），地址填 `http://NAS_IP:8888`；
2. 「盘搜地址」里多填几个可用实例，逗号分隔，插件会按顺序自动降级并记住可用的那个；
3. 「盘搜代理」填本地代理（如 `http://192.168.1.2:7890`）。

**`N 个 115 候选均未通过匹配` / `0 个候选`**
说明盘搜这条关键词确实没搜到 115 分享，或者搜到但标题/年份/季对不上。v1.0.2 起剧集会先用 `名称 S02` 搜，没结果自动退回 `名称` 再搜一次。

插件能识别这种 HTML 拦截页，报错会直接写明「被网关拦截」，不会伪装成"没有资源"。另外整轮一条都搜不成功时会立即中止，只报一条错，不会每个订阅刷一条。

## 关于 FBZ 的出站 Webhook

FBZ 的自动化规则里确实有触发事件 `115 分享链接失效 (storage.share.expired)`，动作类型是「触发站外 Webhook（SSRF 防护）」，但这条路要求接收端是**公网可访问地址**（内网/回环被拦，除非在 FBZ 里把 MP 加进信任内部服务），并且 MP 的插件接口需要带鉴权头。

所以本插件第一版不做 webhook 接收，改成**拉取式巡检**：FBZ 自己的巡检发现失效后会把 `status`/`lastError`/`expiredAt` 写进挂载列表，插件每 10 分钟读一次就能立刻补链接。这样不依赖任何公网暴露，也不需要改 FBZ 的 SSRF 白名单。

## 盘搜搜索（左侧栏独立页，v1.1.0 起）

不依赖 MP 订阅：MoviePilot 左侧栏会多出一个 **「盘搜搜索」** 入口（Vue 联邦全页，`#/plugin-app/PanSouFBZ/main`）：

1. 顶部切换 **「盘搜 115」/「FBZ 资源源」**；
   - 盘搜 115：返回全部 115 分享结果（最多 100 条）：标题、带提取码的完整链接、提取码、发布时间；每条可 **复制链接**、**转存到 115 网盘**（115 Cookie）或 **免转存分享入库**（FBZ `preview-batch` → `import-batch`）；
   - FBZ 资源源：按 TMDB 条目展开资源卡片（网盘、积分、大小、标签、失效状态），每条可 **复制资源信息**、**转存到云盘** 或 **免转存分享入库**（仅 115，走 FBZ `fulfill`）；
3. 最近一次结果保存到数据目录 `manual.json`，重新打开页面会自动恢复；不要求配置 FBZ。

> 说明：FBZ 0.2.68 的普通 115 挂载转存没有对外接口；盘搜来源的「转存到 115 网盘」由本插件直接用 115 Cookie 调 `webapi.115.com/share/snap` + `share/receive` 完成；FBZ 0.2.64+ 的「缺集补缺/订阅转存」则通过 `resource-sources/*` 管理接口调用 FBZ 自己的资源源插件和云盘账号完成（见上文「FBZ 资源源」）。

接口：
- `POST /api/v1/plugin/PanSouFBZ/manual_search?keyword=xxx&source=pansou|fbz`（`auth: bear`）：按指定来源搜索并返回结果；
- `GET /api/v1/plugin/PanSouFBZ/manual_result`：读取上次搜索结果；
- `POST /api/v1/plugin/PanSouFBZ/push`：盘搜来源传 `url/password/mode=transfer|share`；FBZ 资源来源传 `source=fbz&provider_id=...&slug=...&pan_type=...&media_type=...&tmdb_id=...&series_id=...&resource_title=...&expected_points=...&mode=transfer|share`。

## 页面

- 左侧栏「盘搜搜索」全页：盘搜 115 / FBZ 资源源双来源切换、关键词搜索、复制、转存、免转存分享入库；
- 插件详情弹窗：显示最近搜索摘要和打开搜索页入口；
- 插件配置弹窗（Vue 组件）：完整配置项，含 115 Cookie 与转存目标目录 ID。

## 已知边界

- 盘搜只负责「找到 115 链接」，链接是否还能打开由 FBZ `preview-batch` 判定，预览不通过会换下一个候选。
- 同一个分享码只会给一个订阅用；不同订阅要同一部片时只入库一次，另一个记「已存在挂载」。
- 剧集季匹配依赖资源标题里的 `S02` / `第2季` 标记，没有标记的候选在严格模式下会被淘汰，可关掉严格匹配放宽。
- 换链接走 FBZ 原生替换接口 `POST /api/admin/storage/cloud115-share/mounts/{mountId}/replace`（body `{"link": "新分享链接含访问码"}`），原地切换分享并重新核对，**不新建挂载**，FBZ 里始终一条记录、观看进度保留。

## 巡检口径（v1.0.4 起）

巡检以 FBZ 的 115 分享挂载全量为准，不再只统计插件自己入库的条目：

- 挂载项在插件记录里 → 直接判定是否失效；
- 挂载项不是插件创建（手动或其他工具挂的）→ 用 `displayPath` 里的 `[tmdbid=xxxx]` 反查 MP 订阅，查到就自动接管并纳入后续巡检，查不到就计入「未纳管」；
- FBZ 把分享失效/取消写在 `lastError` 里时，即使 `status` 仍是 `idle` 也算失效（v1.0.3 及以前会漏判）；
- 记录里有、FBZ 挂载列表里已经没有的，标为「挂载已不存在」。

### 未纳管的挂载（v1.0.5）

反查订阅分两步：先按 `displayPath` 里的 `[tmdbid=xxxx]` 对 `media_id`，对不上再按片名（已剥掉集数/画质/扩展名）兜底，兼容豆瓣源订阅和按集命名挂载的剧集。

两步都对不上、且 FBZ 已判定失效时，插件会**用挂载名临时拼一个条目**去重搜换链：

- 有 `[tmdbid=]`：调 MP 原生 TMDB 取别名与上映年，按和正常订阅一样的严格规则校验；
- 没有 tmdbid：只接受候选标题以片名开头 + 年份一致，否则不动；
- 换链成功后才写入记录，之后这条挂载就变成「纳管」；
- 正常的（未失效）未纳管挂载绝不改动，只统计。

### 换链接方式（v1.0.6）

旧版本换链是「重新 import 一条新挂载」，会在 FBZ 里留下新旧两条挂载；v1.0.6 起改为调用 FBZ 原生替换接口原地换：

- 接口：`POST /api/admin/storage/cloud115-share/mounts/{mountId}/replace`，请求体 `{"link": "<新分享链接含访问码>"}`；
- 失效巡检与搜索入库两条路径都走替换（记录里还留着 mountId 的失效项，同步时也原地换，不再新建）；
- 新链接先走 `preview-batch` 校验通过才替换，替换失败只记失败，不会退回新建挂载；
- 替换后记录沿用原 mountId，分享码更新为新码。
