# 缺集自动订阅（MoviePilot V3 插件）

扫描 Emby 媒体库中的剧集，对照 TMDB 已播出集数找出缺集；对「有缺集且 MoviePilot 里还没有订阅」的季，自动调用 MoviePilot 原生订阅接口创建订阅（也可选择为所有已播季订阅）。插件详情页展示：**缺集明细、订阅状态、运行日志**。

- 插件 ID：`AutoMissSubscribe`
- 插件目录：`plugins.v3/automisssubscribe/`（**必须是插件 ID 的全小写**：`AutoMissSubscribe`.lower() = `automisssubscribe`）
- 版本：1.1.0
- 作者：uaena112
- 适用：MoviePilot V3 / V3 Lite（`app.sdk.plugin._PluginBase` 契约）
- 无第三方 Python 依赖

## 一、它做什么

1. 读取 MoviePilot 中已启用且已连接的 **Emby 媒体服务器**的影视库（跳过电影、音乐、家庭视频等库）。
2. 通过 Emby 整库单集索引一次性获取剧集已入库的集号（接口不支持时自动回退为逐部剧读取）。
3. 用剧集的 TMDB ID 读取 TMDB 各季集数与**播出日期**；按季缓存 TMDB 数据并并发拉取，仅刷新已完结季（30 天）或连载中最新已播季（1 天），自动跳过未开播与无集数的季。
4. 只比较**已播出**的集：Emby 库内缺少的集即判定为缺集（支持多集文件 `IndexNumberEnd`；默认不检查特别篇 S00）。
5. 按 `(TMDB ID, 季号)` 匹配 MoviePilot 现有订阅；默认仅处理「缺集且未订阅」的季，也可切换为「全部已播季」模式。默认模式下缺集数达到「最少缺几集」才自动创建订阅。
6. 详情页显示统计标签、缺集明细表（最多保存展示 1000 行）、运行日志（文件最多保留约 300 行，可清空）。

## 二、安装

1. 在 MoviePilot V3 内置插件市场中搜索「缺集自动订阅」点击安装（安装完成后需重启或刷新插件列表）。
2. 启用插件并按需配置 Emby 服务器、媒体库、订阅范围、定时周期后保存配置。
3. 在详情页点「立即扫描」，几秒后点「刷新状态」查看缺集明细与运行日志。

### 发布机制

- 本插件为 MoviePilot V3 专用实现，索引位于 `package.v3.json`（`release: true`、`system_version: ">=3.0.0"`），源码位于 `plugins.v3/automisssubscribe/`。
- 官方仓库的 Release 工作流会自动创建 Tag `AutoMissSubscribe_v1.1.0` 并上传资产 `automisssubscribe_v1.1.0.zip`（资产名 = 插件目录小写 + `_版本.zip`，zip 根为插件文件）。
- MoviePilot 优先从 Release 安装，失败时回退到仓库内 `plugins.v3/automisssubscribe/` 文件列表安装。

## 三、配置项

| 配置 | 说明 | 默认 |
| --- | --- | --- |
| 启用插件 | 总开关 | 关 |
| 扫描完成后发送通知 | 扫描结束通过 MoviePilot 通知渠道发摘要 | 开 |
| 保存后立即扫描一次 | 保存配置时立刻扫描一次 | 关 |
| 检查特别篇（S00） | 是否检查 TMDB 第 0 季 | 关 |
| 订阅范围 | `仅缺集季`（仅对缺集且未订阅的季建订阅）或 `全部已播季（含无缺集）`（为每部剧所有已播且未订阅的季建订阅，需开启自动订阅） | 仅缺集季 |
| 定时扫描周期 | 5 位 cron，留空不定时 | `0 4 * * *` |
| Emby 服务器 | 留空表示全部已启用的 Emby 服务器 | 空 |
| 媒体库名称 | 留空表示全部影视库 | 空 |
| 发现缺集自动创建订阅 | 关闭后只报告缺集 | 开 |
| 最少缺几集才订阅 | 仅「仅缺集季」模式生效：同一季缺集数达到该值才处理 | 1 |
| 每轮最多新建订阅数 | 超出标注「已达上限，未订阅」 | 20 |

## 四、更新记录

### v1.1.0

- 新增「订阅范围」：可选择只订阅缺集季，或为全部已播季（含库内完整的季）创建订阅。
- 修复「清除日志」失效：日志尚未生成或已有内容时均可正常清空，并加锁避免并发写入冲突。
- 提升检查速度：TMDB 按季缓存 + 并发拉取，跳过未开播季与空季；Emby 改为整库一次分页建立单集索引，不可用时自动回退逐剧读取。
- 精简内存占用：缓存只保留紧凑单集数据并清理过期条目；订阅索引不持有 ORM 对象；扫描明细最多保存 1000 行并保留总数统计；日志按需裁剪。

### v1.0.0

- 首次发布：扫描 Emby 剧集缺集、自动创建订阅，详情页展示缺集明细、订阅状态与运行日志。

## 五、接口

`/api/v1/plugin/AutoMissSubscribe/...`：`POST /scan`、`POST /refresh`、`POST /clear_log`、`GET /report`。
数据目录：`config/plugins/automisssubscribe/`（`result.json`、`history.log`、`tmdb_cache.json`）。

---

# 每日签到（MoviePilot V3 插件，DailyCheckIn）

每天定时为 **re0.me**（普通签到 / 赌狗签到）与 **115 网盘**（枫叶签到）签到；结果通过 MoviePilot 原生通知渠道推送，Cookie 失效会提醒，替换 Cookie 保存即恢复，详情页支持 115 扫码登录直接更新 Cookie。

- 插件 ID：`DailyCheckIn`
- 插件目录：`plugins.v3/dailycheckin/`
- 版本：1.0.4
- 作者：uaena112
- 适用：MoviePilot V3 / V3 Lite（纯 HTTP 请求，不依赖 Playwright）
- 完整说明见 [plugins.v3/dailycheckin/README.md](plugins.v3/dailycheckin/README.md)

## 简介

1. re0.me 普通签到与赌狗签到每天只能签一种（插件里三选一，默认普通，赌狗消耗积分），走 Next.js Server Action 接口并自动探测 action ID（禁缓存）；签到失败可按配置自动重试（次数默认 1 次、间隔默认 10 秒，均可在设置里调整）；需配置代理与完整 Cookie（含 `cf_clearance`，与代理出口 IP、UA 一致）。
2. 115 枫叶签到使用安卓端 Cookie（含 `UID`），可在详情页点「115 扫码登录」用手机 115 App 扫码自动获取。
3. 每次签到通过 `post_message` 发原生通知；Cookie 失效时详情页告警并通知修复方法，粘贴新 Cookie 保存即恢复，无需重启。
