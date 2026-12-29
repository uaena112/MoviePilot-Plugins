"""每日签到：定时为 re0.me（普通签到 / 赌狗签到）与 115 网盘（枫叶签到）执行签到。

- re0.me 使用「浏览器 Cookie + Next.js Server Action」纯 HTTP 签到，不依赖 Playwright / 无头浏览器；
  站点常态化屏蔽大陆 IP，必须配置可用的 HTTP 代理；cf_clearance 与出口 IP、User-Agent 绑定。
- 115 网盘使用安卓端 Cookie 调用 points_sign 接口（不要用浏览器网页 Cookie，会失败）；
  插件详情页提供「115 扫码登录」，手机扫码确认后自动写入安卓端 Cookie。
- 签到结果通过 MoviePilot 原生通知渠道（self.post_message）发送；Cookie 失效时提醒并给出替换 / 扫码入口。
"""

from __future__ import annotations

import hashlib
import json
import re
import threading
import time
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote

import httpx

from app.schemas import Response
from app.sdk import scheduler as scheduler_sdk
from app.sdk.logging import logger
from app.sdk.plugin import _PluginBase

from .page import build_form, build_page

PLUGIN_VERSION = "1.0.4"
RESULT_FILE = "result.json"
STATE_FILE = "state.json"
QR_FILE = "qr_session.json"
LOG_FILE = "history.log"
MAX_LOG_LINES = 300
PAGE_LOG_LINES = 120
RUN_ONCE_JOB_ID = "run"

# 任务状态
STATUS_SUCCESS = "success"
STATUS_ALREADY = "already"
STATUS_INVALID = "invalid_cookie"
STATUS_ERROR = "error"
STATUS_OK_SET = (STATUS_SUCCESS, STATUS_ALREADY)

# ----------------------------------------------------------------------------
# re0.me 签到参数（来自抓包：普通签到 = checkIn(false)，赌狗签到 = checkIn(true)）
# ----------------------------------------------------------------------------
RE0_BASE = "https://re0.me"
RE0_CHECKIN_NAME = "checkIn"
RE0_DEFAULT_ACTION = "4035ea1f3d636dc87ddf10196c2103e4c8b9d442c2"
RE0_ROUTER_STATE = (
    "%5B%22%22%2C%7B%22children%22%3A%5B%22(app)%22%2C%7B%22children%22%3A"
    "%5B%22__PAGE__%22%2C%7B%7D%2Cnull%2Cnull%5D%7D%2Cnull%2Cnull%5D%7D%2Cnull%2Cnull%2Ctrue%5D"
)
RE0_DEFAULT_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/159.0.0.0 Safari/537.36 Edg/159.0.0.0"
)
# re0.me 登录态 / 安全验证 Cookie（来自站点实际下发的 Cookie 名）
# hdh_sa_token 是 Server Action 的「安全验证」令牌：每次 GET 首页由服务端重新下发，
# 签到 POST 必须带上本次最新的一份，否则站点返回 409 action_token_invalid（安全验证已更新，请重试）
RE0_SA_TOKEN_COOKIE = "hdh_sa_token"
RE0_SECURITY_COOKIES = (RE0_SA_TOKEN_COOKIE,)
RE0_CHUNK_RE = re.compile(r'/_next/static/chunks/[^"\\\s>]+\.js')
RE0_ACTION_RE = re.compile(
    r'createServerReference\)\("([0-9a-f]{40,})"[^)]{0,200}?"' + RE0_CHECKIN_NAME + r'"'
)
RE0_MAX_CHUNKS = 12

# ----------------------------------------------------------------------------
# 115 网盘（枫叶签到）参数
# ----------------------------------------------------------------------------
P115_UA = "Mozilla/5.0"
P115_SIGN_URL = "https://proapi.115.com/android/2.0/user/points_sign"
P115_QR_APP = "android"
P115_QR_TOKEN_URL = f"https://qrcodeapi.115.com/api/1.0/{P115_QR_APP}/1.0/token/"
P115_QR_IMAGE_PREFIX = f"https://qrcodeapi.115.com/api/1.0/{P115_QR_APP}/1.0/qrcode?uid="
P115_QR_STATUS_URL = "https://qrcodeapi.115.com/get/status/"
P115_QR_RESULT_URL = f"https://qrcodeapi.115.com/app/1.0/{P115_QR_APP}/1.0/login/qrcode/"
P115_QR_POLL_SECONDS = 2.0
P115_QR_MAX_SECONDS = 300

# 签到失败后的默认重试间隔（秒）；次数与间隔分别由配置 retry_times / retry_delay 控制
RETRY_DELAY_SECONDS = 10

DEFAULT_CONFIG: Dict[str, Any] = {
    "enabled": False,
    "notify": True,
    "onlyonce": False,
    "cron": "5 8 * * *",
    "retry_times": 1,
    "retry_delay": 10,
    "re0_mode": "normal",
    "re0_cookie": "",
    "re0_ua": RE0_DEFAULT_UA,
    "re0_proxy": "",
    "p115_enabled": True,
    "p115_cookie": "",
}

# re0.me 签到类型：站点限制普通签到与赌狗签到每天只能签一种，三选一
RE0_MODE_OFF = "off"
RE0_MODE_NORMAL = "normal"
RE0_MODE_GAMBLER = "gambler"
RE0_MODES = (RE0_MODE_OFF, RE0_MODE_NORMAL, RE0_MODE_GAMBLER)


class CheckinError(Exception):
    """签到 / 扫码流程中的可读错误。"""


def _plain(value: Any) -> str:
    """取枚举值或对象的字符串形式。"""
    return str(getattr(value, "value", value) or "").strip()


def _as_int(value: Any) -> Optional[int]:
    """尽量把任意输入转为整数，失败返回 None。"""
    if isinstance(value, bool) or value is None:
        return None
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        try:
            return int(float(str(value).strip()))
        except (TypeError, ValueError):
            return None


def normalize_cookie(raw: Any) -> str:
    """把浏览器导出的整段 Cookie（可能带换行 / 多余空格）规范为单行 `k=v; k=v`。"""
    text = str(raw or "").strip()
    if not text:
        return ""
    if text.lower().startswith("cookie:"):
        text = text[len("cookie:"):]
    parts = [part.strip() for part in re.split(r"[;\r\n]+", text) if part.strip()]
    return "; ".join(parts)


def cookie_hash(cookie: str) -> str:
    """Cookie 摘要（只用于判断配置里的 Cookie 是否被替换，不保存明文）。"""
    return hashlib.sha256(normalize_cookie(cookie).encode("utf-8")).hexdigest()[:16]


def _normalize_retry_times(value: Any) -> int:
    """归一失败重试次数：0~5 的整数，默认 1 次，非法值回退默认值。"""
    if isinstance(value, bool) or value is None:
        return 1
    try:
        times = int(str(value).strip())
    except (TypeError, ValueError):
        return 1
    return max(0, min(times, 5))


def _normalize_retry_delay(value: Any) -> int:
    """归一失败重试间隔（秒）：1~600 的整数，默认 10 秒，非法值回退默认值。"""
    if isinstance(value, bool) or value is None:
        return 10
    try:
        delay = int(str(value).strip())
    except (TypeError, ValueError):
        return 10
    return max(1, min(delay, 600))


def _normalize_re0_mode(raw: Any) -> str:
    """归一 re0 签到类型（off / normal / gambler），并兼容 1.0.0 的两个独立布尔开关。"""
    if not isinstance(raw, dict):
        return RE0_MODE_NORMAL
    if "re0_mode" in raw:
        mode = str(raw.get("re0_mode") or "").strip().lower()
        return mode if mode in RE0_MODES else RE0_MODE_NORMAL
    if "re0_normal" in raw or "re0_gambler" in raw:
        normal = bool(raw.get("re0_normal"))
        gambler = bool(raw.get("re0_gambler"))
        if normal and not gambler:
            return RE0_MODE_NORMAL
        if gambler and not normal:
            return RE0_MODE_GAMBLER
        if normal and gambler:
            return RE0_MODE_NORMAL  # 旧配置两个都开时只取普通签到（不消耗积分）
        return RE0_MODE_OFF
    return RE0_MODE_NORMAL


