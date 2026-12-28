# 缺集自动订阅（MoviePilot V3 插件）

扫描 Emby 媒体库中的剧集，对照 TMDB 已播出集数找出缺集；对「有缺集且 MoviePilot 里还没有订阅」的季，自动调用 MoviePilot 原生订阅接口创建订阅。插件详情页展示：**缺集明细、订阅状态、运行日志**。

- 插件 ID：`AutoMissSubscribe`
- 插件目录：`automissubscribe`（必须是类名的小写形式）
- 版本：1.0.0
- 适用：MoviePilot V3（`app.sdk.plugin._PluginBase` 契约）
- 无第三方 Python 依赖（TMDB 客户端、Emby 服务、订阅接口均使用宿主已有能力）

## 一、它做什么

1. 读取 MoviePilot 中已启用且已连接的 **Emby 媒体服务器**的影视库（跳过电影、音乐、家庭视频等库）。
2. 逐部剧读取 Emby 单集列表，并用剧集的 TMDB ID 读取 TMDB 各季集数与**播出日期**。
3. 只比较**已播出**的集：Emby 库内缺少的集即判定为缺集（支持多集文件 `IndexNumberEnd`；默认不检查特别篇 S00）。
4. 按 `(TMDB ID, 季号)` 匹配 MoviePilot 现有订阅：已订阅的标注状态（订阅中 / 待定 / 已暂停 + 缺几集）；未订阅且达到「最少缺几集」时，自动创建订阅。
5. 详情页显示：统计标签、缺集明细表（剧集 / 季 / 缺集 / 订阅状态 / 处理结果）、运行日志（最近 120 条，可清空）。

插件**不修改、不删除任何媒体文件**，也不负责下载与整理；创建订阅后由 MoviePilot 自己的订阅搜索、下载、整理流程处理。

## 二、安装

### 方式 A：GitHub 自定义插件市场（推荐）

1. 在 MoviePilot 的「设置 → 插件 → 自定义插件市场」里新增仓库地址：
   `https://github.com/uaena112/MoviePilot-Plugins`（多个地址用英文逗号分隔）；
   或在 `docker-compose.yml` 里配置环境变量：

   ```yaml
   environment:
     - PLUGIN_MARKET=https://github.com/uaena112/MoviePilot-Plugins
   ```

2. 重启容器（或保存设置后刷新插件市场）。
3. 打开「插件」页面刷新市场，应能看到「缺集自动订阅」，点击**安装**，安装完成后**启用**并保存配置。

> 安装机制：`package.v3.json` 声明了 `release: true`，仓库的 GitHub Actions 会自动创建 Release `AutoMissSubscribe_v1.0.0` 并上传插件包 `automissubscribe_v1.0.0.zip`（zip 根即插件文件）。MoviePilot 优先从该 Release 安装，失败时自动回退到 main 分支 `plugins.v3/automissubscribe/` 文件列表安装。

### 方式 B：本地插件仓库（离线/不能访问 GitHub 时）

V3 与旧版不同：插件需要登记在宿主安装清单中才会加载，因此推荐用官方支持的「本地插件仓库」方式：

1. 解压压缩包，得到目录 `automissubscribe-local-repo/`（内含 `package.v3.json` 与 `plugins.v3/automissubscribe/`）。
2. 把整个 `automissubscribe-local-repo` 放到 MoviePilot 能读到的持久目录，例如 Docker 的 `/config` 卷下：

   ```bash
   mkdir -p ./config/local-plugins
   unzip automissubscribe-local-repo_v1.0.0.zip -d ./config/local-plugins
   ```

3. 在 `docker-compose.yml` 的 MoviePilot 服务里增加环境变量（路径为容器内路径）：

   ```yaml
   environment:
     - PLUGIN_LOCAL_REPO_PATHS=/config/local-plugins/automissubscribe-local-repo
   ```

4. 重启容器：`docker compose up -d`。
5. 打开 MoviePilot「插件」页面刷新插件市场，应能看到本地插件「缺集自动订阅」，点击**安装**，安装完成后**启用**并保存配置。

### 关于「直接解压到插件目录」

MoviePilot V3 的插件加载以「安装清单」（数据库里已安装插件列表）为准：只把代码目录放进容器内 `/app/plugins/automissubscribe` 通常不会被加载，也不会出现在已安装列表里。请使用上方方式 A 或方式 B。

## 三、配置项

| 配置 | 说明 | 默认 |
| --- | --- | --- |
| 启用插件 | 总开关 | 关 |
| 扫描完成后发送通知 | 扫描结束通过 MoviePilot 通知渠道发一条摘要 | 开 |
| 保存后立即扫描一次 | 保存配置时立刻跑一次扫描 | 关 |
| 检查特别篇（S00） | 是否把 TMDB 第 0 季（Special）也纳入缺集检查 | 关 |
| 定时扫描周期 | 5 位 cron 表达式，留空不定时；按标准 crontab 解析（星期 0/7 为周日） | `0 4 * * *` |
| Emby 服务器 | 选择要扫描的 Emby 服务器；留空表示全部已启用的 Emby 服务器 | 空 |
| 媒体库名称 | 只扫描指定名称的影视库；留空表示全部影视库 | 空 |
| 发现缺集自动创建订阅 | 关闭后只报告缺集，不创建订阅 | 开 |
| 最少缺几集才订阅 | 同一季已播集里缺少的集数达到该值才处理 | 1 |
| 每轮最多新建订阅数 | 防止一次扫描创建过多订阅；超出的会标注「已达上限，未订阅」 | 20 |

## 四、页面与接口

- **详情页（插件页面）**：「立即扫描」「刷新状态」「清空日志」按钮；统计标签；缺集明细表；运行日志（最近 120 条，倒序）。
- **插件 API**（`/api/v1/plugin/AutoMissSubscribe/...`，需登录鉴权）：`POST /scan`、`POST /refresh`、`POST /clear_log`、`GET /report`。

数据保存位置：插件数据目录（`config/plugins/automissubscribe/`）下的 `result.json`、`history.log`、`tmdb_cache.json`。

## 五、判定口径与注意事项

- **缺集只与 TMDB 已播出集比较**：未播出的集、播出日期为空的集不会计入缺集。
- **需要 Emby 条目带 TMDB ID**：没有 TMDB ProviderId 的剧会计入「无 TMDB ID」并跳过。
- **需要 MoviePilot 配置了 TMDB 密钥**，否则 TMDB 查询失败会计入错误。
- **FBZ 等其他媒体库**：请在 MoviePilot 中按 Emby 兼容服务器接入并启用，插件即可扫描。
- **订阅创建调用**：沿用 MoviePilot 默认订阅配置。
