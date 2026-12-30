"""Vuetify JSON 页面：配置表单与入库明细 / 运行日志详情页。"""

from __future__ import annotations

import html as html_lib
from typing import Any, Dict, List, Optional

MAX_ROWS = 300
MAX_ERRORS = 8
MAX_LOG_LINES = 120
MAX_MANUAL_ROWS = 100

_ACTION_COLORS = {
    "已入库": "success",
    "已换新链接": "success",
    "已存在挂载": "info",
    "已失效": "warning",
    "无合适资源": "grey",
    "重搜无资源": "grey",
    "入库失败": "error",
    "换链接失败": "error",
}


def _col(content: List[dict], **props: Any) -> dict:
    return {"component": "VCol", "props": props or {"cols": 12}, "content": content}


def _row(*cols: dict) -> dict:
    return {"component": "VRow", "content": list(cols)}


def _switch(model: str, label: str, hint: str = "", md: int = 3) -> dict:
    props: Dict[str, Any] = {"model": model, "label": label}
    if hint:
        props.update({"hint": hint, "persistent-hint": True})
    return _col([{"component": "VSwitch", "props": props}], cols=12, md=md)


def _text(model: str, label: str, hint: str = "", md: int = 4, **extra: Any) -> dict:
    props: Dict[str, Any] = {"model": model, "label": label, **extra}
    if hint:
        props.update({"hint": hint, "persistent-hint": True})
    return _col([{"component": "VTextField", "props": props}], cols=12, md=md)


def _select(model: str, label: str, items: List[dict], hint: str = "", md: int = 4) -> dict:
    props: Dict[str, Any] = {"model": model, "label": label, "items": items}
    if hint:
        props.update({"hint": hint, "persistent-hint": True})
    return _col([{"component": "VSelect", "props": props}], cols=12, md=md)


def _section(title: str) -> dict:
    return _row(_col([{
        "component": "div",
        "props": {"class": "text-subtitle-1 font-weight-bold mt-4"},
        "text": title,
    }]))