def _normalize_config(config: Optional[dict]) -> Dict[str, Any]:
    """合并默认配置并做类型归一。"""
    cfg = dict(DEFAULT_CONFIG)
    if isinstance(config, dict):
        for key in cfg:
            if key in config:
                cfg[key] = config[key]
    cfg["enabled"] = bool(cfg.get("enabled"))
    cfg["notify"] = bool(cfg.get("notify"))
    cfg["onlyonce"] = bool(cfg.get("onlyonce"))
    cfg["retry_times"] = _normalize_retry_times(cfg.get("retry_times"))
    cfg["retry_delay"] = _normalize_retry_delay(cfg.get("retry_delay"))
    cfg["re0_mode"] = _normalize_re0_mode(config)
    cfg["p115_enabled"] = bool(cfg.get("p115_enabled"))
    cfg["cron"] = str(cfg.get("cron") or "").strip()
    cfg["re0_cookie"] = str(cfg.get("re0_cookie") or "").strip()
    cfg["re0_ua"] = str(cfg.get("re0_ua") or "").strip() or RE0_DEFAULT_UA
    cfg["re0_proxy"] = str(cfg.get("re0_proxy") or "").strip()
    cfg["p115_cookie"] = str(cfg.get("p115_cookie") or "").strip()
    return cfg


def _make_client(proxy: str = "", timeout: float = 30.0) -> httpx.Client:
    """创建 HTTP 客户端；配置了代理时用于 re0.me 访问。"""
    kwargs: Dict[str, Any] = {
        "timeout": timeout,
        "follow_redirects": False,
        "headers": {"accept-language": "zh-CN,zh;q=0.9,en;q=0.8"},
    }
    proxy = (proxy or "").strip()
    if proxy:
        kwargs["proxy"] = proxy
    return httpx.Client(**kwargs)


# ----------------------------------------------------------------------------
# re0.me 签到（纯 HTTP）
# ----------------------------------------------------------------------------


def _merge_cookie_header(base_cookie: str, client: httpx.Client) -> str:
    """把 base Cookie 与客户端 Cookie 罐里站点下发的 Cookie 合并（同名以新下发为准）。"""
    parts: Dict[str, str] = {}
    order: List[str] = []
    for chunk in (base_cookie or "").split(";"):
        name, sep, value = chunk.strip().partition("=")
        if sep and name.strip() and name.strip() not in parts:
            parts[name.strip()] = value.strip()
            order.append(name.strip())
    try:
        for cookie in client.cookies.jar:
            name = str(cookie.name or "").strip()
            if not name:
                continue
            if name not in parts:
                order.append(name)
            parts[name] = str(cookie.value or "")
    except Exception:  # noqa: BLE001 - 读取 Cookie 罐失败时退回原 Cookie
        pass
    return "; ".join(f"{name}={parts[name]}" for name in order)


def _re0_base_headers(ua: str, cookie: str) -> Dict[str, str]:
    """re0.me 通用请求头（cookie 为空时不写该头，交给客户端 Cookie 罐自动携带）。"""
    headers = {
        "user-agent": ua or RE0_DEFAULT_UA,
        "accept-language": "zh-CN,zh;q=0.9,en;q=0.8",
    }
    if cookie:
        headers["cookie"] = cookie
    return headers


def _re0_seed_cookie_jar(client: httpx.Client, cookie: str, drop_security: bool = True) -> None:
    """把用户填写的 Cookie 写进客户端 Cookie 罐，供后续请求自动携带。

    drop_security=True 时会丢掉用户 Cookie 里旧的 hdh_sa_token：该令牌必须由本次
    GET 首页重新签发，沿用旧值只会一直拿到 409 action_token_invalid。
    """
    for part in (cookie or "").split(";"):
        name, sep, value = part.strip().partition("=")
        name, value = name.strip(), value.strip()
        if not sep or not name or name.lower() in ("path", "domain", "expires", "max-age"):
            continue
        if drop_security and name in RE0_SECURITY_COOKIES:
            continue
        try:
            client.cookies.set(name, value, domain="re0.me", path="/")
        except Exception:  # noqa: BLE001 - 单个 Cookie 非法不影响整体
            continue


def _re0_cookie_names(client: httpx.Client) -> List[str]:
    """返回客户端 Cookie 罐里的 Cookie 名（只用于日志，不含值）。"""
    names: List[str] = []
    try:
        for cookie in client.cookies.jar:
            name = str(cookie.name or "").strip()
            if name and name not in names:
                names.append(name)
    except Exception:  # noqa: BLE001
        pass
    return names


def _re0_sa_token_ready(client: httpx.Client) -> bool:
    """GET 首页后是否已拿到服务端新签发的 hdh_sa_token。"""
    return RE0_SA_TOKEN_COOKIE in _re0_cookie_names(client)


def _result(status: str, message: str, **extra: Any) -> Dict[str, Any]:
    """构造单个签到任务的结果。"""
    data: Dict[str, Any] = {"status": status, "message": message}
    data.update(extra)
    return data


def re0_discover_action(
    client: httpx.Client, cookie: str, ua: str
) -> Tuple[Optional[str], Optional[Dict[str, Any]]]:
    """从 re0.me 首页与 layout chunk 中探测 checkIn 的 Server Action ID。

    首页 GET 同时承担「刷新 hdh_sa_token」的作用：服务端在文档导航请求里下发新的安全验证
    Cookie，签到 POST 必须带这一份，否则返回 409 action_token_invalid。

    返回 (action_id, 错误结果)。action_id 为 None 且错误结果为 None 表示未探测到（可回退默认 ID）；
    返回错误结果时表示首页就被 Cloudflare / 网络拦截，签到无需继续。
    """
    headers = _re0_base_headers(ua, cookie)
    headers["accept"] = "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"
    # 必须是文档导航请求，站点才会把它当作真实页面访问并签发安全验证 Cookie
    headers["upgrade-insecure-requests"] = "1"
    headers["sec-fetch-dest"] = "document"
    headers["sec-fetch-mode"] = "navigate"
    headers["sec-fetch-site"] = "same-origin"
    headers["sec-fetch-user"] = "?1"
    # 禁用缓存：避免 CDN 返回旧部署的 HTML / chunk，导致拿到的 Server Action ID 过期（签到返回 409）
    headers["cache-control"] = "no-cache"
    headers["pragma"] = "no-cache"
    try:
        resp = client.get(RE0_BASE + "/", headers=headers)
    except httpx.HTTPError as err:
        return None, _result(STATUS_ERROR, f"访问 re0.me 失败：{err}", kind="network")
    if resp.status_code == 403:
        return None, _result(
            STATUS_INVALID,
            "re0.me 返回 403（Cloudflare）：出口 IP 被屏蔽或 cf_clearance 已失效，请检查代理与 Cookie",
            kind="cf_block",
        )
    if resp.status_code != 200:
        return None, _result(STATUS_ERROR, f"re0.me 首页返回 HTTP {resp.status_code}", kind="http_status")
    html = resp.text or ""
    chunks = RE0_CHUNK_RE.findall(html)
    # 优先扫描 (app)/layout 的 chunk（签到函数就在这个文件里），再回退扫描前几个 chunk
    layout = [c for c in chunks if re.search(r"app/\(app\)/layout-", c)]
    candidates: List[str] = layout + [c for c in chunks if c not in layout][:RE0_MAX_CHUNKS]
    seen = set()
    for url in candidates:
        if url in seen:
            continue
        seen.add(url)
        try:
            sep = "&" if "?" in url else "?"
            chunk = client.get(
                f"{RE0_BASE}{quote(url, safe='/()@:._-~')}{sep}_={time.time_ns()}",
                headers={
                    **_re0_base_headers(ua, cookie),
                    "accept": "*/*",
                    "sec-fetch-dest": "script",
                    "sec-fetch-mode": "no-cors",
                    "sec-fetch-site": "same-origin",
                    "cache-control": "no-cache",
                    "pragma": "no-cache",
                },
            )
        except httpx.HTTPError:
            continue
        if chunk.status_code != 200:
            continue
        match = RE0_ACTION_RE.search(chunk.text or "")
        if match:
            return match.group(1), None
    return None, None


