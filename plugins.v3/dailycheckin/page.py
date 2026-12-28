"""Vuetify JSON 页面：每日签到配置表单、签到结果 / Cookie 状态 / 115 扫码登录 / 运行日志详情页。"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

# 详情页最多展示的错误/任务行数
MAX_ROWS = 50

_STATUS_META = {
    "success": ("成功", "success"),
    "already": ("已签到", "info"),
    "invalid_cookie": ("Cookie 失效", "error"),
    "error": ("失败", "error"),
    "skipped": ("跳过", "grey"),
}


def _col(content: List[dict], **props: Any) -> dict:
    """生成栅格列。"""
    return {"component": "VCol", "props": props or {"cols": 12}, "content": content}


def _row(*cols: dict) -> dict:
    """生成栅格行。"""
    return {"component": "VRow", "content": list(cols)}


def _switch(model: str, label: str, hint: str = "", md: int = 3) -> dict:
    """生成开关字段列。"""
    props: Dict[str, Any] = {"model": model, "label": label}
    if hint:
        props.update({"hint": hint, "persistent-hint": True})
    return _col([{"component": "VSwitch", "props": props}], cols=12, md=md)


def _text(model: str, label: str, hint: str = "", md: int = 4, **extra: Any) -> dict:
    """生成文本输入列。"""
    props: Dict[str, Any] = {"model": model, "label": label, **extra}
    if hint:
        props.update({"hint": hint, "persistent-hint": True})
    return _col([{"component": "VTextField", "props": props}], cols=12, md=md)


def _textarea(model: str, label: str, hint: str = "", rows: int = 3, md: int = 12, **extra: Any) -> dict:
    """生成多行文本输入列（Cookie 这类长文本用）。"""
    props: Dict[str, Any] = {
        "model": model,
        "label": label,
        "rows": rows,
        "auto-grow": True,
        "variant": "outlined",
        **extra,
    }
    if hint:
        props.update({"hint": hint, "persistent-hint": True})
    return _col([{"component": "VTextarea", "props": props}], cols=12, md=md)


def _select(model: str, label: str, items: List[dict], hint: str = "", md: int = 4) -> dict:
    """生成下拉选择列。"""
    props: Dict[str, Any] = {"model": model, "label": label, "items": items}
    if hint:
        props.update({"hint": hint, "persistent-hint": True})
    return _col([{"component": "VSelect", "props": props}], cols=12, md=md)


def _section(title: str) -> dict:
    """生成分组标题行。"""
    return _row(_col([{
        "component": "div",
        "props": {"class": "text-subtitle-1 font-weight-bold mt-2"},
        "text": title,
    }]))


def _alert(kind: str, text: str, **extra: Any) -> dict:
    """生成提示条。"""
    props: Dict[str, Any] = {"type": kind, "variant": "tonal", "class": "mb-2", "text": text}
    props.update(extra)
    return {"component": "VAlert", "props": props}


def build_form() -> List[dict]:
    """生成配置页面。"""
    return [
        {
            "component": "VForm",
            "content": [
                _row(
                    _switch("enabled", "启用插件"),
                    _switch("notify", "签到后发送通知"),
                    _switch("onlyonce", "保存后立即签到一次"),
                ),
                _row(_col([{
                    "component": "VCronField",
                    "props": {
                        "model": "cron",
                        "label": "定时签到周期",
                        "placeholder": "5 位 cron 表达式，留空不定时",
                        "hint": "按标准 crontab 解析，例如 5 8 * * * 表示每天 8:05",
                        "persistent-hint": True,
                    },
                }], cols=12, md=4)),
                _row(_select(
                    "retry_times",
                    "失败自动重试次数",
                    [
                        {"title": "不重试", "value": 0},
                        {"title": "1 次", "value": 1},
                        {"title": "2 次", "value": 2},
                        {"title": "3 次", "value": 3},
                    ],
                    "签到出现错误（网络异常 / 接口 409 等）时自动重试；Cookie 失效、已签到不重试",
                    md=4,
                )),
                _row(_text(
                    "retry_delay",
                    "重试间隔（秒）",
                    "每次失败后等待多久再重试，范围 1~600 秒，默认 10 秒",
                    md=4,
                )),

                _section("re0.me 签到"),
                _row(
                    _select(
                        "re0_mode",
                        "re0.me 签到类型（每天只能签一种）",
                        [
                            {"title": "关闭", "value": "off"},
                            {"title": "普通签到（每日签到）", "value": "normal"},
                            {"title": "赌狗签到（消耗积分）", "value": "gambler"},
                        ],
                        "站点限制：普通签到与赌狗签到每天只能签一种，这里三选一；默认普通签到",
                        md=4,
                    ),
                    _text("re0_proxy", "代理地址", "站点常态化屏蔽大陆 IP，必须填 HTTP 代理，例如 http://127.0.0.1:7890", md=4),
                    _text("re0_ua", "User-Agent", "需与导出 Cookie 的浏览器一致（cf_clearance 绑定 IP 与 UA），留空用默认值", md=4),
                ),
                _row(
                    _textarea(
                        "re0_cookie",
                        "re0 Cookie",
                        "浏览器 F12 里复制完整 Cookie（必须包含 cf_clearance 等字段），并与代理出口 IP 一致；"
                        "失效后在此粘贴新 Cookie 保存即可恢复，无需重启",
                        rows=3,
                    ),
                ),

                _section("115 网盘（枫叶签到）"),
                _row(_switch("p115_enabled", "启用 115 枫叶签到（每日签到）", md=3)),
                _row(
                    _textarea(
                        "p115_cookie",
                        "115 Cookie（安卓端）",
                        "必须是安卓端 Cookie（含 UID 字段）。推荐在插件详情页点「115 扫码登录」，手机扫码确认后会自动写入这里；"
                        "不要用浏览器网页 Cookie，签到会失败",
                        rows=3,
                    ),
                ),

                _row(_col([{
                    "component": "VAlert",
                    "props": {
                        "type": "info",
                        "variant": "tonal",
                        "text": (
                            "re0.me 签到走「Cookie + Server Action」纯 HTTP 请求，不依赖 Playwright；"
                            "普通签到与赌狗签到是同一个接口的不同参数（普通 [false]，赌狗 [true]，赌狗会消耗积分），站点限制每天只能签一种，所以这里三选一。"
                            "115 枫叶签到使用安卓端 Cookie 调 points_sign 接口。"
                            "签到失败（网络异常 / 409 等）会按设置的次数与间隔自动重试；"
                            "签到结果会通过 MoviePilot 原生通知渠道发送；任一站点 Cookie 失效时会在详情页顶部提示并按同一渠道通知，"
                            "替换 Cookie 保存后立即恢复。"
                        ),
                    },
                }])),
            ],
        }
    ]


def _chip(text: str, color: str = "default", size: str = "small") -> dict:
    """生成标签。"""
    return {"component": "VChip", "props": {"size": size, "color": color, "variant": "tonal", "class": "me-2 mb-1"}, "text": text}


def _item_row(item: dict) -> dict:
    """生成签到结果表中的一行。"""
    label, color = _STATUS_META.get(str(item.get("status") or ""), (str(item.get("status") or ""), "grey"))
    return {
        "component": "tr",
        "content": [
            {"component": "td", "props": {"class": "text-no-wrap"}, "content": [{"component": "span", "text": str(item.get("at") or "")}]},
            {"component": "td", "content": [{"component": "span", "text": str(item.get("label") or "")}]},
            {"component": "td", "content": [_chip(label, color)]},
            {"component": "td", "content": [{"component": "span", "text": str(item.get("message") or "")}]},
        ],
    }


def _cookie_alerts(state: dict, flags: dict) -> List[dict]:
    """生成 Cookie 失效 / 未配置提示条。"""
    out: List[dict] = []
    if state.get("re0_invalid"):
        reason = str(state.get("re0_reason") or "").strip()
        text = (
            ("re0.me Cookie 已失效：" + reason + "。" if reason else "re0.me Cookie 已失效。")
            + " 请重新在浏览器导出 Cookie（与代理出口 IP 一致、包含 cf_clearance），"
            + "到右下角齿轮「设置」里替换「re0 Cookie」并保存即可恢复，无需重启。"
        )
        out.append(_alert("error", text))
    if state.get("p115_invalid"):
        reason = str(state.get("p115_reason") or "").strip()
        text = (
            ("115 Cookie 已失效：" + reason + "。" if reason else "115 Cookie 已失效。")
            + " 在下方「115 扫码登录」用手机 115 App 扫码并确认即可自动更新，或在设置里替换「115 Cookie」保存。"
        )
        out.append(_alert("error", text))
    if not flags.get("has_re0_cookie") and flags.get("re0_mode") in ("normal", "gambler"):
        out.append(_alert("warning", "尚未配置 re0 Cookie，re0 签到会失败。请到「设置」中填写。"))
    if not flags.get("has_p115_cookie") and flags.get("p115_enabled"):
        out.append(_alert("warning", "尚未配置 115 Cookie，可在下方「115 扫码登录」扫码获取，或到「设置」中填写。"))
    return out


def _qr_card(plugin_id: str, session: Optional[dict], qr_image_url: str, flags: dict) -> dict:
    """生成 115 扫码登录卡片。"""
    has_cookie = bool(flags.get("has_p115_cookie"))
    status = str((session or {}).get("status") or "")
    message = str((session or {}).get("message") or "")
    active = status in ("waiting", "scanned") and bool(qr_image_url)
    content: List[dict] = []

    if active:
        content.append({
            "component": "VImg",
            "props": {
                "src": qr_image_url,
                "alt": "115 扫码登录二维码",
                "width": 200,
                "height": 200,
                "class": "rounded border mx-auto d-block my-2",
            },
        })
        content.append({
            "component": "div",
            "props": {"class": "text-body-2 text-center mb-2"},
            "text": message or "请用手机 115 App 扫描二维码并在手机上确认",
        })
        content.append({
            "component": "div",
            "props": {"class": "d-flex align-center flex-wrap ga-2 justify-center"},
            "content": [
                {
                    "component": "VBtn",
                    "props": {"color": "primary", "prepend-icon": "mdi-qrcode-scan"},
                    "text": "刷新扫码状态",
                    "events": {"click": {"api": f"plugin/{plugin_id}/qr_check", "method": "post", "params": {}}},
                },
                {
                    "component": "VBtn",
                    "props": {"variant": "tonal", "prepend-icon": "mdi-refresh"},
                    "text": "重新生成二维码",
                    "events": {"click": {"api": f"plugin/{plugin_id}/qr_start", "method": "post", "params": {}}},
                },
            ],
        })
        content.append({
            "component": "div",
            "props": {"class": "text-caption text-medium-emphasis text-center mt-2"},
            "text": "手机扫码确认后插件会自动换取并保存安卓端 Cookie（后台轮询约 5 分钟有效），成功后点「刷新状态」查看。",
        })
    else:
        if status == "success":
            content.append(_alert("success", message or "扫码登录成功，115 Cookie 已更新。"))
        elif status in ("expired", "canceled", "error"):
            content.append(_alert("warning", message or "二维码已失效，请重新获取。"))
        content.append({
            "component": "div",
            "props": {"class": "d-flex align-center flex-wrap ga-2"},
            "content": [
                {
                    "component": "VBtn",
                    "props": {"color": "primary", "prepend-icon": "mdi-qrcode"},
                    "text": "115 扫码登录（获取 Cookie）",
                    "events": {"click": {"api": f"plugin/{plugin_id}/qr_start", "method": "post", "params": {}}},
                },
                {
                    "component": "VBtn",
                    "props": {"variant": "tonal", "prepend-icon": "mdi-refresh"},
                    "text": "刷新状态",
                    "events": {"click": {"api": f"plugin/{plugin_id}/refresh", "method": "post", "params": {}}},
                },
                _chip("115 Cookie：" + ("已配置" if has_cookie else "未配置"), "success" if has_cookie else "warning"),
            ],
        })
        content.append({
            "component": "div",
            "props": {"class": "text-caption text-medium-emphasis mt-2"},
            "text": "点「115 扫码登录」生成二维码，用手机 115 App 扫码并在手机上确认，插件会自动用安卓端身份保存 Cookie 并填入上方配置。",
        })

    return {
        "component": "VCard",
        "props": {"variant": "tonal", "class": "mb-3"},
        "content": [
            {
                "component": "VCardText",
                "content": [
                    {
                        "component": "div",
                        "props": {"class": "text-subtitle-1 font-weight-bold mb-2"},
                        "text": "115 扫码登录（更新 115 Cookie）",
                    },
                    *content,
                ],
            }
        ],
    }


def _logs_panel(logs: List[str]) -> dict:
    """生成运行日志折叠面板。"""
    if not logs:
        return {
            "component": "VAlert",
            "props": {"type": "info", "variant": "tonal", "density": "compact", "class": "mt-3", "text": "暂无运行日志。"},
        }
    lines = list(reversed(logs))
    return {
        "component": "VExpansionPanels",
        "props": {"class": "mt-3"},
        "content": [{
            "component": "VExpansionPanel",
            "content": [
                {
                    "component": "VExpansionPanelTitle",
                    "text": f"运行日志 · 最近 {len(lines)} 条",
                },
                {
                    "component": "VExpansionPanelText",
                    "content": [
                        {
                            "component": "div",
                            "props": {"class": "text-caption text-break py-1"},
                            "text": line,
                        }
                        for line in lines
                    ],
                },
            ],
        }],
    }


def build_page(
    plugin_id: str,
    result: Optional[dict],
    state: Optional[dict],
    session: Optional[dict],
    logs: List[str],
    *,
    enabled: bool = True,
    flags: Optional[dict] = None,
    qr_image_url: str = "",
) -> List[dict]:
    """生成每日签到详情页：Cookie 状态、操作按钮、最新结果表、115 扫码登录与运行日志。"""
    state = state or {}
    flags = flags or {}
    out: List[dict] = []

    if not enabled:
        out.append(_alert("warning", "插件未启用：请到右下角齿轮「设置」中勾选「启用插件」并保存。"))
    out.extend(_cookie_alerts(state, flags))

    actions = {
        "component": "div",
        "props": {"class": "d-flex align-center flex-wrap ga-2 mb-3"},
        "content": [
            {
                "component": "VBtn",
                "props": {"color": "primary", "prepend-icon": "mdi-check-decagram", "disabled": not enabled},
                "text": "立即签到",
                "events": {"click": {"api": f"plugin/{plugin_id}/run", "method": "post", "params": {}}},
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
    out.append(actions)

    if result is None:
        out.append(_alert(
            "info",
            "还没有签到记录。点击「立即签到」手动执行一次，或等待定时任务执行；完成后点击「刷新状态」查看结果。",
        ))
    else:
        finished_at = str(result.get("finished_at") or "")
        duration = result.get("duration_seconds", 0)
        out.append({
            "component": "div",
            "props": {"class": "d-flex align-center flex-wrap mb-2"},
            "content": [
                {
                    "component": "span",
                    "props": {"class": "text-caption text-medium-emphasis me-3"},
                    "text": f"上次签到 {finished_at}，耗时 {duration} 秒",
                },
            ],
        })
        items = result.get("items") or []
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
                                {"component": "th", "text": "时间"},
                                {"component": "th", "text": "任务"},
                                {"component": "th", "text": "结果"},
                                {"component": "th", "text": "说明"},
                            ],
                        }],
                    },
                    {"component": "tbody", "content": [_item_row(item) for item in items[:MAX_ROWS]]},
                ],
            }
            out.append(table)
        else:
            out.append(_alert("warning", "上次签到没有执行任何任务：re0 与 115 的签到开关都未开启。"))

    out.append(_qr_card(plugin_id, session, qr_image_url, flags))
    out.append(_logs_panel(logs))
    return out