def build_form() -> List[dict]:
    """生成配置页面。"""
    return [{
        "component": "VForm",
        "content": [
            _row(
                _switch("enabled", "启用插件"),
                _switch("notify", "完成后发送通知"),
                _switch("onlyonce", "保存后立即搜索一次"),
            ),
            _row(
                _col([{
                    "component": "VCronField",
                    "props": {
                        "model": "cron_search",
                        "label": "定时搜索入库",
                        "placeholder": "5 位 cron 表达式，留空不定时",
                        "hint": "按订阅搜 115 资源并推送 FBZ，例如 0 */6 * * * 表示每 6 小时",
                        "persistent-hint": True,
                    },
                }], cols=12, md=6),
                _col([{
                    "component": "VCronField",
                    "props": {
                        "model": "cron_check",
                        "label": "定时失效巡检",
                        "placeholder": "5 位 cron 表达式，留空不定时",
                        "hint": "读取 FBZ 挂载状态，分享失效就重搜换链接，例如 */10 * * * *",
                        "persistent-hint": True,
                    },
                }], cols=12, md=6),
            ),

            _section("手动搜索（不依赖订阅）"),
            _row(
                _text("manual_keyword", "手动搜索关键词",
                      "输入片名或关键词，修改后点保存会自动去盘搜搜 115 分享；结果在详情页「手动搜索」里查看并复制链接",
                      md=8),
            ),

            _section("盘搜（PanSou）"),
            _row(
                _text("pansou_url", "盘搜地址", "可填多个，逗号分隔，按顺序自动降级；留空用内置社区实例（部分运营商会被拦，建议自建）", md=8),
                _text("pansou_token", "盘搜访问令牌", "自建实例未开鉴权时留空", md=4, **{"type": "password"}),
            ),
            _row(
                _text("pansou_proxy", "盘搜代理", "可选，形如 http://192.168.1.2:7890；公开实例被运营商拦截时用它绕过去", md=6),
            ),
            _row(
                _col([{
                    "component": "VCombobox",
                    "props": {
                        "model": "pansou_channels",
                        "label": "指定频道",
                        "multiple": True,
                        "chips": True,
                        "clearable": True,
                        "hint": "留空用盘搜默认频道；输入后回车",
                        "persistent-hint": True,
                    },
                }], cols=12, md=4),
                _col([{
                    "component": "VCombobox",
                    "props": {
                        "model": "pansou_plugins",
                        "label": "指定插件源",
                        "multiple": True,
                        "chips": True,
                        "clearable": True,
                        "hint": "留空用盘搜全部插件源",
                        "persistent-hint": True,
                    },
                }], cols=12, md=4),
                _text("pansou_timeout", "单请求超时（秒）", md=2),
                _text("max_candidates", "每个订阅试几个候选", "按打分从高到低依次预览导入", md=2),
            ),

            _section("FBZ（115 免转存分享入库）"),
            _row(
                _text("fbz_url", "FBZ 地址", "例如 http://192.168.10.8:8888，不要带路径", md=6),
                _text("fbz_token", "FBZ API Token", "后台「通用与系统 → API 令牌」生成，需要 admin 权限", md=6,
                      **{"type": "password"}),
            ),
            _row(
                _select("fbz_library_type", "入库库类型", [
                    {"title": "混合（mixed）", "value": "mixed"},
                    {"title": "电影（movie）", "value": "movie"},
                    {"title": "剧集（tv）", "value": "tv"},
                ], md=3),
                _select("fbz_nfo_source", "NFO 来源", [
                    {"title": "云盘内（cloud）", "value": "cloud"},
                    {"title": "本地（local）", "value": "local"},
                    {"title": "不取（none）", "value": "none"},
                ], md=3),
                _select("fbz_import_policy", "重复策略", [
                    {"title": "保留最佳（keep_best）", "value": "keep_best"},
                    {"title": "跳过重复（skip_duplicate）", "value": "skip_duplicate"},
                    {"title": "覆盖（overwrite）", "value": "overwrite"},
                ], md=3),
                _text("max_items", "每轮最多处理订阅数", md=3),
            ),
            _row(
                _switch("fbz_is_adult", "标记为成人内容", md=3),
                _switch("fbz_auto_probe", "入库后探测媒体信息", md=3),
                _switch("replace_expired", "分享失效自动换新链接", md=3),
                _switch("use_sub_rule", "套用订阅的包含/排除/分辨率规则", md=3),
            ),

            _section("匹配策略"),
            _row(
                _switch("match_strict", "严格匹配（年份/季不符即淘汰）", md=4),
                _switch("include_season", "搜索关键词带季标记（如 S02）", md=4),
                _text("min_score", "最低分线", "标题命中得 4 分，分数越高越优先", md=4),
            ),
        ],
    }]


def _stat_chip(label: str, value: Any, color: str = "primary") -> dict:
    return {
        "component": "VChip",
        "props": {"color": color, "variant": "tonal", "size": "small", "class": "mr-2 mb-2"},
        "text": f"{label} {value}",
    }


def _table_row(row: dict) -> dict:
    action = str(row.get("action") or "")
    color = _ACTION_COLORS.get(action, "grey")
    message = str(row.get("message") or "")
    cells = [
        {"component": "td", "content": [{"component": "span", "text": str(row.get("title") or "")}]},
        {"component": "td", "content": [{"component": "span", "text": str(row.get("keyword") or "")}]},
        {"component": "td", "content": [{"component": "span", "text": str(row.get("shareCode") or "-")}]},
        {
            "component": "td",
            "content": [{
                "component": "VChip",
                "props": {"color": color, "variant": "tonal", "size": "small"},
                "text": action or "-",
            }],
        },
        {
            "component": "td",
            "content": [
                {"component": "span", "text": message},
                *([{
                    "component": "div",
                    "props": {"class": "text-caption text-medium-emphasis"},
                    "text": f"评分 {row.get('score')}：{row.get('reason')}",
                }] if row.get("score") else []),
            ],
        },
    ]
    return {"component": "tr", "content": cells}