def _parse_re0_flight(text: str) -> Optional[Dict[str, Any]]:
    """从 Next.js RSC 流中找出包含 error / response / success / code 的 `1:{...}` 结果行。"""
    for raw_line in (text or "").splitlines():
        line = raw_line.strip()
        if not line or ":" not in line or not line[0].isdigit():
            continue
        _, _, rest = line.partition(":")
        rest = rest.strip()
        if not rest.startswith("{"):
            continue
        try:
            obj = json.loads(rest)
        except ValueError:
            continue
        if isinstance(obj, dict) and (
            "error" in obj or "response" in obj or "success" in obj or "code" in obj
        ):
            return obj
    body = (text or "").strip()
    if body.startswith("{"):
        try:
            obj = json.loads(body)
        except ValueError:
            obj = None
        if isinstance(obj, dict) and (
            "error" in obj or "response" in obj or "success" in obj or "code" in obj
        ):
            return obj
    return None


def _re0_snippet(text: str, limit: int = 160) -> str:
    """把响应体压成一行摘要，用于提示和日志。"""
    flat = re.sub(r"\s+", " ", text or "").strip()
    return flat if len(flat) <= limit else flat[:limit] + "…"


def _re0_parse_conflict(text: str) -> Dict[str, Any]:
    """解析 HTTP 409：今日已签过、安全验证 / Server Action 过期（可重试），或其它业务冲突。"""
    obj = _parse_re0_flight(text)
    message = ""
    description = ""
    code = ""
    if isinstance(obj, dict):
        code = str(obj.get("code") or "").strip()
        err = obj.get("error")
        if isinstance(err, dict):
            message = str(err.get("message") or "").strip()
            description = str(err.get("description") or "").strip()
            code = code or str(err.get("code") or "").strip()
        elif err is not None:
            message = str(err).strip()
        else:
            resp = obj.get("response")
            if isinstance(resp, dict):
                message = str(resp.get("message") or resp.get("msg") or "").strip()
            elif resp is not None:
                message = str(resp).strip()
            if not message and not description:
                message = str(obj.get("message") or obj.get("msg") or "").strip()
    if message or description:
        detail = "：".join(p for p in (message, description) if p)
        if code:
            detail = f"{detail}（{code}）"
    else:
        detail = _re0_snippet(text, 120)
    combined = f"{message} {description} {text or ''}".strip()
    low = combined.lower()
    if (
        code.lower() in ("action_token_invalid", "invalid_action_token", "invalid_server_action")
        or "安全验证已更新" in combined
        or "请重试" in message
        or "please retry" in low
    ):
        return _result(
            STATUS_ERROR,
            f"re0.me 安全验证已更新（{code or 'action_token_invalid'}）：{detail or '站点要求重试'}",
            kind="stale_action",
        )
    if any(word in combined for word in ("已经签到", "已签到", "已经参与", "已完成", "明天再来")):
        return _result(STATUS_ALREADY, detail or "今日已签到")
    if "server action" in low or "older or newer deployment" in low or "failed to find" in low:
        return _result(
            STATUS_ERROR,
            f"re0.me 签到接口返回 409（Server Action 已过期，站点可能刚更新部署）：{detail or '无响应体'}",
            kind="stale_action",
        )
    return _result(STATUS_ERROR, f"re0.me 返回 409（冲突）：{detail or '站点拒绝本次签到'}", kind="conflict")


def _re0_parse_response(status_code: int, text: str) -> Dict[str, Any]:
    """解析 re0.me 签到 Server Action 的 HTTP 响应。"""
    if status_code == 403:
        return _result(
            STATUS_INVALID,
            "re0.me 返回 403（Cloudflare）：出口 IP 被屏蔽或 cf_clearance 已失效，请检查代理与 Cookie",
            kind="cf_block",
        )
    if status_code == 409:
        return _re0_parse_conflict(text)
    if status_code == 428:
        detail = _re0_snippet(text, 120)
        return _result(
            STATUS_ERROR,
            f"re0.me 安全验证 token 缺失或过期（HTTP 428）：{detail or '站点未认可本次安全验证'}",
            kind="stale_action",
        )
    detail = _re0_snippet(text, 120)
    suffix = f"：{detail}" if detail else ""
    if status_code == 404:
        return _result(STATUS_ERROR, f"re0.me 签到接口返回 404（Server Action 可能已更新）{suffix}", kind="unknown_action")
    if status_code >= 500:
        return _result(STATUS_ERROR, f"re0.me 服务器异常（HTTP {status_code}）{suffix}", kind="http_status")
    if status_code != 200:
        return _result(STATUS_ERROR, f"re0.me 签到返回 HTTP {status_code}{suffix}", kind="http_status")

    obj = _parse_re0_flight(text)
    if obj is None:
        low = (text or "").lower()
        if "login" in low or "登录" in (text or ""):
            return _result(STATUS_INVALID, "re0.me Cookie 已失效（未登录）", kind="need_login")
        return _result(STATUS_ERROR, "未能解析 re0.me 返回结果", kind="unparsed")

    if "error" in obj and obj.get("error") is not None:
        err = obj.get("error")
        if not isinstance(err, dict):
            err = {"message": str(err)}
        message = str(err.get("message") or "").strip()
        description = str(err.get("description") or "").strip()
        combined = f"{message} {description}"
        code = str(err.get("code") or "").strip()
        if "已经签到" in combined or "已签到" in combined:
            return _result(STATUS_ALREADY, description or message or "今日已签到")
        if "登录" in combined or code in ("401", "403"):
            return _result(STATUS_INVALID, description or message or "re0.me Cookie 已失效", kind="need_login")
        detail = description or message or "未知错误"
        if message and description and message not in description:
            detail = f"{message}：{description}"
        return _result(STATUS_ERROR, detail, kind="api_error", code=code)

    if obj.get("success") is False:
        message = str(obj.get("message") or obj.get("msg") or "").strip()
        code = str(obj.get("code") or "").strip()
        combined = f"{message} {code}".lower()
        if code.lower() == "action_token_invalid" or "安全验证已更新" in message or "请重试" in message:
            return _result(
                STATUS_ERROR,
                f"re0.me 安全验证已更新（{code or 'action_token_invalid'}）：{message or '站点要求重试'}",
                kind="stale_action",
            )
        if any(word in message for word in ("已经签到", "已签到", "已经参与", "明天再来")):
            return _result(STATUS_ALREADY, message)
        if "登录" in combined or code in ("401", "403"):
            return _result(STATUS_INVALID, message or "re0.me Cookie 已失效", kind="need_login")
        return _result(STATUS_ERROR, message or f"re0.me 返回失败（code={code or '未知'}）", kind="api_error", code=code)

    response = obj.get("response")
    if isinstance(response, dict):
        message = str(response.get("message") or response.get("msg") or "").strip() or "签到成功"
        return _result(STATUS_SUCCESS, message)
    if response is not None:
        return _result(STATUS_SUCCESS, str(response) or "签到成功")
    return _result(STATUS_ERROR, "re0.me 返回结果为空", kind="unparsed")