def _logs_panel(logs: List[str]) -> dict:
    """生成运行日志折叠面板。"""
    if not logs:
        return {
            "component": "VAlert",
            "props": {"type": "info", "variant": "tonal", "density": "compact", "class": "mt-3", "text": "暂无运行日志。"},
        }
    lines = list(reversed(logs[-MAX_LOG_LINES:]))
    return {
        "component": "VExpansionPanels",
        "props": {"class": "mt-3"},
        "content": [{
            "component": "VExpansionPanel",
            "content": [
                {"component": "VExpansionPanelTitle", "text": f"运行日志 · 最近 {len(lines)} 条"},
                {
                    "component": "VExpansionPanelText",
                    "content": [
                        {"component": "div", "props": {"class": "text-caption text-break py-1"}, "text": line}
                        for line in lines
                    ],
                },
            ],
        }],
    }


def _copy_link_html(link: str) -> str:
    """生成「链接文本 + 复制按钮」的 HTML：按钮点击走剪贴板，失败可手动选中复制。"""
    text = html_lib.escape(link)
    attr = html_lib.escape(link, quote=True)
    onclick = (
        "(function(b){var t=b.getAttribute('data-link');"
        "var done=function(){b.textContent='已复制';setTimeout(function(){b.textContent='复制'},1500)};"
        "var fallback=function(){var a=document.createElement('textarea');a.value=t;"
        "a.style.position='fixed';a.style.opacity='0';document.body.appendChild(a);a.focus();a.select();"
        "var ok=false;try{ok=document.execCommand('copy')}catch(e){}document.body.removeChild(a);if(ok){done()}};"
        "if(navigator.clipboard&&window.isSecureContext){navigator.clipboard.writeText(t).then(done,fallback)}"
        "else{fallback()}})(this)"
    )
    return (
        '<div style="display:flex;align-items:center;gap:6px;min-width:240px">'
        f'<span style="user-select:all;word-break:break-all;font-size:12px;line-height:1.35">{text}</span>'
        f'<button type="button" data-link="{attr}" onclick="{onclick}" '
        'style="flex:0 0 auto;border:1px solid currentColor;border-radius:4px;padding:2px 6px;'
        'font-size:12px;line-height:1.4;background:transparent;color:inherit;cursor:pointer">复制</button>'
        '</div>'
    )


def _manual_row(item: dict) -> dict:
    """手动搜索结果的一行：标题、可复制链接、提取码、发布时间。"""
    link = str(item.get("url") or "")
    link_cell = (
        [{"component": "div", "html": _copy_link_html(link)}]
        if link else [{"component": "span", "text": "-"}]
    )
    return {
        "component": "tr",
        "content": [
            {"component": "td", "content": [{"component": "span", "text": str(item.get("note") or "（无标题）")}]},
            {"component": "td", "content": link_cell},
            {"component": "td", "content": [{"component": "span", "text": str(item.get("password") or "-")}]},
            {"component": "td", "content": [{"component": "span", "text": str(item.get("datetime") or "-")}]},
        ],
    }


def _manual_section(plugin_id: str, manual: dict, progress: str) -> List[dict]:
    """生成详情页的手动搜索区域。"""
    keyword = str(manual.get("keyword") or "")
    items = manual.get("items") or []
    out: List[dict] = [{
        "component": "div",
        "props": {"class": "text-subtitle-1 font-weight-bold mt-4 mb-2"},
        "text": "手动搜索",
    }, {
        "component": "VAlert",
        "props": {
            "type": "info",
            "variant": "tonal",
            "density": "compact",
            "class": "mb-2",
            "text": "在插件设置「手动搜索关键词」输入片名并保存，会自动搜索盘搜并在这里列出 115 分享链接；也可点下方按钮重搜当前关键词。",
        },
    }, {
        "component": "div",
        "props": {"class": "d-flex align-center flex-wrap ga-2 mb-2"},
        "content": [{
            "component": "VBtn",
            "props": {
                "color": "primary",
                "variant": "tonal",
                "size": "small",
                "prepend-icon": "mdi-magnify",
                "disabled": bool(progress),
            },
            "text": "重搜当前关键词" if keyword else "搜索当前关键词",
            "events": {"click": {"api": f"plugin/{plugin_id}/manual_search", "method": "post", "params": {}}},
        }],
    }]
    if not manual.get("finished_at"):
        out.append({
            "component": "VAlert",
            "props": {
                "type": "info",
                "variant": "tonal",
                "density": "compact",
                "class": "mb-2",
                "text": "还没有手动搜索记录。先在插件设置里填写「手动搜索关键词」并保存。",
            },
        })
        return out

    chips = [
        _stat_chip("关键词", keyword or "-", "primary"),
        _stat_chip("115 分享", len(items), "success" if items else "grey"),
    ]
    out.append({"component": "div", "props": {"class": "d-flex align-center flex-wrap mb-2"}, "content": chips})
    out.append({
        "component": "div",
        "props": {"class": "text-caption text-medium-emphasis mb-2"},
        "text": f"上次手动搜索 {manual.get('finished_at') or ''}，耗时 {manual.get('duration_seconds', 0)} 秒",
    })
    if manual.get("error"):
        out.append({
            "component": "VAlert",
            "props": {
                "type": "warning",
                "variant": "tonal",
                "density": "compact",
                "class": "mb-2",
                "text": f"搜索失败：{manual.get('error')}",
            },
        })
    if items:
        table = {
            "component": "VTable",
            "props": {"density": "compact", "hover": True},
            "content": [
                {
                    "component": "thead",
                    "content": [{
                        "component": "tr",
                        "content": [
                            {"component": "th", "text": "资源标题"},
                            {"component": "th", "text": "分享链接（含提取码，点「复制」）"},
                            {"component": "th", "text": "提取码"},
                            {"component": "th", "text": "发布时间"},
                        ],
                    }],
                },
                {"component": "tbody", "content": [_manual_row(item) for item in items[:MAX_MANUAL_ROWS]]},
            ],
        }
        out.append({
            "component": "div",
            "props": {"class": "text-subtitle-2 font-weight-bold mt-3 mb-2"},
            "text": f"搜索结果（{len(items)} 条）",
        })
        out.append(table)
    elif not manual.get("error"):
        out.append({
            "component": "VAlert",
            "props": {
                "type": "info",
                "variant": "tonal",
                "density": "compact",
                "class": "mb-2",
                "text": "没有搜到 115 分享，换个关键词再试试。",
            },
        })
    return out