def re0_checkin(
    client: httpx.Client,
    cookie: str,
    ua: str,
    action_id: str,
    gambler: bool = False,
) -> Dict[str, Any]:
    """向 re0.me 发送一次签到 Server Action 请求。

    gambler=False 普通签到（Body `[false]`），gambler=True 赌狗签到（Body `[true]`，会消耗积分）。
    """
    headers = _re0_base_headers(ua, cookie)
    headers.update(
        {
            "accept": "text/x-component",
            "content-type": "text/plain;charset=UTF-8",
            "next-action": action_id,
            "next-router-state-tree": RE0_ROUTER_STATE,
            "origin": RE0_BASE,
            "referer": RE0_BASE + "/",
            "sec-fetch-dest": "empty",
            "sec-fetch-mode": "cors",
            "sec-fetch-site": "same-origin",
        }
    )
    payload = b"[true]" if gambler else b"[false]"
    try:
        resp = client.post(RE0_BASE + "/", headers=headers, content=payload)
    except httpx.HTTPError as err:
        return _result(STATUS_ERROR, f"请求 re0.me 签到失败：{err}", kind="network")
    return _re0_parse_response(resp.status_code, resp.text or "")


# ----------------------------------------------------------------------------
# 115 网盘枫叶签到（安卓端 Cookie）
# ----------------------------------------------------------------------------


def p115_user_id(cookie: str) -> Optional[str]:
    """从 115 Cookie 的 UID 字段解析用户 ID（形如 `123456_A1_169...`）。"""
    for part in normalize_cookie(cookie).split(";"):
        name, sep, value = part.strip().partition("=")
        if sep and name.strip() == "UID":
            head = value.strip().partition("_")[0]
            return head if head.isdigit() else None
    return None


def _p115_error(resp: httpx.Response) -> Optional[Dict[str, Any]]:
    """检查 115 接口响应；成功返回 None，失败返回签到结果（含 Cookie 失效判定）。"""
    if resp.status_code in (401, 403):
        return _result(STATUS_INVALID, f"115 鉴权失败（HTTP {resp.status_code}），Cookie 已失效", kind="invalid")
    try:
        body = resp.json()
    except ValueError:
        return _result(STATUS_ERROR, f"115 返回非 JSON（HTTP {resp.status_code}）", kind="bad_json")
    if not isinstance(body, dict):
        return _result(STATUS_ERROR, "115 返回格式异常", kind="bad_json")
    if body.get("state", True) is not False:
        return None
    errno_value = _as_int(
        body.get("errno") or body.get("errNo") or body.get("errcode") or body.get("errCode")
    )
    error = str(body.get("error") or body.get("message") or body.get("msg") or "").strip()
    if errno_value in (99, 911) or "登录" in error or "验证账号" in error:
        detail = error or (f"错误码 {errno_value}" if errno_value is not None else "未登录")
        return _result(STATUS_INVALID, f"115 Cookie 已失效：{detail}", kind="invalid")
    return _result(STATUS_ERROR, f"115 返回错误：{error or f'错误码 {errno_value}'}", kind="api_error")


def p115_checkin(client: httpx.Client, cookie: str) -> Dict[str, Any]:
    """执行 115 枫叶签到：先查今日状态，未签到再提交带 token 的签到请求。"""
    cookie = normalize_cookie(cookie)
    if not cookie:
        return _result(STATUS_ERROR, "未配置 115 Cookie", kind="no_cookie")
    user_id = p115_user_id(cookie)
    if not user_id:
        return _result(
            STATUS_ERROR,
            "115 Cookie 缺少 UID 字段，请使用安卓端 Cookie 或在详情页扫码登录获取",
            kind="no_uid",
        )
    headers = {
        "cookie": cookie,
        "user-agent": P115_UA,
        "accept": "application/json, text/plain, */*",
        "origin": "https://115.com",
        "referer": "https://115.com/",
    }
    try:
        resp = client.get(P115_SIGN_URL, headers=headers)
    except httpx.HTTPError as err:
        return _result(STATUS_ERROR, f"请求 115 签到状态失败：{err}", kind="network")
    error = _p115_error(resp)
    if error is not None:
        return error
    body = resp.json()
    data = body.get("data") if isinstance(body, dict) else None
    if not isinstance(data, dict):
        data = {}
    if _as_int(data.get("is_sign_today")) == 1:
        return _result(STATUS_ALREADY, "今日已签到")

    timestamp = int(time.time())
    token = hashlib.sha1(f"{user_id}-Points_Sign@#115-{timestamp}".encode("utf-8")).hexdigest()
    try:
        resp = client.post(P115_SIGN_URL, headers=headers, data={"token": token, "token_time": timestamp})
    except httpx.HTTPError as err:
        return _result(STATUS_ERROR, f"提交 115 签到失败：{err}", kind="network")
    error = _p115_error(resp)
    if error is not None:
        return error
    try:
        body = resp.json()
    except ValueError:
        return _result(STATUS_ERROR, "115 签到返回非 JSON", kind="bad_json")
    data = body.get("data") if isinstance(body, dict) else None
    if not isinstance(data, dict):
        data = {}
    days = _as_int(data.get("continuous_day"))
    points = _as_int(data.get("points_num"))
    parts: List[str] = ["签到成功"]
    if days is not None:
        parts.append(f"连续签到 {days} 天")
    if points is not None:
        parts.append(f"获得 {points} 积分")
    return _result(STATUS_SUCCESS, "，".join(parts))


def p115_qr_token(client: httpx.Client) -> Dict[str, Any]:
    """获取 115 扫码登录二维码 token（uid/time/sign）。"""
    try:
        resp = client.get(P115_QR_TOKEN_URL, headers={"user-agent": P115_UA, "accept": "application/json"})
    except httpx.HTTPError as err:
        raise CheckinError(f"获取 115 登录二维码失败：{err}") from err
    if resp.status_code != 200:
        raise CheckinError(f"获取 115 登录二维码失败：HTTP {resp.status_code}")
    try:
        body = resp.json()
    except ValueError as err:
        raise CheckinError("获取 115 登录二维码失败：返回非 JSON") from err
    data = body.get("data") if isinstance(body, dict) else None
    if not isinstance(data, dict) or not data.get("uid"):
        raise CheckinError(f"获取 115 登录二维码失败：{body}")
    return {
        "uid": str(data.get("uid")),
        "time": data.get("time"),
        "sign": data.get("sign"),
    }


def p115_qr_status(client: httpx.Client, session: Dict[str, Any]) -> int:
    """查询 115 二维码扫码状态：0 未扫描 / 1 已扫描待确认 / 2 已确认 / -1 过期 / -2 取消。"""
    params = {"uid": session.get("uid"), "time": session.get("time"), "sign": session.get("sign")}
    try:
        resp = client.get(P115_QR_STATUS_URL, params=params, headers={"user-agent": P115_UA})
    except httpx.HTTPError as err:
        raise CheckinError(f"查询扫码状态失败：{err}") from err
    if resp.status_code != 200:
        raise CheckinError(f"查询扫码状态失败：HTTP {resp.status_code}")
    try:
        body = resp.json()
    except ValueError as err:
        raise CheckinError("查询扫码状态失败：返回非 JSON") from err
    data = body.get("data") if isinstance(body, dict) else None
    if not isinstance(data, dict):
        raise CheckinError(f"查询扫码状态返回异常：{body}")
    status = _as_int(data.get("status"))
    return status if status is not None else -99


def p115_qr_fetch_cookie(client: httpx.Client, uid: str) -> str:
    """扫码确认后调用登录接口换取 Cookie，并拼成 `k=v; k=v` 字符串。"""
    try:
        resp = client.post(P115_QR_RESULT_URL, data={"account": uid}, headers={"user-agent": P115_UA})
    except httpx.HTTPError as err:
        raise CheckinError(f"获取扫码登录结果失败：{err}") from err
    if resp.status_code != 200:
        raise CheckinError(f"获取扫码登录结果失败：HTTP {resp.status_code}")
    try:
        body = resp.json()
    except ValueError as err:
        raise CheckinError("获取扫码登录结果失败：返回非 JSON") from err
    if not isinstance(body, dict):
        raise CheckinError("获取扫码登录结果失败：返回格式异常")
    if body.get("state", True) is False:
        raise CheckinError(f"获取扫码登录结果失败：{body.get('error') or body.get('message') or body}")
    cookie = body.get("cookie")
    if not cookie and isinstance(body.get("data"), dict):
        cookie = body["data"].get("cookie")
    if isinstance(cookie, dict) and cookie:
        return "; ".join(f"{key}={value}" for key, value in cookie.items())
    raise CheckinError("扫码登录结果中没有 Cookie")


def p115_qr_image_url(uid: str) -> str:
    """115 二维码图片地址。"""
    return P115_QR_IMAGE_PREFIX + quote(str(uid), safe="")


# ----------------------------------------------------------------------------
# 调度辅助
# ----------------------------------------------------------------------------


def _standard_weekdays(field: str) -> str:
    """把标准 crontab 的星期字段（0 和 7 为周日）改写为英文缩写，避免 APScheduler 把 0 当作周一。"""
    if field in ("*", "?"):
        return field
    names: List[str] = []
    for item in field.split(","):
        body, _, step_text = item.partition("/")
        if "/" in item and not step_text:
            raise ValueError(f"星期字段缺少步长：{field}")
        if body == "*":
            low, high = 0, 6
        elif "-" in body:
            low, high = body.split("-", 1)
        else:
            low = high = body
        if not (str(low).isdigit() and str(high).isdigit()):
            if item not in names:
                names.append(item)
            continue
        start, end = int(low), int(high)
        if step_text and body != "*" and "-" not in body:
            end = 6
        step = int(step_text) if step_text.isdigit() else (1 if not step_text else 0)
        if step < 1 or not 0 <= start <= end <= 7:
            raise ValueError(f"星期字段无效：{field}")
        for value in range(start, end + 1, step):
            name = ("sun", "mon", "tue", "wed", "thu", "fri", "sat")[value % 7]
            if name not in names:
                names.append(name)
    return ",".join(names)


def _build_cron_trigger(expression: str) -> Any:
    """按标准 crontab 含义（星期 0 和 7 为周日）创建 APScheduler 触发器。"""
    from apscheduler.triggers.cron import CronTrigger

    fields = expression.split()
    if len(fields) != 5:
        raise ValueError(f"需要 5 个字段，实际为 {len(fields)} 个：{expression}")
    fields[4] = _standard_weekdays(fields[4])
    return CronTrigger.from_crontab(" ".join(fields))