def build_page(
    plugin_id: str,
    result: Optional[dict],
    progress: str,
    logs: List[str],
    manual: Optional[dict] = None,
) -> List[dict]:
    """生成入库明细 / 运行日志详情页。"""
    header: List[dict] = []
    if progress:
        header.append({
            "component": "VAlert",
            "props": {"type": "info", "variant": "tonal", "class": "mb-3", "text": f"正在执行：{progress}"},
        })

    actions: dict = {
        "component": "div",
        "props": {"class": "d-flex align-center flex-wrap ga-2 mb-3"},
        "content": [
            {
                "component": "VBtn",
                "props": {"color": "primary", "prepend-icon": "mdi-cloud-search", "disabled": bool(progress)},
                "text": "立即搜索入库",
                "events": {"click": {"api": f"plugin/{plugin_id}/sync", "method": "post", "params": {}}},
            },
            {
                "component": "VBtn",
                "props": {"color": "warning", "variant": "tonal", "prepend-icon": "mdi-link-variant-off",
                          "disabled": bool(progress)},
                "text": "立即巡检失效",
                "events": {"click": {"api": f"plugin/{plugin_id}/check", "method": "post", "params": {}}},
            },
            {
                "component": "VBtn",
                "props": {"variant": "tonal", "prepend-icon": "mdi-access-point-check"},
                "text": "连通性探测",
                "events": {"click": {"api": f"plugin/{plugin_id}/probe", "method": "post", "params": {}}},
            },
            {
                "component": "VBtn",
                "props": {"variant": "tonal", "prepend-icon": "mdi-refresh"},
                "text": "刷新状态",
                "events": {"click": {"api": f"plugin/{plugin_id}/refresh", "method": "post", "params": {}}},
            },
            {
                "component": "VBtn",
                "props": {"variant": "text", "color": "error", "prepend-icon": "mdi-delete-sweep-outline"},
                "text": "清空日志",
                "events": {"click": {"api": f"plugin/{plugin_id}/clear_log", "method": "post", "params": {}}},
            },
        ],
    }

    manual_nodes = _manual_section(plugin_id, manual or {}, progress)

    if result is None:
        return header + [actions] + manual_nodes + [{
            "component": "VAlert",
            "props": {
                "type": "info",
                "variant": "tonal",
                "text": "还没有运行记录。点击「立即搜索入库」，或等待定时任务执行；完成后点「刷新状态」查看明细与日志。",
            },
        }, _logs_panel(logs)]

    stats = result.get("stats") or {}
    mode = "搜索入库" if result.get("mode") == "sync" else "失效巡检"
    actions["content"].append({
        "component": "span",
        "props": {"class": "text-caption text-medium-emphasis"},
        "text": f"上次{mode} {result.get('finished_at') or ''}，耗时 {stats.get('duration_seconds', 0)} 秒",
    })

    out: List[dict] = header + [actions] + manual_nodes
    if result.get("mode") == "sync":
        chips = [
            _stat_chip("订阅", stats.get("subscriptions", 0)),
            _stat_chip("搜索", stats.get("searched", 0), "info"),
            _stat_chip("新入库", stats.get("imported", 0), "success"),
            _stat_chip("已存在", (stats.get("duplicated") or 0) + (stats.get("already") or 0), "grey"),
            _stat_chip("无资源", stats.get("no_result", 0), "grey"),
            _stat_chip("失败", stats.get("failed", 0), "error"),
        ]
    else:
        chips = [
            _stat_chip("挂载", stats.get("mounts", 0)),
            _stat_chip("巡检", stats.get("checked", 0), "info"),
            _stat_chip("纳管", stats.get("managed", 0), "info"),
            _stat_chip("未纳管", stats.get("unmanaged", 0), "grey"),
            _stat_chip("失效", stats.get("expired", 0), "warning"),
            _stat_chip("已换链接", stats.get("replaced", 0), "success"),
            _stat_chip("失败", stats.get("failed", 0), "error"),
        ]
    out.append({
        "component": "div",
        "props": {"class": "d-flex align-center flex-wrap mb-2"},
        "content": chips,
    })

    for error in (result.get("errors") or [])[:MAX_ERRORS]:
        out.append({
            "component": "VAlert",
            "props": {"type": "warning", "variant": "tonal", "density": "compact", "class": "mb-2", "text": str(error)},
        })

    rows = result.get("rows") or []
    if rows:
        table = {
            "component": "VTable",
            "props": {"density": "compact", "hover": True},
            "content": [
                {
                    "component": "thead",
                    "content": [{
                        "component": "tr",
                        "content": [
                            {"component": "th", "text": "订阅"},
                            {"component": "th", "text": "搜索关键词"},
                            {"component": "th", "text": "分享码"},
                            {"component": "th", "text": "结果"},
                            {"component": "th", "text": "说明"},
                        ],
                    }],
                },
                {"component": "tbody", "content": [_table_row(row) for row in rows[:MAX_ROWS]]},
            ],
        }
        out.append({
            "component": "div",
            "props": {"class": "text-subtitle-1 font-weight-bold mt-3 mb-2"},
            "text": f"明细（{len(rows)} 条）",
        })
        out.append(table)
    else:
        out.append({
            "component": "VAlert",
            "props": {
                "type": "success" if not result.get("errors") else "warning",
                "variant": "tonal",
                "class": "mb-2",
                "text": "本次没有需要处理的条目。",
            },
        })

    out.append(_logs_panel(logs))
    return out