class DailyCheckIn(_PluginBase):
    """每日签到插件主类：管理配置、定时与手动签到、115 扫码登录、Cookie 失效状态、详情页和接口。"""

    plugin_name = "每日签到"
    plugin_desc = "每天定时为 re0.me（普通签到 / 赌狗签到，每天只能签一种）与 115 网盘（枫叶签到）签到，失败可按配置自动重试（次数与间隔可调）；结果走 MoviePilot 原生通知，Cookie 失效会提醒，替换 Cookie 保存即恢复，支持详情页扫码更新 115 Cookie。"
    plugin_icon = "https://raw.githubusercontent.com/jxxghp/MoviePilot-Plugins/main/icons/signin.png"
    plugin_version = "1.0.4"
    plugin_label = "签到,115,re0,通知"
    plugin_author = "uaena112"
    author_url = "https://github.com/uaena112"
    plugin_config_prefix = "dailycheckin_"
    plugin_order = 62
    auth_level = 1

    _enabled = False
    _config: Dict[str, Any]
    _run_lock: Optional[threading.Lock] = None
    _log_lock: Optional[threading.Lock] = None
    _qr_lock: Optional[threading.Lock] = None
    _qr_stop_event: Optional[threading.Event] = None
    _qr_thread: Optional[threading.Thread] = None

    def __init__(self) -> None:
        super().__init__()
        self._config = dict(DEFAULT_CONFIG)
        self._log_lock = threading.Lock()
        self._run_lock = threading.Lock()
        self._qr_lock = threading.Lock()

    # ------------------------------------------------------------------
    # 生命周期
    # ------------------------------------------------------------------

    def init_plugin(self, config: Optional[dict] = None) -> None:
        """读取配置并重建运行状态；Cookie 被替换时自动清除失效标记，勾选立即签到时排队执行一次。"""
        self.stop_service()
        self._config = _normalize_config(config)
        self._enabled = self._config["enabled"]
        self._run_lock = threading.Lock()
        self._qr_lock = threading.Lock()
        self._qr_stop_event = None
        self._qr_thread = None

        # Cookie 被替换后立即清除失效标记，下一次签到即用新 Cookie，无需重启
        state = self._load_state()
        changed = False
        re0_cookie = self._config["re0_cookie"]
        if re0_cookie:
            new_hash = cookie_hash(re0_cookie)
            old_hash = str(state.get("re0_cookie_hash") or "")
            if state.get("re0_invalid") and old_hash and old_hash != new_hash:
                state["re0_invalid"] = False
                state["re0_reason"] = ""
                changed = True
                self._log("INFO", "检测到 re0 Cookie 已替换，已清除失效标记")
            if new_hash != old_hash:
                state["re0_cookie_hash"] = new_hash
                changed = True
        p115_cookie = self._config["p115_cookie"]
        if p115_cookie:
            new_hash = cookie_hash(p115_cookie)
            old_hash = str(state.get("p115_cookie_hash") or "")
            if state.get("p115_invalid") and old_hash and old_hash != new_hash:
                state["p115_invalid"] = False
                state["p115_reason"] = ""
                changed = True
                self._log("INFO", "检测到 115 Cookie 已替换，已清除失效标记")
            if new_hash != old_hash:
                state["p115_cookie_hash"] = new_hash
                changed = True
        if changed:
            self._save_state(state)

        if self._config["onlyonce"]:
            self._config["onlyonce"] = False
            self.update_config(self._config)
            if self._enabled:
                self._queue_once()
            else:
                logger.warning("每日签到：插件未启用，已忽略立即签到")

    def get_state(self) -> bool:
        """返回插件是否启用。"""
        return self._enabled

    @staticmethod
    def get_command() -> List[Dict[str, Any]]:
        """不注册远程命令。"""
        return []

    def get_api(self) -> List[Dict[str, Any]]:
        """注册页面按钮与外部查询使用的接口。"""
        return [
            {
                "path": "/run",
                "endpoint": self.api_run,
                "methods": ["POST"],
                "auth": "bear",
                "summary": "立即执行签到",
                "response_model": Response,
            },
            {
                "path": "/refresh",
                "endpoint": self.api_refresh,
                "methods": ["POST"],
                "auth": "bear",
                "summary": "刷新页面状态",
                "response_model": Response,
            },
            {
                "path": "/clear_log",
                "endpoint": self.api_clear_log,
                "methods": ["POST"],
                "auth": "bear",
                "summary": "清空运行日志",
                "response_model": Response,
            },
            {
                "path": "/qr_start",
                "endpoint": self.api_115_qr_start,
                "methods": ["POST"],
                "auth": "bear",
                "summary": "生成 115 扫码登录二维码",
                "response_model": Response,
            },
            {
                "path": "/qr_check",
                "endpoint": self.api_115_qr_check,
                "methods": ["POST"],
                "auth": "bear",
                "summary": "检查 115 扫码状态",
                "response_model": Response,
            },
            {
                "path": "/report",
                "endpoint": self.api_report,
                "methods": ["GET"],
                "auth": "bear",
                "summary": "查询最近一次签到结果",
                "response_model": Response,
            },
        ]

    def get_service(self) -> List[Dict[str, Any]]:
        """插件启用且配置了 cron 时注册定时签到。"""
        if not self._enabled or not self._config.get("cron"):
            return []
        try:
            trigger = _build_cron_trigger(self._config["cron"])
        except Exception as err:  # noqa: BLE001
            logger.error(f"每日签到：cron 表达式无效：{err}")
            return []
        return [{
            "id": f"{self.__class__.__name__}.CheckIn",
            "name": "每日签到",
            "trigger": trigger,
            "func": self.run_checkin,
            "kwargs": {},
        }]

    def get_form(self) -> Tuple[List[dict], Dict[str, Any]]:
        """返回配置页面与默认配置。"""
        return build_form(), dict(DEFAULT_CONFIG)

    def get_page(self) -> List[dict]:
        """返回签到结果 / Cookie 状态 / 115 扫码登录 / 运行日志详情页。"""
        session = self._load_qr_session()
        qr_image_url = ""
        if session and session.get("uid") and session.get("status") in ("waiting", "scanned"):
            qr_image_url = p115_qr_image_url(str(session["uid"]))
        return build_page(
            self.__class__.__name__,
            self._load_result(),
            self._load_state(),
            session,
            self._read_logs(PAGE_LOG_LINES),
            enabled=self._enabled,
            flags={
                "has_re0_cookie": bool(self._config.get("re0_cookie")),
                "has_p115_cookie": bool(self._config.get("p115_cookie")),
                "re0_mode": str(self._config.get("re0_mode") or RE0_MODE_OFF),
                "p115_enabled": bool(self._config.get("p115_enabled")),
                "re0_proxy": bool(self._config.get("re0_proxy")),
            },
            qr_image_url=qr_image_url,
        )

    def stop_service(self) -> None:
        """停止 115 扫码轮询线程并取消尚未执行的一次性签到。"""
        if self._qr_stop_event is not None:
            self._qr_stop_event.set()
        thread = self._qr_thread
        if thread is not None and thread.is_alive() and thread is not threading.current_thread():
            thread.join(timeout=1.0)
        self._qr_thread = None
        try:
            scheduler_sdk.remove_plugin_once_job(self.__class__.__name__, RUN_ONCE_JOB_ID)
        except Exception as err:  # noqa: BLE001 - 调度器未运行时不影响停止
            logger.debug(f"每日签到：取消一次性签到失败：{err}")

    # ------------------------------------------------------------------
    # 接口
    # ------------------------------------------------------------------

    def api_run(self) -> Response:
        """立即执行一次签到（同步返回结果，页面随后自动刷新）。"""
        if not self._enabled:
            return Response(success=False, message="请先启用插件", data={})
        result = self._try_execute("manual")
        if result is None:
            return Response(success=False, message="已有签到任务正在执行，请稍后再试", data={})
        return Response(success=True, message=self._notification_title(result), data=result)

    def api_refresh(self) -> Response:
        """刷新页面状态。"""
        return Response(success=True, message="已刷新", data={})

    def api_clear_log(self) -> Response:
        """清空运行日志文件；与写入日志共用锁，并兼容日志尚未生成/目录不存在的情况。"""
        try:
            with self._log_lock:
                path = self.get_data_path() / LOG_FILE
                path.parent.mkdir(parents=True, exist_ok=True)
                if path.exists():
                    with path.open("w", encoding="utf-8"):
                        pass
                else:
                    path.touch()
            return Response(success=True, message="已清空运行日志", data={})
        except OSError as err:
            return Response(success=False, message=f"清空日志失败：{err}", data={})

    def api_report(self) -> Response:
        """返回最近一次签到结果与 Cookie 状态。"""
        return Response(
            success=True,
            message="",
            data={"result": self._load_result() or {}, "state": self._load_state()},
        )

    def api_115_qr_start(self) -> Response:
        """生成 115 扫码登录二维码，并启动后台线程轮询扫码状态。"""
        self._cancel_qr_thread()
        try:
            client = _make_client(timeout=20.0)
            try:
                token = p115_qr_token(client)
            finally:
                client.close()
        except CheckinError as err:
            self._log("WARN", str(err))
            return Response(success=False, message=str(err), data={})
        now = time.time()
        session = {
            "uid": token["uid"],
            "time": token.get("time"),
            "sign": token.get("sign"),
            "status": "waiting",
            "message": "等待扫码：请用手机 115 App 扫描二维码",
            "created_at": now,
            "updated_at": now,
        }
        with self._qr_lock:
            self._save_qr_session(session)
        self._start_qr_thread(session)
        self._log("INFO", "已生成 115 扫码登录二维码，等待手机扫码确认")
        return Response(success=True, message="二维码已生成，请用 115 App 扫码并在手机上确认", data={})

    def api_115_qr_check(self) -> Response:
        """手动检查一次 115 扫码状态（已确认时立即换取并保存 Cookie）。"""
        self._qr_step()
        session = self._load_qr_session() or {}
        return Response(
            success=True,
            message=str(session.get("message") or "已刷新扫码状态"),
            data={"status": session.get("status")},
        )

    # ------------------------------------------------------------------
    # 签到执行
    # ------------------------------------------------------------------

    def run_checkin(self) -> None:
        """定时任务入口：执行一次全部启用的签到。"""
        self._try_execute("cron")

    def _try_execute(self, trigger: str) -> Optional[Dict[str, Any]]:
        """串行执行一次签到；已有任务在执行时返回 None。"""
        lock = self._run_lock
        if lock is None or not lock.acquire(blocking=False):
            return None
        try:
            return self._execute(trigger)
        finally:
            lock.release()

    def _execute(self, trigger: str) -> Dict[str, Any]:
        """按配置依次执行 re0 签到（普通或赌狗）与 115 枫叶签到（失败按 retry_times 自动重试），保存结果并发送通知。"""
        started = time.time()
        cfg = self._config
        items: List[dict] = []

        re0_mode = cfg.get("re0_mode") or RE0_MODE_OFF
        if re0_mode in (RE0_MODE_NORMAL, RE0_MODE_GAMBLER):
            items.extend(self._run_re0(re0_mode == RE0_MODE_GAMBLER))

        if cfg.get("p115_enabled"):
            items.append(self._run_p115())

        duration = round(time.time() - started, 1)
        result: Dict[str, Any] = {
            "finished_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "duration_seconds": duration,
            "trigger": trigger,
            "items": items,
        }
        self._update_cookie_state(items)
        self._save_result(result)

        summary = self._summary_text(result)
        for item in items:
            level = "ERROR" if item["status"] == STATUS_ERROR else (
                "WARN" if item["status"] == STATUS_INVALID else "INFO"
            )
            self._log(level, f"{item['label']}：{item['message']}")
        if not items:
            self._log("WARN", "没有启用任何签到任务（re0 签到类型为关闭且未启用 115 枫叶签到）")
        else:
            self._log("INFO", f"本次签到完成，耗时 {duration} 秒")

        if cfg.get("notify"):
            self._notify(self._notification_title(result), self._notification_text(result, summary))
        return result

    def _run_re0(self, gambler: bool) -> List[dict]:
        """执行一次 re0.me 签到（赌狗或普通，当天站点只允许签一种）；失败时按配置自动重试。"""
        cfg = self._config
        cookie = normalize_cookie(cfg.get("re0_cookie"))
        ua = cfg.get("re0_ua") or RE0_DEFAULT_UA
        task = "gambler" if gambler else "normal"
        label = "re0 赌狗签到" if gambler else "re0 普通签到"
        attempts = 1 + int(cfg.get("retry_times") or 0)
        delay = int(cfg.get("retry_delay") or RETRY_DELAY_SECONDS)

        def one(result: Dict[str, Any]) -> List[dict]:
            return [self._item("re0", task, label, result)]

        if not cookie:
            return one(_result(STATUS_ERROR, "未配置 re0 Cookie，请在插件设置中填写", kind="no_cookie"))

        result: Dict[str, Any] = _result(STATUS_ERROR, "未执行签到")
        for attempt in range(1, attempts + 1):
            client = _make_client(proxy=cfg.get("re0_proxy") or "", timeout=30.0)
            try:
                # Cookie 罐作为唯一来源：写入用户 Cookie（丢弃旧的 hdh_sa_token），
                # 首页 GET 新签发的安全验证 token 会被自动带进随后的签到 POST
                _re0_seed_cookie_jar(client, cookie)
                # 每轮都重新探测 action（禁用缓存 + 时间戳）：站点更新部署后旧 ID 会被 409 拒绝，重试时自动拿新的
                action_id, error = re0_discover_action(client, "", ua)
                if error is not None:
                    result = error
                else:
                    use_action = action_id or RE0_DEFAULT_ACTION
                    if attempt == 1:
                        if action_id:
                            self._log("INFO", f"re0.me 签到接口已探测（next-action={action_id[:8]}…）")
                        else:
                            self._log(
                                "WARN",
                                "未能从 re0.me 页面探测到 action ID，回退内置默认值（若站点已更新会返回 409 action_token_invalid）",
                            )
                    names = _re0_cookie_names(client)
                    if _re0_sa_token_ready(client):
                        if attempt == 1:
                            self._log("INFO", f"re0.me 安全验证 token 已获取（Cookie：{', '.join(names)}）")
                    else:
                        self._log(
                            "WARN",
                            "re0.me 首页未下发安全验证 Cookie（hdh_sa_token），签到很可能被拒："
                            "请确认代理出口 IP 与抓 Cookie 时一致、User-Agent 与浏览器相同",
                        )
                    result = re0_checkin(
                        client, _merge_cookie_header("", client), ua, use_action, gambler=gambler
                    )
            finally:
                client.close()
            if result.get("status") != STATUS_ERROR:
                return one(result)
            if attempt < attempts:
                if result.get("kind") == "stale_action":
                    # 安全验证类失败重试无意义地干等，直接重新拿 token 再来一次
                    self._log(
                        "WARN",
                        f"{label}第 {attempt} 次失败：{result.get('message') or '未知错误'}；"
                        f"立即重新获取安全验证后重试（{attempt + 1}/{attempts}）",
                    )
                else:
                    self._log(
                        "WARN",
                        f"{label}第 {attempt} 次失败：{result.get('message') or '未知错误'}；"
                        f"{delay} 秒后自动重试（{attempt + 1}/{attempts}）",
                    )
                    time.sleep(delay)
        if result.get("kind") == "stale_action":
            result = _result(
                STATUS_ERROR,
                f"{result.get('message') or '安全验证未通过'}；已重新获取安全验证 token 仍被拒，"
                "请确认代理出口 IP 与抓 Cookie 时一致（cf_clearance 绑定出口 IP + User-Agent），"
                "或在浏览器重新登录 re0.me 后整份复制 Cookie 替换",
                kind="stale_action",
            )
        return one(result)

    def _run_p115(self) -> dict:
        """执行 115 网盘枫叶签到；失败时按配置自动重试。"""
        cfg = self._config
        cookie = normalize_cookie(cfg.get("p115_cookie"))
        label = "115 枫叶签到"
        attempts = 1 + int(cfg.get("retry_times") or 0)
        delay = int(cfg.get("retry_delay") or RETRY_DELAY_SECONDS)
        client = _make_client(timeout=20.0)
        try:
            result: Dict[str, Any] = _result(STATUS_ERROR, "未执行签到")
            for attempt in range(1, attempts + 1):
                result = p115_checkin(client, cookie)
                if result.get("status") != STATUS_ERROR:
                    break
                if attempt < attempts:
                    self._log(
                        "WARN",
                        f"{label}第 {attempt} 次失败：{result.get('message') or '未知错误'}；"
                        f"{delay} 秒后自动重试（{attempt + 1}/{attempts}）",
                    )
                    time.sleep(delay)
        finally:
            client.close()
        return self._item("p115", "sign", label, result)

    @staticmethod
    def _item(site: str, task: str, label: str, result: Dict[str, Any]) -> dict:
        """把单个签到结果转为页面 / 结果文件中的明细项。"""
        return {
            "site": site,
            "task": task,
            "label": label,
            "status": str(result.get("status") or STATUS_ERROR),
            "message": str(result.get("message") or ""),
            "at": datetime.now().strftime("%H:%M:%S"),
        }

    def _update_cookie_state(self, items: List[dict]) -> None:
        """根据本次签到结果更新两个站点的 Cookie 失效标记。"""
        state = self._load_state()
        changed = False
        re0 = [it for it in items if it.get("site") == "re0"]
        if re0:
            invalid = [it for it in re0 if it["status"] == STATUS_INVALID]
            ok = [it for it in re0 if it["status"] in STATUS_OK_SET]
            if invalid:
                reason = invalid[0]["message"]
                if state.get("re0_invalid") is not True or state.get("re0_reason") != reason:
                    state["re0_invalid"] = True
                    state["re0_reason"] = reason
                    changed = True
            elif ok and state.get("re0_invalid"):
                state["re0_invalid"] = False
                state["re0_reason"] = ""
                changed = True
        p115 = [it for it in items if it.get("site") == "p115"]
        if p115:
            item = p115[0]
            if item["status"] == STATUS_INVALID:
                if state.get("p115_invalid") is not True or state.get("p115_reason") != item["message"]:
                    state["p115_invalid"] = True
                    state["p115_reason"] = item["message"]
                    changed = True
            elif item["status"] in STATUS_OK_SET and state.get("p115_invalid"):
                state["p115_invalid"] = False
                state["p115_reason"] = ""
                changed = True
        if changed:
            self._save_state(state)

    def _notification_title(self, result: Dict[str, Any]) -> str:
        """生成签到汇总标题。"""
        items = result.get("items") or []
        if not items:
            return "每日签到：未启用任何任务"
        if any(it.get("status") == STATUS_INVALID for it in items):
            return "每日签到：Cookie 已失效"
        if any(it.get("status") == STATUS_ERROR for it in items):
            return "每日签到：部分任务失败"
        return "每日签到"

    def _notification_text(self, result: Dict[str, Any], summary: str) -> str:
        """生成签到汇总正文（Cookie 失效时附带修复方式）。"""
        lines = ["【" + str(result.get("finished_at") or "") + "】", summary]
        for item in result.get("items") or []:
            if item.get("status") != STATUS_INVALID:
                continue
            if item.get("site") == "re0":
                lines.append(
                    "re0.me Cookie 已失效：请重新从浏览器导出 Cookie（与代理出口 IP 一致、包含 cf_clearance），"
                    "在插件「设置」中替换「re0 Cookie」并保存，保存即恢复，无需重启。"
                )
                break
        for item in result.get("items") or []:
            if item.get("status") != STATUS_INVALID:
                continue
            if item.get("site") == "p115":
                lines.append(
                    "115 Cookie 已失效：打开插件详情页点「115 扫码登录」用手机 115 App 扫码并确认，"
                    "或在「设置」中替换「115 Cookie」并保存。"
                )
                break
        return "\n".join(lines)

    def _summary_text(self, result: Dict[str, Any]) -> str:
        """签到结果摘要（一行一个任务）。"""
        items = result.get("items") or []
        if not items:
            return "未启用任何签到任务（re0 签到类型为关闭且未启用 115 枫叶签到）"
        return "\n".join(f"{it['label']}：{it['message']}" for it in items)

    def _notify(self, title: str, text: str) -> None:
        """通过 MoviePilot 原生通知渠道发送消息，失败不影响签到结果。"""
        try:
            self.post_message(title=title, text=text)
        except Exception as err:  # noqa: BLE001 - 通知失败不影响签到结果
            logger.warning(f"每日签到：发送通知失败：{err}")

    def _queue_once(self) -> bool:
        """把立即签到交给宿主调度器执行一次。"""
        queued = scheduler_sdk.add_plugin_once_job(
            self.__class__.__name__, RUN_ONCE_JOB_ID, self.run_checkin, "每日签到", delay_seconds=2
        )
        if not queued:
            logger.warning("每日签到：调度器未运行，无法加入立即签到任务")
        return bool(queued)

    # ------------------------------------------------------------------
    # 115 扫码登录
    # ------------------------------------------------------------------

    def _cancel_qr_thread(self) -> None:
        """停止正在运行的扫码轮询线程。"""
        event = self._qr_stop_event
        if event is not None:
            event.set()
        thread = self._qr_thread
        if thread is not None and thread.is_alive() and thread is not threading.current_thread():
            thread.join(timeout=1.0)
        self._qr_thread = None
        self._qr_stop_event = None

    def _start_qr_thread(self, session: Dict[str, Any]) -> None:
        """启动 115 扫码后台轮询线程（最多 P115_QR_MAX_SECONDS 秒）。"""
        stop_event = threading.Event()
        self._qr_stop_event = stop_event
        thread = threading.Thread(
            target=self._qr_poll_loop,
            args=(dict(session), stop_event),
            daemon=True,
            name="dailycheckin-115-qr",
        )
        self._qr_thread = thread
        thread.start()

    def _qr_poll_loop(self, session: Dict[str, Any], stop_event: threading.Event) -> None:
        """后台轮询 115 扫码状态，确认后自动写入 Cookie；超时则标记二维码过期。"""
        deadline = time.time() + P115_QR_MAX_SECONDS
        uid = session.get("uid")
        while not stop_event.is_set() and time.time() < deadline:
            try:
                if self._qr_step():
                    return
            except Exception as err:  # noqa: BLE001 - 后台线程不因异常退出
                logger.warning(f"每日签到：115 扫码轮询异常：{err}")
            stop_event.wait(P115_QR_POLL_SECONDS)
        if stop_event.is_set():
            return
        with self._qr_lock:
            current = self._load_qr_session()
            if current and current.get("uid") == uid and current.get("status") in ("waiting", "scanned"):
                current.update({
                    "status": "expired",
                    "message": "二维码已超时，请重新获取",
                    "updated_at": time.time(),
                })
                self._save_qr_session(current)

    def _qr_step(self) -> bool:
        """推进一次 115 扫码状态；返回 True 表示会话已结束（成功 / 过期 / 取消 / 异常）。"""
        lock = self._qr_lock
        if lock is None:
            return True
        with lock:
            session = self._load_qr_session()
            if not session or not session.get("uid"):
                return True
            if session.get("status") not in ("waiting", "scanned"):
                return True
            if time.time() - float(session.get("created_at") or 0) > P115_QR_MAX_SECONDS:
                session.update({
                    "status": "expired",
                    "message": "二维码已超时，请重新获取",
                    "updated_at": time.time(),
                })
                self._save_qr_session(session)
                return True
            client = _make_client(timeout=15.0)
            try:
                status = p115_qr_status(client, session)
                if status == 2:
                    cookie = p115_qr_fetch_cookie(client, str(session["uid"]))
                    self._apply_p115_cookie(cookie)
                    session.update({
                        "status": "success",
                        "message": f"扫码登录成功，115 Cookie 已更新（UID {p115_user_id(cookie) or '未知'}）",
                        "updated_at": time.time(),
                    })
                    self._save_qr_session(session)
                    return True
                if status == 1:
                    if session.get("status") != "scanned":
                        session.update({
                            "status": "scanned",
                            "message": "已扫码，请在手机上确认登录",
                            "updated_at": time.time(),
                        })
                        self._save_qr_session(session)
                    return False
                if status == 0:
                    return False
                if status == -1:
                    session.update({
                        "status": "expired",
                        "message": "二维码已过期，请重新获取",
                        "updated_at": time.time(),
                    })
                    self._save_qr_session(session)
                    return True
                if status == -2:
                    session.update({
                        "status": "canceled",
                        "message": "已在手机上取消登录",
                        "updated_at": time.time(),
                    })
                    self._save_qr_session(session)
                    return True
                session.update({
                    "status": "error",
                    "message": f"扫码状态异常（{status}），请重新获取二维码",
                    "updated_at": time.time(),
                })
                self._save_qr_session(session)
                return True
            except CheckinError as err:
                # 网络 / 临时错误：保留会话，等待下一轮或用户手动刷新重试
                session.update({"message": f"查询扫码状态失败，重试中：{err}", "updated_at": time.time()})
                self._save_qr_session(session)
                return False
            finally:
                client.close()

    def _apply_p115_cookie(self, cookie: str) -> None:
        """把扫码得到的安卓端 Cookie 写入插件配置并清除失效标记。"""
        cookie = normalize_cookie(cookie)
        self._config["p115_cookie"] = cookie
        self.update_config(self._config)
        state = self._load_state()
        state["p115_invalid"] = False
        state["p115_reason"] = ""
        state["p115_cookie_hash"] = cookie_hash(cookie)
        self._save_state(state)
        uid = p115_user_id(cookie) or "未知"
        self._log("INFO", f"115 Cookie 已通过扫码更新（UID {uid}），后续签到现在使用新 Cookie")
        if self._config.get("notify"):
            self._notify(
                "每日签到：115 Cookie 已更新",
                f"已通过手机扫码更新 115 网盘 Cookie（UID {uid}），之后的 115 枫叶签到会自动使用新 Cookie。",
            )

    # ------------------------------------------------------------------
    # 文件读写
    # ------------------------------------------------------------------

    def _result_path(self):
        """最近一次签到结果的保存路径。"""
        return self.get_data_path() / RESULT_FILE

    def _state_path(self):
        """Cookie 失效状态与摘要的保存路径。"""
        return self.get_data_path() / STATE_FILE

    def _qr_path(self):
        """115 扫码会话的保存路径。"""
        return self.get_data_path() / QR_FILE

    def _save_json(self, path, data: dict) -> None:
        """先写临时文件再替换，避免读取到写了一半的内容。"""
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
            tmp.replace(path)
        except OSError as err:
            logger.warning(f"每日签到：写入 {path.name} 失败：{err}")

    def _load_json(self, path) -> Optional[dict]:
        """读取 JSON 文件，文件不存在或损坏时返回 None。"""
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else None
        except FileNotFoundError:
            return None
        except (OSError, ValueError) as err:
            logger.warning(f"每日签到：{path.name} 无法解析：{err}")
            return None

    def _save_result(self, result: dict) -> None:
        """保存最近一次签到结果。"""
        self._save_json(self._result_path(), result)

    def _load_result(self) -> Optional[dict]:
        """读取最近一次签到结果。"""
        return self._load_json(self._result_path())

    def _save_state(self, state: dict) -> None:
        """保存 Cookie 失效状态。"""
        self._save_json(self._state_path(), state)

    def _load_state(self) -> dict:
        """读取 Cookie 失效状态；文件不存在时返回空字典。"""
        return self._load_json(self._state_path()) or {}

    def _save_qr_session(self, session: dict) -> None:
        """保存 115 扫码会话。"""
        self._save_json(self._qr_path(), session)

    def _load_qr_session(self) -> Optional[dict]:
        """读取 115 扫码会话。"""
        return self._load_json(self._qr_path())

    def _log(self, level: str, message: str) -> None:
        """写入宿主日志与插件运行日志文件（页面展示后者）。"""
        line = f"[{datetime.now().strftime('%m-%d %H:%M:%S')}] {level} {message}"
        try:
            if level == "ERROR":
                logger.error(f"每日签到：{message}")
            elif level == "WARN":
                logger.warning(f"每日签到：{message}")
            else:
                logger.info(f"每日签到：{message}")
        except Exception:  # noqa: BLE001
            pass
        try:
            with self._log_lock:
                path = self.get_data_path() / LOG_FILE
                path.parent.mkdir(parents=True, exist_ok=True)
                with path.open("a", encoding="utf-8") as fh:
                    fh.write(line + "\n")
                # 体积超过阈值时才裁剪，避免每条日志都整文件读回内存
                if path.stat().st_size > 64 * 1024:
                    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
                    if len(lines) > MAX_LOG_LINES:
                        path.write_text("\n".join(lines[-MAX_LOG_LINES:]) + "\n", encoding="utf-8")
        except OSError:
            pass

    def _read_logs(self, limit: int) -> List[str]:
        """读取最近若干条运行日志（按时间正序返回）。"""
        try:
            path = self.get_data_path() / LOG_FILE
            if not path.exists():
                return []
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
            return [line for line in lines if line.strip()][-limit:]
        except OSError:
            return []
