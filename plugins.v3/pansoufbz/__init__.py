"""盘搜订阅入库：按 MoviePilot 订阅定时调用盘搜（PanSou）搜索 115 资源，推送到 FBZ 做免转存分享入库，并在分享失效后自动重搜换链接。

插件只做三件事：
1. 读 MoviePilot 原生订阅，拼关键词去盘搜（PanSou）搜索 115 网盘分享；
2. 把挑选出的分享链接交给 FBZ（videohack.shop）的 115 免转存接口 preview/import 入库；
3. 定时巡检 FBZ 挂载列表，发现分享失效就重新搜索并调用 FBZ 原生替换接口原地换新链接。

不下载、不改媒体文件、不依赖 Playwright。
"""

from __future__ import annotations

import json
import re
import threading
import time
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import parse_qsl, quote, urlencode, urlparse, urlunparse

from app.schemas import Response
from app.sdk import queries
from app.sdk import scheduler as scheduler_sdk
from app.sdk.logging import logger
from app.sdk.plugin import _PluginBase

from .page import build_form, build_page

PLUGIN_VERSION = "1.2.0"

STATE_FILE = "state.json"
RESULT_FILE = "result.json"
MANUAL_FILE = "manual.json"
LOG_FILE = "history.log"
MAX_LOG_LINES = 400
PAGE_LOG_LINES = 120
MAX_MANUAL_ITEMS = 100

SYNC_JOB_ID = "sync"
CHECK_JOB_ID = "check"
MANUAL_JOB_ID = "manual"

# 盘搜没有官方公共实例，留空时回落到这个社区实例；建议自建后填自己的地址
DEFAULT_PANSOU_URL = "https://so.252035.xyz"
SUBSCRIPTION_PAGE_SIZE = 200
MAX_SUBSCRIPTION_PAGES = 50

# 115 分享链接的分享码形如 https://115cdn.com/s/swl7kv63zm6?password=RB4K
SHARE_CODE_RE = re.compile(r"/(?:s|share)/([A-Za-z0-9_-]{4,})")
YEAR_RE = re.compile(r"(19|20)\d{2}")
MOUNT_TMDB_RE = re.compile(r"\[tmdbid=(\d+)\]", re.I)
RESOLUTION_RE = re.compile(r"(2160p|1080p|720p|480p|4k|8k)", re.I)
EXPIRED_STATUS = {"expired", "invalid", "failed", "error", "missing", "dead"}

DEFAULT_CONFIG: Dict[str, Any] = {
    "enabled": False,
    "notify": True,
    "onlyonce": False,
    # 定时：搜索入库 / 失效巡检
    "cron_search": "0 */6 * * *",
    "cron_check": "*/10 * * * *",
    # 盘搜
    "pansou_url": "",
    "pansou_proxy": "",
    "pansou_token": "",
    "pansou_channels": [],
    "pansou_plugins": [],
    "pansou_timeout": 20,
    "max_candidates": 3,
    "max_items": 20,
    # 手动搜索：保留兼容旧配置，新入口在侧栏「盘搜搜索」页
    "manual_keyword": "",
    # 搜索来源：pansou=盘搜 115 分享（可复制链接）；fbz=FBZ 资源源（HDHive 缺集补缺/订阅转存）
    "search_source": "pansou",
    "auto_delivery": "share",
    "fbz_source_provider": "",
    "fbz_account": "",
    "fbz_library_id": "",
    "fbz_target_dir_id": "0",
    # 115 网盘原生转存（手动推送时使用）
    "cloud115_cookie": "",
    "cloud115_target_cid": "0",
    # FBZ
    "fbz_url": "",
    "fbz_token": "",
    "fbz_library_type": "mixed",
    "fbz_nfo_source": "cloud",
    "fbz_import_policy": "keep_best",
    "fbz_is_adult": False,
    "fbz_auto_probe": True,
    # 匹配
    "match_strict": True,
    "include_season": True,
    "use_sub_rule": True,
    "min_score": 4,
    "replace_expired": True,
}

LIBRARY_TYPES = ["mixed", "movie", "tv"]
NFO_SOURCES = ["cloud", "local", "none"]
IMPORT_POLICIES = ["keep_best", "skip_duplicate", "overwrite"]


# ----------------------------------------------------------------------
# 小工具
# ----------------------------------------------------------------------


def _split_endpoints(value: str) -> List[str]:
    """把配置里的多个盘搜地址拆开：支持逗号、分号、空白与换行分隔。"""
    parts = re.split(r"[,;，；\s]+", str(value or "").strip())
    out: List[str] = []
    for part in parts:
        part = part.strip().rstrip("/")
        if not part:
            continue
        if not re.match(r"^https?://", part, re.I):
            part = "http://" + part
        if part not in out:
            out.append(part)
    return out


def _plain(value: Any) -> str:
    """取枚举值或对象的字符串形式。"""
    return str(getattr(value, "value", value) or "").strip()


def _parse_int(value: Any) -> Optional[int]:
    """尽量把输入转成整数，失败返回 None。"""
    if isinstance(value, bool) or value is None:
        return None
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        try:
            return int(float(str(value).strip()))
        except (TypeError, ValueError):
            return None


def _to_str_list(value: Any) -> List[str]:
    """把配置项规范为字符串列表。"""
    if not value:
        return []
    if isinstance(value, str):
        value = [part.strip() for part in value.replace("，", ",").split(",")]
    if isinstance(value, (list, tuple, set)):
        return [str(item).strip() for item in value if str(item).strip()]
    return []


def _normalize_config(config: Optional[dict]) -> Dict[str, Any]:
    """合并默认配置并做类型归一。"""
    cfg = dict(DEFAULT_CONFIG)
    if isinstance(config, dict):
        for key in cfg:
            if key in config:
                cfg[key] = config[key]
    for key in (
        "enabled", "notify", "onlyonce", "fbz_is_adult", "fbz_auto_probe",
        "match_strict", "include_season", "use_sub_rule", "replace_expired",
    ):
        cfg[key] = bool(cfg.get(key))
    for key in ("pansou_timeout", "max_candidates", "max_items", "min_score"):
        number = _parse_int(cfg.get(key))
        cfg[key] = number if number is not None else DEFAULT_CONFIG[key]
    cfg["pansou_timeout"] = max(5, min(120, cfg["pansou_timeout"]))
    cfg["max_candidates"] = max(1, min(10, cfg["max_candidates"]))
    cfg["max_items"] = max(1, min(200, cfg["max_items"]))
    cfg["pansou_channels"] = _to_str_list(cfg.get("pansou_channels"))
    cfg["pansou_plugins"] = _to_str_list(cfg.get("pansou_plugins"))
    cfg["manual_keyword"] = str(cfg.get("manual_keyword") or "").strip()
    cfg["search_source"] = str(cfg.get("search_source") or "pansou").strip().lower()
    if cfg["search_source"] not in ("pansou", "fbz"):
        cfg["search_source"] = "pansou"
    cfg["auto_delivery"] = str(cfg.get("auto_delivery") or "share").strip().lower()
    if cfg["auto_delivery"] not in ("share", "transfer"):
        cfg["auto_delivery"] = "share"
    cfg["fbz_source_provider"] = str(cfg.get("fbz_source_provider") or "").strip()
    cfg["fbz_account"] = str(cfg.get("fbz_account") or "").strip()
    cfg["fbz_library_id"] = str(cfg.get("fbz_library_id") or "").strip()
    cfg["fbz_target_dir_id"] = str(cfg.get("fbz_target_dir_id") or "").strip() or "0"
    cfg["pansou_url"] = str(cfg.get("pansou_url") or "").strip()
    cfg["pansou_proxy"] = str(cfg.get("pansou_proxy") or "").strip()
    cfg["fbz_url"] = str(cfg.get("fbz_url") or "").strip().rstrip("/")
    cfg["pansou_token"] = str(cfg.get("pansou_token") or "").strip()
    cfg["fbz_token"] = str(cfg.get("fbz_token") or "").strip()
    cfg["cloud115_cookie"] = str(cfg.get("cloud115_cookie") or "").strip()
    cfg["cloud115_target_cid"] = str(cfg.get("cloud115_target_cid") or "").strip() or "0"
    if cfg.get("fbz_library_type") not in LIBRARY_TYPES:
        cfg["fbz_library_type"] = "mixed"
    if cfg.get("fbz_nfo_source") not in NFO_SOURCES:
        cfg["fbz_nfo_source"] = "cloud"
    if cfg.get("fbz_import_policy") not in IMPORT_POLICIES:
        cfg["fbz_import_policy"] = "keep_best"
    return cfg


def _now_text() -> str:
    """当前时间文本。"""
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _normalize_text(text: str) -> str:
    """去掉空白、标点和全角符号，便于标题比对。"""
    raw = str(text or "").lower()
    return re.sub(r"[\s·・,，.。:：;；!！?？'\"“”‘’()（）\[\]【】《》<>/\\|+_\-—~]+", "", raw)


def _compact_title(text: str) -> str:
    """去掉季集标记和年份后再比对，避免标题里带 S01 造成误判。"""
    raw = _normalize_text(text)
    raw = re.sub(r"s\d{1,2}(e\d{1,2})?", "", raw)
    raw = re.sub(r"(19|20)\d{2}", "", raw)
    raw = re.sub(r"第[0-9一二三四五六七八九十]+季", "", raw)
    return raw


def _season_markers(season: int) -> List[str]:
    """某季在资源标题里的常见写法。"""
    chinese = "零一二三四五六七八九十"
    cn = chinese[season] if 0 <= season < len(chinese) else str(season)
    return [
        f"s{season:02d}", f"s{season}", f"第{season}季", f"第{cn}季", f"{season}季",
    ]


def _tmdb_meta(item: dict) -> Optional[dict]:
    """直接用宿主 TMDB 取权威标题与年份；取不到返回 None，匹配退回订阅自身信息。"""
    if str(item.get("media_source") or "tmdb") != "tmdb":
        return None
    media_id = str(item.get("media_id") or "").strip()
    if not media_id.isdigit():
        return None
    try:
        from app.modules.themoviedb.tmdbapi import TmdbApi
        from app.schemas.types import MediaType

        mtype = MediaType.TV if item.get("type") == "电视剧" else (
            MediaType.MOVIE if item.get("type") == "电影" else None
        )
        info = TmdbApi().get_info(mtype, int(media_id))
    except Exception as err:  # noqa: BLE001 - TMDB 不可用不影响入库
        logger.warning(f"盘搜订阅入库：TMDB 查询 {media_id} 失败：{err}")
        return None
    if not info:
        return None
    date = str(info.get("release_date") or info.get("first_air_date") or "")
    year = date[:4] if len(date) >= 4 and date[:4].isdigit() else ""
    names = {
        str(name).strip()
        for name in [info.get("title"), info.get("name")] + list(info.get("names") or [])
        if str(name or "").strip()
    }
    if not names:
        return None
    kind = getattr(info.get("media_type"), "value", info.get("media_type"))
    return {
        "names": names,
        "year": year or str(item.get("year") or "").strip(),
        "type": str(kind or ""),
    }


def _share_code_from_url(url: str) -> str:
    """从 115 分享链接里取分享码。"""
    match = SHARE_CODE_RE.search(url or "")
    return match.group(1) if match else ""


def _with_password(url: str, password: str) -> str:
    """把提取码拼到链接上（FBZ 需要 ?password=xxxx 的形式）。"""
    url = str(url or "").strip()
    if not url or not password:
        return url
    parsed = urlparse(url)
    query = dict(parse_qsl(parsed.query, keep_blank_values=True))
    if query.get("password"):
        return url
    query["password"] = password
    return urlunparse(parsed._replace(query=urlencode(query)))


def _normalize_link(url: str, password: str = "") -> str:
    """规范化 115 分享链接：补协议、统一域名、附加提取码。"""
    link = str(url or "").strip()
    if not link:
        return ""
    if link.startswith("//"):
        link = "https:" + link
    elif not re.match(r"^https?://", link, re.I):
        link = "https://" + link.lstrip("/")
    link = link.replace("http://", "https://", 1) if link.startswith("http://115") else link
    return _with_password(link, password)


def _is_expired(item: dict, now_ts: float) -> bool:
    """判断 FBZ 挂载项是否已失效：状态异常、已过期，或带 lastError（分享失效/取消都写在这里）。"""
    status = str(item.get("status") or "").lower()
    if status in EXPIRED_STATUS or "expire" in status or "invalid" in status:
        return True
    expired_at = item.get("expiredAt")
    if isinstance(expired_at, (int, float)) and expired_at > 0:
        stamp = float(expired_at)
        if stamp > 1e11:  # 毫秒
            stamp /= 1000.0
        if stamp < now_ts:
            return True
    if item.get("lastError"):
        return True
    return False


def _parse_display_path(text: str) -> Tuple[str, str, str]:
    """从 FBZ 挂载的 displayPath 解析出 (tmdbid, 年份, 标题)。

    形如：115分享://swl7ckn36jl (不为人知的故事 (2026) [tmdbid=292044])
    """
    raw = str(text or "")
    tmdbid = ""
    matched = MOUNT_TMDB_RE.search(raw)
    if matched:
        tmdbid = matched.group(1)
    title = MOUNT_TMDB_RE.sub("", raw)
    title = re.sub(r"^115分享://[A-Za-z0-9_-]+", "", title).strip()
    if title.startswith("(") and title.endswith(")"):
        title = title[1:-1].strip()
    year = ""
    year_hit = re.search(r"\((\d{4})\)", title)
    if year_hit:
        year = year_hit.group(1)
        title = re.sub(r"\(\d{4}\)", "", title).strip()
    return tmdbid, year, title


def _clean_mount_title(title: str) -> str:
    """从挂载展示名里剥掉扩展名、集数和画质标记，得到片名。"""
    text = str(title or "")
    text = re.sub(r"\.(mp4|mkv|ts|avi|rmvb|mov|flv|iso|m2ts)$", "", text, flags=re.I)
    text = re.sub(r"[.．]?[Ss]\d{1,2}[Ee]\d{1,4}.*$", "", text)
    text = re.sub(r"[.．]?第\d+[集话期].*$", "", text)
    text = re.sub(
        r"[.．]?(2160p|1080p|720p|480p|4k|8k|web-?dl|webrip|bluray|h\.?26[45]|aac|dts).*$",
        "", text, flags=re.I,
    )
    return text.strip(" .-_·")


def _match_sub_by_title(subs: List[dict], title: str, year: str) -> Optional[dict]:
    """按片名兜底反查订阅，解决豆瓣源 media_id 不是 tmdbid、或挂载名带集数的情况。"""
    flat = _compact_title(_clean_mount_title(title))
    if not flat:
        return None
    for sub in subs:
        sub_flat = _compact_title(str(sub.get("name") or ""))
        if not sub_flat:
            continue
        if not (flat == sub_flat or flat.startswith(sub_flat) or sub_flat.startswith(flat)):
            continue
        sub_year = str(sub.get("year") or "").strip()
        if year and sub_year and sub_year != year:
            continue
        return sub
    return None


def _virtual_subscription(entry: dict) -> Optional[dict]:
    """未纳管挂载失效时，用 displayPath 里的信息凑一个临时条目去重搜。"""
    tmdbid, year, title = _parse_display_path(entry.get("displayPath") or "")
    name = _clean_mount_title(title)
    if not name:
        return None
    return {
        "name": name,
        "year": year,
        "type": "",
        "media_source": "tmdb" if tmdbid else "",
        "media_id": tmdbid,
        "season": None,
        "exact_title": not tmdbid,
    }


def _mount_title(entry: dict) -> Tuple[str, str]:
    """挂载项的展示名与失效原因，用于日志和明细。"""
    _, _, title = _parse_display_path(entry.get("displayPath") or "")
    if not title:
        title = str(entry.get("shareCode") or "")
    detail = str(entry.get("lastError") or entry.get("status") or "")
    return title, detail


def _build_cron_trigger(expression: str) -> Any:
    """按标准 crontab 创建 APScheduler 触发器。"""
    from apscheduler.triggers.cron import CronTrigger

    fields = expression.split()
    if len(fields) != 5:
        raise ValueError(f"需要 5 个字段，实际为 {len(fields)} 个：{expression}")
    weekday = fields[4].replace("7", "0") if fields[4].isdigit() else fields[4]
    fields[4] = weekday
    return CronTrigger.from_crontab(" ".join(fields))


# ----------------------------------------------------------------------
# 外部客户端
# ----------------------------------------------------------------------


class _HttpError(RuntimeError):
    """外部接口错误。"""


def _looks_like_html(resp: Any) -> bool:
    """响应体像 HTML 页面，说明命中了网关/拦截页而不是接口。"""
    content_type = str(resp.headers.get("Content-Type") or "").lower()
    if "html" in content_type:
        return True
    head = (resp.text or "").lstrip()[:1]
    return head == "<"


def _request_json(
    method: str,
    url: str,
    timeout: int = 20,
    headers: Optional[dict] = None,
    payload: Optional[dict] = None,
    proxy: str = "",
) -> Any:
    """发一个 JSON 请求并返回解析结果；被网关拦截时给出可直接照做的提示。"""
    import requests

    proxies = {"http": proxy, "https": proxy} if proxy else None
    try:
        resp = requests.request(
            method.upper(), url, timeout=timeout, headers=headers or {}, json=payload,
            proxies=proxies,
        )
    except Exception as err:  # noqa: BLE001 - 网络异常统一转成可读错误
        raise _HttpError(f"{url} 请求失败：{err}") from err
    if resp.status_code >= 400 or _looks_like_html(resp):
        if _looks_like_html(resp):
            raise _HttpError(
                f"{url} 被网关拦截（HTTP {resp.status_code}，返回的是 HTML 提示页）："
                "公开实例在部分运营商/内网会被拦，请改成自建盘搜地址，或在「盘搜代理」填本地代理"
            )
        text = (resp.text or "")[:200]
        raise _HttpError(f"{url} 返回 HTTP {resp.status_code}：{text}")
    if not resp.content:
        return {}
    try:
        return resp.json()
    except ValueError as err:
        raise _HttpError(f"{url} 返回内容不是 JSON：{(resp.text or '')[:200]}") from err


class PanSouClient:
    """盘搜（PanSou）客户端：支持多个地址与可选代理，按顺序自动降级。"""

    def __init__(self, config: dict) -> None:
        raw = str(config.get("pansou_url") or "")
        self.bases = _split_endpoints(raw)
        if not self.bases:
            self.bases = [DEFAULT_PANSOU_URL]
        self.base = self.bases[0]
        self.proxy = str(config.get("pansou_proxy") or "").strip()
        self.token = str(config.get("pansou_token") or "").strip()
        self.timeout = int(config.get("pansou_timeout") or 20)
        self.channels = list(config.get("pansou_channels") or [])
        self.plugins = list(config.get("pansou_plugins") or [])

    @property
    def endpoints(self) -> List[str]:
        """按当前可用地址优先排序的地址列表。"""
        ordered = [self.base] + [base for base in self.bases if base != self.base]
        return ordered

    def _headers(self) -> dict:
        headers = {"Accept": "application/json", "Content-Type": "application/json"}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        return headers

    def _call(self, method: str, path: str,
              payload: Optional[dict] = None) -> Any:
        """依次尝试各地址，成功即记住该地址；全部失败时抛最后一个错误。"""
        errors: List[str] = []
        for base in self.endpoints:
            try:
                data = _request_json(
                    method, f"{base}{path}", self.timeout, self._headers(), payload, self.proxy
                )
            except _HttpError as err:
                errors.append(str(err))
                continue
            self.base = base
            return data
        if not errors:
            raise _HttpError("没有可用的盘搜地址")
        if len(errors) == 1:
            raise _HttpError(errors[0])
        raise _HttpError("所有盘搜地址都不可用：" + " | ".join(errors[:4]))

    def health(self) -> dict:
        """探活，便于配置页确认地址可用；部分实例没有 /api/health，按可用处理。"""
        try:
            return self._call("GET", "/api/health")
        except _HttpError as err:
            if "404" in str(err):
                return {"status": "unknown"}
            raise

    def ensure_ready(self) -> None:
        """开工前确认盘搜能返回 JSON；不可用时抛一条明确错误，避免整轮逐个订阅刷屏。"""
        try:
            health = self.health()
            if str(health.get("status") or "").lower() not in ("", "unknown"):
                return
        except _HttpError:
            pass
        # 没有健康接口（或健康接口被拦）：用一次真实搜索确认链路
        self.search_115("测试")

    def search_115(self, keyword: str) -> List[dict]:
        """搜索并只返回 115 网盘候选（url/password/note/datetime）。"""
        payload: Dict[str, Any] = {"kw": keyword, "res": "merge", "src": "all"}
        if self.channels:
            payload["channels"] = self.channels
        if self.plugins:
            payload["plugins"] = self.plugins
        # 新版本支持 cloud_types，老版本会忽略该字段
        payload["cloud_types"] = ["115"]
        return _extract_115(self._call("POST", "/api/search", payload))


def _unwrap(data: Any) -> Any:
    """兼容 {code,message,data:{...}} 包装层，返回真正的业务体。"""
    if isinstance(data, dict) and isinstance(data.get("data"), dict) and "merged_by_type" in data["data"]:
        return data["data"]
    if isinstance(data, dict) and "code" in data and "data" in data and isinstance(data["data"], dict) \
            and "results" in data["data"]:
        return data["data"]
    return data


def _extract_115(data: Any) -> List[dict]:
    """从盘搜返回里提取 115 候选，兼容包装层、merged_by_type 与 results 三种结构。"""
    items: List[dict] = []
    seen = set()
    data = _unwrap(data)
    if not isinstance(data, dict):
        return items
    merged = data.get("merged_by_type") or data.get("merged") or {}
    if isinstance(merged, dict):
        for entry in merged.get("115") or []:
            if not isinstance(entry, dict):
                continue
            url = str(entry.get("url") or "").strip()
            code = _share_code_from_url(url)
            if not url or not code or code in seen:
                continue
            seen.add(code)
            items.append({
                "url": url,
                "password": str(entry.get("password") or "").strip(),
                "note": str(entry.get("note") or entry.get("title") or "").strip(),
                "datetime": str(entry.get("datetime") or "").strip(),
                "shareCode": code,
            })
    for result in data.get("results") or []:
        if not isinstance(result, dict):
            continue
        title = str(result.get("title") or "")
        for link in result.get("links") or []:
            if not isinstance(link, dict):
                continue
            if str(link.get("type") or "").lower() != "115":
                continue
            url = str(link.get("url") or "").strip()
            code = _share_code_from_url(url)
            if not url or not code or code in seen:
                continue
            seen.add(code)
            items.append({
                "url": url,
                "password": str(link.get("password") or "").strip(),
                "note": title or str(result.get("content") or "").strip(),
                "datetime": str(result.get("datetime") or "").strip(),
                "shareCode": code,
            })
    return items


def _manual_search_item(candidate: dict) -> dict:
    """把盘搜候选整理成手动搜索结果：展示用标题与可直接复制的完整分享链接。"""
    link = _normalize_link(candidate.get("url") or "", candidate.get("password") or "")
    return {
        "note": str(candidate.get("note") or "").strip(),
        "url": link,
        "password": str(candidate.get("password") or "").strip(),
        "shareCode": str(candidate.get("shareCode") or _share_code_from_url(link)),
        "datetime": str(candidate.get("datetime") or "").strip(),
    }


class FbzClient:
    """FBZ 115 免转存分享接口客户端。"""

    def __init__(self, config: dict) -> None:
        self.base = str(config.get("fbz_url") or "").strip().rstrip("/")
        self.token = str(config.get("fbz_token") or "").strip()
        self.timeout = int(config.get("pansou_timeout") or 20)
        self.config = config

    def _headers(self) -> dict:
        return {
            "Accept": "application/json, text/plain, */*",
            "Content-Type": "application/json",
            "X-Emby-Token": self.token,
            "x-emby-client": "FBZ Web",
        }

    def _url(self, path: str) -> str:
        if not self.base:
            raise _HttpError("未配置 FBZ 地址")
        return f"{self.base}{path}"

    def mounts(self) -> dict:
        """读取 115 分享挂载列表（含巡检配置与每项状态）。"""
        return _request_json(
            "GET", self._url("/api/admin/storage/cloud115-share/mounts"), self.timeout, self._headers()
        )

    def preview(self, links: List[str]) -> dict:
        """预览分享：校验链接是否可挂载、是否已挂载过。"""
        return _request_json(
            "POST",
            self._url("/api/admin/storage/cloud115-share/preview-batch"),
            self.timeout,
            self._headers(),
            {"links": links},
        )

    def replace_mount(self, mount_id: str, link: str) -> dict:
        """用新分享链接原地替换已有挂载（FBZ 原生替换接口，不新建挂载）。"""
        return _request_json(
            "POST",
            self._url(f"/api/admin/storage/cloud115-share/mounts/{quote(str(mount_id), safe='')}/replace"),
            self.timeout,
            self._headers(),
            {"link": link},
        )

    def import_share(self, links: List[str]) -> dict:
        """导入分享并建立挂载。"""
        payload = {
            "links": links,
            "libraryType": self.config.get("fbz_library_type") or "mixed",
            "nfoSource": self.config.get("fbz_nfo_source") or "cloud",
            "importPolicy": self.config.get("fbz_import_policy") or "keep_best",
            "isAdult": bool(self.config.get("fbz_is_adult")),
            "autoProbeMediaInfo": bool(self.config.get("fbz_auto_probe")),
        }
        return _request_json(
            "POST",
            self._url("/api/admin/storage/cloud115-share/import-batch"),
            self.timeout,
            self._headers(),
            payload,
        )


class FbzResourceClient:
    """FBZ 0.2.64+「缺集与订阅 / 资源补全」接口客户端。

    FBZ 通过 HDHive 等资源源插件统一搜索、解锁、拆包转存/免转存分享，
    这里直接调用它对外暴露的 /api/resource-sources/* 管理接口（X-Emby-Token 管理员令牌）。
    """

    def __init__(self, config: dict) -> None:
        self.base = str(config.get("fbz_url") or "").strip().rstrip("/")
        self.token = str(config.get("fbz_token") or "").strip()
        self.timeout = max(15, int(config.get("pansou_timeout") or 20))
        self.config = config

    def _headers(self) -> dict:
        return {
            "Accept": "application/json, text/plain, */*",
            "Content-Type": "application/json",
            "X-Emby-Token": self.token,
            "x-emby-client": "FBZ Web",
        }

    def _url(self, path: str, params: Optional[dict] = None) -> str:
        if not self.base:
            raise _HttpError("未配置 FBZ 地址")
        if not self.token:
            raise _HttpError("未配置 FBZ API Token")
        url = f"{self.base}{path}"
        if params:
            clean = {k: v for k, v in params.items() if v is not None}
            if clean:
                url = f"{url}?{urlencode(clean)}"
        return url

    def _json(self, method: str, path: str, params: Optional[dict] = None,
              payload: Optional[dict] = None, timeout: Optional[int] = None) -> Any:
        return _request_json(
            method,
            self._url(path, params),
            int(timeout or self.timeout),
            self._headers(),
            payload if method.upper() != "GET" else None,
        )

    @staticmethod
    def provider_id(item: dict) -> str:
        for key in ("pluginId", "plugin_id", "id", "slug", "providerId"):
            value = str(item.get(key) or "").strip()
            if value:
                return value
        return ""

    def providers(self) -> List[dict]:
        data = self._json("GET", "/api/resource-sources/providers")
        items = data.get("items") if isinstance(data, dict) else data
        return [item for item in (items or []) if isinstance(item, dict)]

    def pick_provider(self, preferred: str = "") -> dict:
        items = self.providers()
        if not items:
            raise _HttpError("FBZ 未安装/未启用任何资源补全插件（请先在 FBZ 扩展中心安装「HDHive (RE:0) 资源补全与订阅」）")
        wanted = str(preferred or "").strip()
        if wanted:
            for item in items:
                if wanted in (self.provider_id(item), str(item.get("name") or "").strip()):
                    return item
            raise _HttpError(f"FBZ 资源源插件不存在：{wanted}")
        for item in items:
            if item.get("enabled") is False:
                continue
            return item
        return items[0]

    def search_titles(self, keyword: str, media_type: str = "all", limit: int = 8) -> dict:
        data = self._json("GET", "/api/resource-sources/titles", {
            "q": keyword, "mediaType": media_type or "all", "limit": max(1, min(30, int(limit or 8))),
        })
        return data if isinstance(data, dict) else {"items": data or []}

    def search(self, provider: str, media_type: str, tmdb_id: Any,
               series_id: Any = None, missing_episodes: Optional[List[int]] = None) -> List[dict]:
        body = {
            "mediaType": "tv" if str(media_type) == "tv" else "movie",
            "tmdbId": _parse_int(tmdb_id),
            "seriesId": series_id,
            "missingEpisodes": list(missing_episodes or []),
        }
        data = self._json("POST", f"/api/resource-sources/{quote(str(provider), safe='')}/search",
                          payload=body, timeout=max(self.timeout, 45))
        return [item for item in (data.get("items") or []) if isinstance(item, dict)] if isinstance(data, dict) else []

    def preview_files(self, provider: str, slug: str, refresh: bool = False,
                      missing_episodes: Optional[List[int]] = None) -> dict:
        data = self._json("POST", f"/api/resource-sources/{quote(str(provider), safe='')}/preview-files", payload={
            "slug": slug, "refresh": bool(refresh), "missingEpisodes": list(missing_episodes or []),
        }, timeout=max(self.timeout, 45))
        return data if isinstance(data, dict) else {}

    def fulfill(self, provider: str, payload: dict) -> dict:
        data = self._json("POST", f"/api/resource-sources/{quote(str(provider), safe='')}/fulfill",
                          payload=payload, timeout=max(self.timeout, 185))
        return data if isinstance(data, dict) else {}

    def accounts(self) -> List[dict]:
        data = self._json("GET", "/api/resource-sources/accounts")
        items = data.get("items") if isinstance(data, dict) else data
        return [item for item in (items or []) if isinstance(item, dict)]

    def libraries(self) -> List[dict]:
        data = self._json("GET", "/api/resource-sources/libraries")
        items = data.get("items") if isinstance(data, dict) else data
        return [item for item in (items or []) if isinstance(item, dict)]

    def dirs(self, ref_kind: str, account_id: str, parent_id: str = "") -> List[dict]:
        path = f"/api/resource-sources/accounts/{quote(str(ref_kind), safe='')}/{quote(str(account_id), safe='')}/dirs"
        data = self._json("GET", path, {"parentId": parent_id} if parent_id else None)
        items = data.get("items") if isinstance(data, dict) else data
        return [item for item in (items or []) if isinstance(item, dict)]

    def jobs(self, limit: int = 50) -> List[dict]:
        data = self._json("GET", "/api/resource-sources/jobs", {"limit": max(1, min(200, int(limit or 50)))})
        items = data.get("items") if isinstance(data, dict) else data
        return [item for item in (items or []) if isinstance(item, dict)]


class Cloud115Client:
    """115 网盘原生转存客户端：用 115 Cookie 调 webapi.115.com 把分享转存进自己的网盘。"""

    WEBAPI_BASE = "https://webapi.115.com"
    RECEIVE_BATCH_SIZE = 50

    def __init__(self, config: dict) -> None:
        self.cookie = self._normalize_cookie(str(config.get("cloud115_cookie") or ""))
        self.target_cid = str(config.get("cloud115_target_cid") or "0").strip() or "0"
        self.timeout = int(config.get("pansou_timeout") or 20)

    @staticmethod
    def _normalize_cookie(raw: str) -> str:
        """校验并归一化 115 Cookie：至少需要 UID、CID、SEID。"""
        text = str(raw or "").strip()
        if not text:
            return ""
        fields: Dict[str, str] = {}
        for part in text.split(";"):
            item = part.strip()
            if "=" not in item:
                continue
            key, value = item.split("=", 1)
            key = key.strip()
            value = value.strip()
            if key in ("UID", "CID", "SEID", "KID") and value:
                fields[key] = value
        uid = fields.get("UID", "").split("_")[0]
        if not re.match(r"^[1-9][0-9]{0,19}$", uid) or not fields.get("CID") or not fields.get("SEID"):
            raise _HttpError("115 Cookie 无效：需要包含 UID、CID、SEID（可从 115 网页请求头复制完整 Cookie）")
        out = f"UID={fields['UID']}; CID={fields['CID']}; SEID={fields['SEID']}"
        if fields.get("KID"):
            out += f"; KID={fields['KID']}"
        return out

    def _headers(self) -> dict:
        return {
            "Accept": "application/json, text/plain, */*",
            "User-Agent": "Mozilla/5.0",
            "Referer": self.WEBAPI_BASE + "/",
            "Cookie": self.cookie,
        }

    def _request(self, method: str, path: str, params: Optional[dict] = None,
                 form: Optional[dict] = None) -> dict:
        import requests

        url = f"{self.WEBAPI_BASE}{path}"
        try:
            resp = requests.request(
                method.upper(), url, params=params, data=form,
                headers=self._headers(), timeout=self.timeout,
            )
        except Exception as err:  # noqa: BLE001
            raise _HttpError(f"115 请求失败：{err}") from err
        if resp.status_code >= 400:
            raise _HttpError(f"115 返回 HTTP {resp.status_code}：{(resp.text or '')[:160]}")
        try:
            payload = resp.json()
        except ValueError as err:
            raise _HttpError(f"115 返回内容不是 JSON（HTTP {resp.status_code}）") from err
        return payload if isinstance(payload, dict) else {}

    @staticmethod
    def _is_ok(payload: dict) -> bool:
        state = payload.get("state")
        return state is True or state == 1 or str(state) == "1" or str(state).lower() == "true"

    @staticmethod
    def _classify_error(payload: dict, default: str = "115 转存失败") -> str:
        errno = _parse_int(payload.get("errno") or payload.get("errno") or payload.get("errcode")
                           or payload.get("errNo") or payload.get("code"))
        msg = str(payload.get("error") or payload.get("message") or payload.get("msg") or "").strip()
        if errno in (99, 911, 990001, 40101004, 40101009, 40101010, 40101017, 40101032):
            return "115 Cookie 已失效，请重新获取 Cookie 并更新到插件设置"
        if errno in (4100008,) or re.search(r"失效|取消|不存在|过期|违规", msg):
            return f"115 分享链接已失效或提取码错误：{msg or errno}"
        if errno in (590075, 770004) or "频繁" in msg:
            return "115 操作过于频繁，请稍后再试"
        return f"{default}：{msg or (f'代码 {errno}' if errno else '未知错误')}"

    @staticmethod
    def _is_duplicate(payload: dict) -> bool:
        errno = _parse_int(payload.get("errno") or payload.get("errcode") or payload.get("errNo"))
        msg = str(payload.get("error") or payload.get("message") or payload.get("msg") or "")
        return errno == 4100024 or bool(re.search(r"重复|已接收|已转存|already", msg, re.I))

    def _snap_page(self, share_code: str, receive_code: str, offset: int = 0, limit: int = 100) -> dict:
        payload = self._request("GET", "/share/snap", params={
            "share_code": share_code,
            "receive_code": receive_code,
            "cid": "0",
            "offset": str(offset),
            "limit": str(limit),
        })
        if not self._is_ok(payload):
            if self._is_duplicate(payload):
                return {"list": [], "count": 0, "shareTitle": ""}
            raise _HttpError(self._classify_error(payload, "读取 115 分享文件列表失败"))
        data = payload.get("data") if isinstance(payload.get("data"), dict) else {}
        rows = data.get("list") if isinstance(data.get("list"), list) else []
        share_info = data.get("shareinfo") if isinstance(data.get("shareinfo"), dict) else {}
        title = str(share_info.get("share_title") or data.get("share_title") or "").strip()
        count = _parse_int(data.get("count")) or len(rows)
        return {"list": rows, "count": count, "shareTitle": title}

    def transfer(self, link: str, password: str = "") -> dict:
        """把 115 分享链接整体转存到目标目录。"""
        if not self.cookie:
            raise _HttpError("未配置 115 Cookie：请在插件设置「115 网盘原生转存」里填写 Cookie")
        share_code = _share_code_from_url(link)
        if not share_code:
            raise _HttpError(f"无法从链接中识别 115 分享码：{link}")
        receive_code = str(password or "").strip()
        if not receive_code:
            query = dict(parse_qsl(urlparse(link).query))
            receive_code = str(query.get("password") or query.get("pwd") or "").strip()
        file_ids: List[str] = []
        share_title = ""
        offset = 0
        count = 0
        for _ in range(50):
            page = self._snap_page(share_code, receive_code, offset=offset)
            rows = page["list"]
            if page["shareTitle"]:
                share_title = page["shareTitle"]
            count = int(page["count"] or count)
            for row in rows:
                if not isinstance(row, dict):
                    continue
                fid = str(row.get("fid") or row.get("file_id") or row.get("cid") or "").strip()
                if fid and fid not in file_ids:
                    file_ids.append(fid)
            if len(rows) < 100 or offset + len(rows) >= count:
                break
            offset += len(rows)
        if not file_ids:
            raise _HttpError("115 分享里没有可转存的文件")
        saved = 0
        duplicated = 0
        for start in range(0, len(file_ids), self.RECEIVE_BATCH_SIZE):
            chunk = file_ids[start:start + self.RECEIVE_BATCH_SIZE]
            payload = self._request("POST", "/share/receive", form={
                "share_code": share_code,
                "receive_code": receive_code,
                "file_id": ",".join(chunk),
                "cid": self.target_cid,
            })
            if self._is_ok(payload):
                saved += len(chunk)
                continue
            if self._is_duplicate(payload):
                duplicated += len(chunk)
                continue
            raise _HttpError(self._classify_error(payload, "115 转存失败"))
        return {
            "shareCode": share_code,
            "shareTitle": share_title,
            "fileCount": len(file_ids),
            "savedCount": saved,
            "duplicatedCount": duplicated,
            "targetDirId": self.target_cid,
        }


# ----------------------------------------------------------------------
# 订阅与候选打分
# ----------------------------------------------------------------------


FBZ_DELIVERY_MODES = ("transfer_missing", "transfer_full", "share_missing", "share_full", "offline_ed2k")
FBZ_PAN_LABELS = {"115": "115", "guangYa": "光鸭", "123": "123", "ed2k": "ED2K", "magnet": "磁力"}


def _fbz_delivery_mode(mode: str) -> str:
    """把界面上的 share/transfer 映射成 FBZ fulfill 的 deliveryMode。"""
    raw = str(mode or "").strip().lower()
    if raw in ("share", "import", "mount", "免转存"):
        return "share_full"
    if raw in ("transfer", "转存"):
        return "transfer_full"
    if raw in FBZ_DELIVERY_MODES:
        return raw
    return "transfer_full"


def _fbz_pick_account(accounts: List[dict], pan_type: str, delivery_mode: str,
                      preferred: str = "") -> dict:
    """按入库方式挑选 FBZ 资源源里已绑定的云盘账号。"""
    want_share = delivery_mode.startswith("share")
    want_offline = delivery_mode == "offline_ed2k"
    wanted = str(preferred or "").strip()
    candidates: List[dict] = []
    for account in accounts:
        ref_kind = str(account.get("refKind") or account.get("ref_kind") or "").strip()
        account_id = str(account.get("id") or "").strip()
        if not account_id:
            continue
        if wanted and not (wanted == f"{ref_kind}:{account_id}" or wanted == account_id):
            continue
        if want_share:
            ok = bool(account.get("supportsDirectShare"))
        elif want_offline:
            ok = bool(account.get("supportsEd2kOffline"))
        else:
            ok = bool(account.get("supportsTransfer"))
            if ok and pan_type:
                ok = str(account.get("panType") or "") == str(pan_type)
        if ok:
            candidates.append(account)
    if candidates:
        return candidates[0]
    if wanted:
        # 指定账号不符合该方式时退回自动挑选，避免一条都不试
        if wanted == str(preferred or ""):
            return _fbz_pick_account(accounts, pan_type, delivery_mode, "")
    raise _HttpError(
        f"FBZ 没有可用于「{delivery_mode}」的云盘账号（请先在 FBZ 缺集与订阅 → 资源来源 绑定云盘账号）"
    )


def _fbz_pick_library(libraries: List[dict], media_type: str, preferred: str = "") -> dict:
    """挑选 FBZ 目标媒体库：优先配置值，其次按 tv/movie 匹配。"""
    wanted = str(preferred or "").strip()
    if wanted:
        for library in libraries:
            if str(library.get("id")) == wanted:
                return library
    want_types = ["tvshows", "mixed"] if str(media_type) == "tv" else ["movies", "mixed"]
    for lib_type in want_types:
        for library in libraries:
            if str(library.get("libraryType") or library.get("type") or "") == lib_type:
                return library
    if libraries:
        return libraries[0]
    raise _HttpError("FBZ 没有可选的媒体库（请检查 FBZ 媒体库是否已创建）")


def _fbz_resource_item(resource: dict, context: Optional[dict] = None) -> dict:
    """把 FBZ 资源源返回的资源卡片整理成侧栏搜索页统一的条目结构。"""
    ctx = context or {}
    slug = str(resource.get("slug") or resource.get("id") or "").strip()
    title = str(resource.get("title") or resource.get("resourceTitle") or resource.get("name") or "").strip()
    pan_type = str(resource.get("panType") or resource.get("pan_type") or "").strip()
    pan_label = str(resource.get("panLabel") or FBZ_PAN_LABELS.get(pan_type) or pan_type or "网盘").strip()
    points = _parse_int(resource.get("effectivePoints"))
    if points is None:
        points = _parse_int(resource.get("points")) or 0
    points_label = str(resource.get("pointsLabel") or ("免费" if points <= 0 else f"{points} 积分")).strip()
    url = str(resource.get("shareUrl") or resource.get("url") or "").strip()
    password = str(resource.get("accessCode") or resource.get("password") or "").strip()
    share_code = str(resource.get("shareCode") or "").strip() or _share_code_from_url(url)
    tags = resource.get("tags") if isinstance(resource.get("tags"), list) else []
    tag_labels = []
    for tag in tags:
        if isinstance(tag, dict):
            label = str(tag.get("label") or "").strip()
        else:
            label = str(tag or "").strip()
        if label:
            tag_labels.append(label)
    meta_bits = [bit for bit in [
        pan_label, points_label,
        str(resource.get("shareSize") or "").strip(),
        " / ".join(tag_labels[:4]),
        str(resource.get("remark") or "").strip(),
    ] if bit]
    copy_lines = [title or slug] + meta_bits
    if url:
        copy_lines.append(url + (f" 提取码：{password}" if password and "password=" not in url else ""))
    elif slug:
        copy_lines.append(f"FBZ 资源：{slug}")
    supported = resource.get("supportedByFbz")
    supported = True if supported is None else bool(supported)
    return {
        "kind": "fbz",
        "source": "fbz",
        "slug": slug,
        "providerId": str(context.get("providerId") or resource.get("pluginId") or "").strip(),
        "title": title,
        "note": title,
        "url": url,
        "password": password,
        "shareCode": share_code,
        "copyText": "\n".join(copy_lines),
        "panType": pan_type,
        "panLabel": pan_label,
        "effectivePoints": points,
        "pointsLabel": points_label,
        "shareSize": str(resource.get("shareSize") or "").strip(),
        "tags": tags,
        "remark": str(resource.get("remark") or "").strip(),
        "validateStatus": str(resource.get("validateStatus") or "").strip(),
        "validateMessage": str(resource.get("validateMessage") or "").strip(),
        "supportedByFbz": supported,
        "canPreviewFiles": bool(resource.get("canPreviewFiles")),
        "mediaType": str(ctx.get("mediaType") or ""),
        "tmdbId": _parse_int(ctx.get("tmdbId")) or 0,
        "seriesId": ctx.get("seriesId"),
        "matchedTitle": str(ctx.get("matchedTitle") or ""),
        "datetime": _now_text(),
    }


def _fbz_job_result(response: dict) -> Tuple[dict, str, str, str]:
    """解析 FBZ fulfill 返回：统一取出 job、status、summary、错误。"""
    data = response if isinstance(response, dict) else {}
    job = data.get("job") if isinstance(data.get("job"), dict) else data
    status = str(job.get("status") or data.get("status") or "").strip()
    summary = str(data.get("summary") or job.get("summary") or job.get("resultSummary") or "").strip()
    err = data.get("error") or job.get("errorMessage") or data.get("errorMessage") or ""
    if isinstance(err, dict):
        err = err.get("message") or str(err)
    message = str(err or "").strip()
    if not message and data.get("success") is False:
        message = str(data.get("message") or "FBZ 拒绝入库")
    return job, status, summary, message


def _sub_key(item: dict) -> str:
    """订阅的稳定键：媒体来源+媒体 ID（或标题）+ 季。"""
    media = str(item.get("media_id") or item.get("name") or "").strip()
    season = item.get("season")
    return f"{item.get('media_source') or 'tmdb'}:{media}:{season if season is not None else '-'}"


def _build_keyword(item: dict, include_season: bool) -> str:
    """按订阅拼盘搜关键词：标题（+ 季标记）。年份不放进关键词，交给匹配打分，否则会搜不到资源。"""
    name = str(item.get("name") or "").strip()
    if not name:
        return ""
    if include_season and item.get("type") == "电视剧" and item.get("season"):
        season = int(item["season"])
        if season > 1:
            return f"{name} S{season:02d}"
    return name


def _keyword_ladder(item: dict, include_season: bool) -> List[str]:
    """关键词降级阶梯：先带季标记搜，没结果再用纯标题搜。"""
    ladder: List[str] = []
    first = _build_keyword(item, include_season)
    if first:
        ladder.append(first)
    name = str(item.get("name") or "").strip()
    if name and name not in ladder:
        ladder.append(name)
    return ladder


def _score_candidate(
    candidate: dict,
    item: dict,
    strict: bool,
    use_rule: bool,
    meta: Optional[dict] = None,
) -> Tuple[Optional[float], str]:
    """给候选打分；返回 (分数, 说明)，分数为 None 表示淘汰。"""
    note = str(candidate.get("note") or "")
    flat_note = _normalize_text(note)
    flat_note_title = _compact_title(note)
    sub_title = str(item.get("name") or "").strip()
    titles = [title for title in ({sub_title} | set((meta or {}).get("names") or ())) if title]
    if not titles:
        return None, "订阅标题为空"
    exact = bool(item.get("exact_title"))
    matched = ""
    for title in sorted(titles, key=len, reverse=True):
        flat_title = _compact_title(title)
        if not flat_title:
            continue
        if exact:
            if not flat_note_title.startswith(flat_title):
                continue
        elif flat_title not in flat_note_title:
            continue
        matched = title
        break
    if not matched:
        return None, "标题不匹配"

    score = 4.0
    reason = ["标题匹配" if matched == sub_title else f"别名匹配 {matched}"]

    wanted_years = {
        int(value)
        for value in (str((meta or {}).get("year") or "").strip(), str(item.get("year") or "").strip())
        if value.isdigit()
    }
    note_years = {int(match.group(0)) for match in YEAR_RE.finditer(flat_note)}
    if wanted_years:
        if any(abs(found - wanted) <= 1 for found in note_years for wanted in wanted_years):
            score += 2.0
            reason.append(f"年份匹配 {'/'.join(str(w) for w in sorted(wanted_years))}")
        elif strict and note_years:
            found_text = "/".join(str(y) for y in sorted(note_years))
            wanted_text = "/".join(str(w) for w in sorted(wanted_years))
            return None, f"年份不符（资源 {found_text}，订阅 {wanted_text}）"
        elif strict:
            return None, "资源未标年份"

    if item.get("type") == "电视剧" and item.get("season") is not None:
        season = int(item["season"])
        markers = _season_markers(season)
        if any(marker in flat_note for marker in markers):
            score += 2.0
            reason.append(f"季匹配 S{season:02d}")
        elif strict and season > 1:
            others = [m for m in re.findall(r"s\d{2}", flat_note)]
            if others:
                return None, f"季不符（资源 {others[0]}）"
            return None, f"未标注第 {season} 季"
    if any(word in note for word in ("合集", "全集", "全季", "完整版")):
        score += 1.0
        reason.append("合集")
    resolution = str(item.get("resolution") or "").strip()
    if use_rule and resolution:
        wanted = [part.strip().lower() for part in re.split(r"[,，]", resolution) if part.strip()]
        found = [m.lower() for m in RESOLUTION_RE.findall(note)]
        if found and wanted and not any(item_.replace("4k", "2160p") in wanted for item_ in found):
            return None, f"分辨率不符（要求 {resolution}，资源 {found[0]}）"
        if found:
            score += 0.5
    if use_rule:
        exclude = str(item.get("exclude") or "").strip()
        if exclude:
            for word in re.split(r"[,，]", exclude):
                word = word.strip()
                if word and re.search(word, note, re.I):
                    return None, f"命中排除词 {word}"
        include = str(item.get("include") or "").strip()
        if include:
            words = [w.strip() for w in re.split(r"[,，]", include) if w.strip()]
            if words and not any(re.search(w, note, re.I) for w in words):
                return None, f"未命中包含词 {include}"
    stamp = str(candidate.get("datetime") or "")
    if stamp:
        try:
            parsed = datetime.fromisoformat(stamp.replace("Z", "+00:00")).replace(tzinfo=None)
            days = (datetime.now() - parsed).days
            if 0 <= days <= 120:
                score += 1.0
                reason.append("近 120 天")
        except ValueError:
            pass
    return score, "，".join(reason)


def _search_ladder(client: Any, ladder: List[str]) -> Tuple[List[dict], str]:
    """按关键词阶梯依次搜索，返回第一个有结果的候选列表与命中的关键词。"""
    hits: List[dict] = []
    used = ladder[0]
    for index, kw in enumerate(ladder):
        if index:
            time.sleep(0.3)
        hits = client.search_115(kw)
        used = kw
        if hits:
            break
    return hits, used


def _rank_candidates(
    candidates: List[dict],
    item: dict,
    strict: bool,
    use_rule: bool,
) -> List[dict]:
    """打分排序，过滤掉不合适的候选；同分时新帖优先。"""
    meta = _tmdb_meta(item)
    scored: List[Tuple[float, dict]] = []
    for candidate in candidates:
        score, reason = _score_candidate(candidate, item, strict, use_rule, meta)
        if score is None:
            continue
        enriched = dict(candidate)
        enriched["score"] = score
        enriched["reason"] = reason
        scored.append((score, enriched))
    scored.sort(key=lambda pair: (-pair[0], -_timestamp(pair[1].get("datetime"))))
    return [entry for _, entry in scored]


def _timestamp(value: Any) -> float:
    """把盘搜的 datetime 转成时间戳，解析不了当最旧。"""
    try:
        return datetime.fromisoformat(str(value or "").replace("Z", "+00:00")).replace(tzinfo=None).timestamp()
    except ValueError:
        return 0.0


# ----------------------------------------------------------------------
# 插件主体
# ----------------------------------------------------------------------


class PanSouFBZ(_PluginBase):
    """盘搜订阅入库插件主类。"""

    plugin_name = "盘搜订阅入库"
    plugin_desc = (
        "读取 MoviePilot 原生订阅，定时调用盘搜（PanSou）搜索 115 网盘资源，"
        "推送到 FBZ 做 115 免转存分享入库；并定时巡检 FBZ 挂载，分享失效时自动重搜换链接。"
    )
    plugin_icon = "https://raw.githubusercontent.com/jxxghp/MoviePilot-Plugins/main/icons/clouddisk.png"
    plugin_version = PLUGIN_VERSION
    plugin_label = "115,盘搜,FBZ,订阅,分享入库"
    plugin_author = "uaena112"
    author_url = "https://github.com/uaena112"
    plugin_config_prefix = "pansoufbz_"
    plugin_order = 63
    auth_level = 1

    _enabled = False
    _config: Dict[str, Any]
    _stop_event: Optional[threading.Event] = None
    _sync_lock: Optional[threading.Lock] = None
    _manual_lock: Optional[threading.Lock] = None
    _push_lock: Optional[threading.Lock] = None
    _log_lock: Optional[threading.Lock] = None
    _state_lock: Optional[threading.Lock] = None
    _progress = ""

    def __init__(self) -> None:
        super().__init__()
        self._config = dict(DEFAULT_CONFIG)
        self._log_lock = threading.Lock()
        self._state_lock = threading.Lock()
        self._manual_lock = threading.Lock()
        self._push_lock = threading.Lock()

    # -- 生命周期 ------------------------------------------------------

    def init_plugin(self, config: Optional[dict] = None) -> None:
        """读取配置并重建运行状态。"""
        self.stop_service()
        self._config = _normalize_config(config)
        self._enabled = self._config["enabled"]
        self._stop_event = threading.Event()
        self._sync_lock = threading.Lock()
        self._manual_lock = threading.Lock()
        self._push_lock = threading.Lock()
        self._progress = ""
        if self._config.get("onlyonce"):
            self._config["onlyonce"] = False
            self.update_config(self._config)
            if self._enabled:
                self._queue_job(SYNC_JOB_ID, self.run_sync, "盘搜订阅入库：搜索入库")
            else:
                logger.warning("盘搜订阅入库：插件未启用，已忽略立即执行")
        manual_keyword = str(self._config.get("manual_keyword") or "").strip()
        if manual_keyword and self._enabled:
            previous = self._load_manual() or {}
            if manual_keyword != str(previous.get("keyword") or "").strip() or previous.get("error"):
                self._queue_job(MANUAL_JOB_ID, self.run_manual_search, "盘搜订阅入库：手动搜索")

    def get_state(self) -> bool:
        """返回插件是否启用。"""
        return self._enabled

    @staticmethod
    def get_command() -> List[Dict[str, Any]]:
        """不注册远程命令。"""
        return []

    def get_api(self) -> List[Dict[str, Any]]:
        """注册页面按钮使用的接口。"""
        return [
            {
                "path": "/sync",
                "endpoint": self.api_sync,
                "methods": ["POST"],
                "auth": "bear",
                "summary": "立即按订阅搜索 115 资源并推送到 FBZ",
                "response_model": Response,
            },
            {
                "path": "/manual_search",
                "endpoint": self.api_manual_search,
                "methods": ["POST"],
                "auth": "bear",
                "summary": "按手动关键词搜索盘搜并返回 115 分享链接",
                "response_model": Response,
            },
            {
                "path": "/manual_result",
                "endpoint": self.api_manual_result,
                "methods": ["GET"],
                "auth": "bear",
                "summary": "读取最近一次手动搜索的 115 分享结果",
                "response_model": Response,
            },
            {
                "path": "/push",
                "endpoint": self.api_push,
                "methods": ["POST"],
                "auth": "bear",
                "summary": "把一条 115 分享转存到 115 网盘或推送到 FBZ 免转存入库",
                "response_model": Response,
            },
            {
                "path": "/check",
                "endpoint": self.api_check,
                "methods": ["POST"],
                "auth": "bear",
                "summary": "立即巡检 FBZ 分享是否失效并换新链接",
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
                "path": "/probe",
                "endpoint": self.api_probe,
                "methods": ["POST"],
                "auth": "bear",
                "summary": "探测盘搜与 FBZ 连通性",
                "response_model": Response,
            },
        ]

    def get_service(self) -> List[Dict[str, Any]]:
        """插件启用时按两条 cron 注册定时任务。"""
        if not self._enabled:
            return []
        services: List[Dict[str, Any]] = []
        for job_id, name, cron_key, func in (
            (SYNC_JOB_ID, "盘搜订阅入库：搜索入库", "cron_search", self.run_sync),
            (CHECK_JOB_ID, "盘搜订阅入库：失效巡检", "cron_check", self.run_check),
        ):
            expression = str(self._config.get(cron_key) or "").strip()
            if not expression:
                continue
            try:
                trigger = _build_cron_trigger(expression)
            except Exception as err:  # noqa: BLE001
                logger.error(f"盘搜订阅入库：{cron_key} 表达式无效：{err}")
                continue
            services.append({
                "id": f"{self.__class__.__name__}.{job_id}",
                "name": name,
                "trigger": trigger,
                "func": func,
                "kwargs": {},
            })
        return services

    @staticmethod
    def get_render_mode() -> Tuple[str, str]:
        """使用 Vue 联邦组件渲染配置页/详情页，并支持侧栏全页入口。"""
        return "vue", "dist/assets"

    def get_sidebar_nav(self) -> List[Dict[str, Any]]:
        """在 MoviePilot 左侧栏注册独立的「盘搜搜索」入口。"""
        return [{
            "nav_key": "main",
            "title": "盘搜搜索",
            "icon": "mdi-magnify",
            "section": "discovery",
            "permission": "search",
            "order": 10,
        }]

    def get_form(self) -> Tuple[List[dict], Dict[str, Any]]:
        """返回配置页面与默认配置。"""
        return build_form(), dict(DEFAULT_CONFIG)

    def get_page(self) -> List[dict]:
        """返回入库明细 / 运行日志详情页。"""
        return build_page(
            self.__class__.__name__,
            self._load_result(),
            self._progress,
            self._read_logs(PAGE_LOG_LINES),
            self._load_manual(),
        )

    def stop_service(self) -> None:
        """通知正在执行的任务尽快结束，并取消尚未执行的一次性任务。"""
        if self._stop_event is not None:
            self._stop_event.set()
        for job_id in (SYNC_JOB_ID, CHECK_JOB_ID, MANUAL_JOB_ID):
            try:
                scheduler_sdk.remove_plugin_once_job(self.__class__.__name__, job_id)
            except Exception as err:  # noqa: BLE001 - 调度器未运行不影响停止
                logger.debug(f"盘搜订阅入库：取消一次性任务 {job_id} 失败：{err}")

    # -- 接口 ----------------------------------------------------------

    def api_sync(self) -> Response:
        """加入一次性搜索入库任务。"""
        if not self._enabled:
            return Response(success=False, message="请先启用插件", data={"queued": False})
        if not self._config.get("fbz_url") or not self._config.get("fbz_token"):
            return Response(success=False, message="请先填写 FBZ 地址与 API Token", data={"queued": False})
        if self._is_running():
            return Response(success=False, message="已有任务正在执行", data={"queued": False})
        queued = self._queue_job(SYNC_JOB_ID, self.run_sync, "盘搜订阅入库：搜索入库")
        return Response(
            success=queued,
            message="已开始搜索入库，完成后刷新状态查看结果" if queued else "调度器未运行，无法开始",
            data={"queued": queued},
        )

    def api_check(self) -> Response:
        """加入一次性失效巡检任务。"""
        if not self._enabled:
            return Response(success=False, message="请先启用插件", data={"queued": False})
        if self._is_running():
            return Response(success=False, message="已有任务正在执行", data={"queued": False})
        queued = self._queue_job(CHECK_JOB_ID, self.run_check, "盘搜订阅入库：失效巡检")
        return Response(
            success=queued,
            message="已开始巡检，完成后刷新状态查看结果" if queued else "调度器未运行，无法开始",
            data={"queued": queued},
        )

    def api_refresh(self) -> Response:
        """刷新页面状态。"""
        return Response(success=True, message="已刷新", data={"running": self._is_running()})

    def api_clear_log(self) -> Response:
        """清空插件运行日志文件（不含入库明细）。"""
        try:
            with self._log_lock:
                path = self.get_data_path() / LOG_FILE
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("", encoding="utf-8")
            return Response(success=True, message="已清空运行日志", data={})
        except OSError as err:
            return Response(success=False, message=f"清空日志失败：{err}", data={})

    def api_probe(self) -> Response:
        """探测盘搜与 FBZ 是否可用。"""
        detail: Dict[str, Any] = {}
        pansou = PanSouClient(self._config)
        reports: List[str] = []
        for base in pansou.endpoints:
            single = dict(self._config, pansou_url=base)
            client = PanSouClient(single)
            try:
                health = client.health()
                plugins = health.get("plugins") or []
                reports.append(f"{base} 可用（插件 {len(plugins)} 个）")
            except Exception as err:  # noqa: BLE001
                reports.append(f"{base} 不可用：{err}")
        detail["pansou"] = "；".join(reports)
        if self._config.get("pansou_proxy"):
            detail["pansou_proxy"] = f"已配置 {self._config['pansou_proxy']}"
        try:
            data = FbzClient(self._config).mounts()
            detail["fbz"] = f"可用，已有挂载 {len(data.get('items') or [])} 项"
        except Exception as err:  # noqa: BLE001
            detail["fbz"] = f"不可用：{err}"
        try:
            rc = FbzResourceClient(self._config)
            provider = rc.pick_provider(str(self._config.get("fbz_source_provider") or ""))
            accounts = rc.accounts()
            detail["fbz_resource"] = f"可用，资源源 {rc.provider_id(provider)}，已绑定云盘账号 {len(accounts)} 个"
        except Exception as err:  # noqa: BLE001
            detail["fbz_resource"] = f"未启用：{err}"
        ok = not any(str(value).startswith("不可用") for value in detail.values())
        self._log("INFO" if ok else "WARN", f"连通性探测：{detail}")
        return Response(success=ok, message="；".join(f"{k} {v}" for k, v in detail.items()), data=detail)

    def api_manual_search(self, keyword: str = "", source: str = "") -> Response:
        """按手动关键词搜索：盘搜返回 115 分享链接，或 FBZ 资源源返回可入库资源。"""
        kw = str(keyword or "").strip() or str(self._config.get("manual_keyword") or "").strip()
        if not kw:
            return Response(
                success=False,
                message="请先输入要搜索的片名或关键词",
                data={},
            )
        if self._manual_lock is not None and self._manual_lock.locked():
            return Response(success=False, message="已有手动搜索正在执行，请稍候", data={})
        src = str(source or self._config.get("search_source") or "pansou").strip().lower()
        if src not in ("pansou", "fbz"):
            src = "pansou"
        result = self.run_manual_search_fbz(kw) if src == "fbz" else self.run_manual_search(kw)
        if result is None:
            return Response(success=False, message="已有手动搜索正在执行，请稍候", data={})
        if result.get("error"):
            return Response(success=False, message=f"手动搜索失败：{result['error']}", data=result)
        count = int(result.get("count") or 0)
        if src == "fbz":
            message = f"《{kw}》在 FBZ 资源源搜到 {count} 条资源" if count else f"《{kw}》在 FBZ 资源源没有搜到资源"
        else:
            message = f"《{kw}》搜到 {count} 条 115 分享" if count else f"《{kw}》没有搜到 115 分享"
        payload = dict(result)
        payload["source"] = src
        payload["cloud115Configured"] = bool(str(self._config.get("cloud115_cookie") or "").strip())
        payload["fbzSourceConfigured"] = bool(self._config.get("fbz_url") and self._config.get("fbz_token"))
        return Response(success=True, message=message, data=payload)

    def api_manual_result(self) -> Response:
        """读取最近一次手动搜索结果，供侧栏搜索页初始化恢复。"""
        result = self._load_manual() or {}
        payload = dict(result)
        payload["defaultSource"] = str(self._config.get("search_source") or "pansou")
        payload["cloud115Configured"] = bool(str(self._config.get("cloud115_cookie") or "").strip())
        payload["fbzSourceConfigured"] = bool(self._config.get("fbz_url") and self._config.get("fbz_token"))
        return Response(success=True, message="", data=payload)

    def api_push(self, url: str = "", password: str = "", mode: str = "transfer",
                 source: str = "", provider_id: str = "", slug: str = "",
                 pan_type: str = "", media_type: str = "", tmdb_id: Any = "",
                 series_id: Any = None, resource_title: str = "", expected_points: Any = 0,
                 title: str = "", target_library_id: Any = "", target_dir_id: str = "",
                 subfolder_name: str = "") -> Response:
        """推送单条资源：盘搜链接可转存 115 / 免转存入库；FBZ 资源走 FBZ fulfill。"""
        act = str(mode or "transfer").strip().lower()
        src = str(source or "").strip().lower()
        lock = self._push_lock
        if lock is None:
            lock = threading.Lock()
            self._push_lock = lock
        if not lock.acquire(blocking=False):
            return Response(success=False, message="已有推送任务正在执行，请稍候", data={})
        try:
            if src == "fbz" or str(slug or "").strip():
                return self._push_fbz_resource(
                    act=act, provider_id=provider_id, slug=slug, pan_type=pan_type,
                    media_type=media_type, tmdb_id=tmdb_id, series_id=series_id,
                    resource_title=resource_title, expected_points=expected_points,
                    title=title, target_library_id=target_library_id,
                    target_dir_id=target_dir_id, subfolder_name=subfolder_name,
                )
            link = _normalize_link(str(url or "").strip(), str(password or "").strip())
            if not link:
                return Response(success=False, message="分享链接为空", data={})
            if not _share_code_from_url(link):
                return Response(success=False, message="不是有效的 115 分享链接", data={})
            if act in ("share", "mount", "免转存", "import"):
                fbz = FbzClient(self._config)
                preview = fbz.preview([link])
                first = self._first_item(preview)
                if not first.get("ok"):
                    msg = str(first.get("message") or first.get("error") or "FBZ 预览不通过")
                    return Response(success=False, message=f"FBZ 预览不通过：{msg}", data={"raw": preview})
                if first.get("alreadyMounted"):
                    name = first.get("existingLibraryName") or first.get("existingMountId") or ""
                    return Response(success=True, message=f"FBZ 已有挂载（{name}），无需重复入库", data={"raw": preview})
                imported = fbz.import_share([link])
                item = self._first_item(imported)
                if isinstance(imported, dict) and imported.get("failed"):
                    msg = str(item.get("message") or item.get("status") or "FBZ 拒绝导入")
                    return Response(success=False, message=f"FBZ 导入被拒：{msg}", data={"raw": imported})
                share_title = str(first.get("shareTitle") or "")
                status = str(item.get("status") or "created")
                msg = f"已推送到 FBZ 免转存入库：{share_title or '分享'}（{status}）"
                self._log("INFO", f"手动推送免转存入库：{share_title or _share_code_from_url(link)}（{status}）")
                return Response(success=True, message=msg, data={"raw": imported, "mountId": item.get("mountId") or ""})
            result = Cloud115Client(self._config).transfer(link, str(password or ""))
            saved = int(result.get("savedCount") or 0)
            duplicated = int(result.get("duplicatedCount") or 0)
            share_title = str(result.get("shareTitle") or "")
            if saved:
                msg = f"已转存 {saved} 个文件到 115 网盘：{share_title or _share_code_from_url(link)}"
            elif duplicated:
                msg = f"分享已在 115 网盘中，无需重复转存：{share_title or _share_code_from_url(link)}"
            else:
                msg = f"115 转存完成：{share_title or _share_code_from_url(link)}"
            self._log("INFO", f"手动转存 115：{share_title or _share_code_from_url(link)}（{msg}）")
            return Response(success=True, message=msg, data=result)
        except Exception as err:  # noqa: BLE001 - 返回给前端提示
            self._log("WARN", f"手动推送失败：{err}")
            return Response(success=False, message=str(err), data={})
        finally:
            lock.release()

    def _push_fbz_resource(self, act: str, provider_id: str, slug: str, pan_type: str,
                           media_type: str, tmdb_id: Any, series_id: Any,
                           resource_title: str, expected_points: Any, title: str,
                           target_library_id: Any, target_dir_id: str,
                           subfolder_name: str) -> Response:
        """调用 FBZ /resource-sources/{provider}/fulfill 完成转存或免转存入库。"""
        slug = str(slug or "").strip()
        if not slug:
            return Response(success=False, message="FBZ 资源缺少 slug，无法入库", data={})
        provider = str(provider_id or "").strip()
        client = FbzResourceClient(self._config)
        if not provider:
            provider = client.provider_id(client.pick_provider(str(self._config.get("fbz_source_provider") or "")))
        mtype = "tv" if str(media_type or "").strip().lower() in ("tv", "电视剧", "series") else "movie"
        tmdb = _parse_int(tmdb_id)
        if not tmdb:
            return Response(success=False, message="FBZ 入库缺少 TMDB ID", data={})
        delivery = _fbz_delivery_mode(act)
        pan_type = str(pan_type or "").strip()
        if delivery.startswith("share") and pan_type and pan_type != "115":
            return Response(success=False, message="只有 115 资源支持免转存分享入库，请改用「转存到云盘」", data={})
        if delivery.startswith("transfer") and pan_type in ("ed2k", "magnet"):
            delivery = "offline_ed2k"
        account = _fbz_pick_account(
            client.accounts(), str(pan_type or ""), delivery, str(self._config.get("fbz_account") or "")
        )
        library = _fbz_pick_library(
            client.libraries(), mtype,
            str(target_library_id or self._config.get("fbz_library_id") or ""),
        )
        series = _parse_int(series_id)
        dir_id = str(target_dir_id or self._config.get("fbz_target_dir_id") or "0").strip() or "0"
        display_title = str(title or resource_title or slug).strip()
        payload = {
            "mediaType": mtype,
            "tmdbId": tmdb,
            "seriesId": series,
            "requestId": None,
            "title": display_title,
            "slug": slug,
            "resourceTitle": str(resource_title or display_title),
            "panType": str(pan_type or ""),
            "expectedPoints": _parse_int(expected_points) or 0,
            "deliveryMode": delivery,
            "accountRefKind": str(account.get("refKind") or account.get("ref_kind") or "v1"),
            "accountId": str(account.get("id") or ""),
            "accountProvider": str(account.get("provider") or ""),
            "targetLibraryId": library.get("id"),
            "targetDirId": dir_id,
            "subfolderName": str(subfolder_name or display_title),
            "selectedEpisodes": [],
            "selectedFiles": [],
        }
        response = client.fulfill(provider, payload)
        if response.get("success") is False or response.get("error"):
            err = response.get("error")
            msg = err.get("message") if isinstance(err, dict) else str(err or response.get("message") or "FBZ 拒绝入库")
            return Response(success=False, message=f"FBZ 入库失败：{msg}", data={"raw": response})
        job = response.get("job") if isinstance(response.get("job"), dict) else response
        summary = str(response.get("summary") or job.get("summary") or job.get("resultSummary") or "").strip()
        status = str(job.get("status") or "").strip()
        message = f"已提交 FBZ 入库：{display_title}"
        if summary:
            message += f"（{summary}）"
        elif status:
            message += f"（{status}）"
        self._log("INFO", f"FBZ 资源入库：{display_title} [slug={slug} mode={delivery}] → {summary or status or '已提交'}")
        return Response(success=True, message=message, data={
            "providerId": provider, "deliveryMode": delivery, "job": job, "raw": response,
        })

    # -- 手动搜索 ------------------------------------------------------

    def run_manual_search(self, keyword: str = "") -> Optional[dict]:
        """按关键词搜盘搜（仅 115），把分享链接写入 manual.json 供详情页展示复制。"""
        kw = str(keyword or "").strip() or str(self._config.get("manual_keyword") or "").strip()
        if not kw:
            logger.warning("盘搜订阅入库：手动搜索关键词为空，已忽略")
            return None
        lock = self._manual_lock
        if lock is None:
            lock = threading.Lock()
            self._manual_lock = lock
        if not lock.acquire(blocking=False):
            logger.info("盘搜订阅入库：已有手动搜索在执行，跳过本次")
            return None
        started = time.time()
        items: List[dict] = []
        error = ""
        self._progress = f"手动搜索：{kw}"
        try:
            candidates = PanSouClient(self._config).search_115(kw)
            items = [_manual_search_item(candidate) for candidate in candidates[:MAX_MANUAL_ITEMS]]
        except Exception as err:  # noqa: BLE001 - 错误回传给页面，不中断宿主
            error = str(err)
        finally:
            self._progress = ""
            result = {
                "keyword": kw,
                "finished_at": _now_text(),
                "duration_seconds": round(time.time() - started, 1),
                "count": len(items),
                "items": items,
                "error": error,
            }
            self._save_manual(result)
            lock.release()
        if error:
            self._log("WARN", f"手动搜索《{kw}》失败：{error}")
        else:
            self._log("INFO", f"手动搜索《{kw}》：{len(items)} 条 115 分享（{result['duration_seconds']} 秒）")
        return result

    def run_manual_search_fbz(self, keyword: str = "") -> Optional[dict]:
        """按关键词在 FBZ 资源源（HDHive 等）里搜标题并展开资源卡片。"""
        kw = str(keyword or "").strip() or str(self._config.get("manual_keyword") or "").strip()
        if not kw:
            return None
        lock = self._manual_lock
        if lock is None:
            lock = threading.Lock()
            self._manual_lock = lock
        if not lock.acquire(blocking=False):
            logger.info("盘搜订阅入库：已有手动搜索在执行，跳过本次")
            return None
        started = time.time()
        items: List[dict] = []
        error = ""
        self._progress = f"FBZ 资源源搜索：{kw}"
        try:
            client = FbzResourceClient(self._config)
            provider = client.pick_provider(str(self._config.get("fbz_source_provider") or ""))
            provider_id = client.provider_id(provider)
            titles_data = client.search_titles(kw, "all", 8)
            titles = [t for t in (titles_data.get("items") or []) if isinstance(t, dict)]
            picked = [t for t in titles if (_parse_int(t.get("tmdbId")) or 0) > 0][:3]
            if not picked:
                error = "FBZ 没找到对应的 TMDB 条目，换个关键词或直接填 TMDB ID"
            seen = set()
            for title_item in picked:
                tmdb_id = _parse_int(title_item.get("tmdbId"))
                mtype = "tv" if str(title_item.get("mediaType") or "").lower() in ("tv", "series", "电视剧") else "movie"
                series_id = title_item.get("seriesId")
                resources = client.search(provider_id, mtype, tmdb_id, series_id, [])
                for resource in resources:
                    item = _fbz_resource_item(resource, {
                        "providerId": provider_id,
                        "mediaType": mtype,
                        "tmdbId": tmdb_id,
                        "seriesId": series_id,
                        "matchedTitle": title_item.get("title") or kw,
                    })
                    dedupe = f"{item.get('providerId')}:{item.get('slug') or item.get('title')}"
                    if not item.get("slug") or dedupe in seen:
                        continue
                    seen.add(dedupe)
                    items.append(item)
                    if len(items) >= MAX_MANUAL_ITEMS:
                        break
                if len(items) >= MAX_MANUAL_ITEMS:
                    break
        except Exception as err:  # noqa: BLE001 - 错误回传给页面，不中断宿主
            error = str(err)
        finally:
            self._progress = ""
            result = {
                "keyword": kw,
                "source": "fbz",
                "finished_at": _now_text(),
                "duration_seconds": round(time.time() - started, 1),
                "count": len(items),
                "items": items,
                "error": error,
            }
            self._save_manual(result)
            lock.release()
        if error:
            self._log("WARN", f"FBZ 资源源搜索《{kw}》失败：{error}")
        else:
            self._log("INFO", f"FBZ 资源源搜索《{kw}》：{len(items)} 条资源（{result['duration_seconds']} 秒）")
        return result

    # -- 搜索入库 ------------------------------------------------------

    def run_sync_fbz(self) -> None:
        """按 MoviePilot 原生订阅，直接调用 FBZ 资源源搜索并转存/免转存入库。"""
        lock = self._sync_lock
        stop = self._stop_event
        if lock is None or stop is None:
            return
        if not lock.acquire(blocking=False):
            logger.info("盘搜订阅入库：已有任务在执行，跳过本次 FBZ 资源源搜索")
            return
        started = time.time()
        stats: Dict[str, Any] = {
            "subscriptions": 0, "already": 0, "searched": 0, "imported": 0,
            "duplicated": 0, "skipped": 0, "failed": 0, "no_result": 0,
        }
        rows: List[dict] = []
        errors: List[str] = []
        self._progress = "正在读取订阅"
        try:
            if not self._config.get("fbz_url") or not self._config.get("fbz_token"):
                raise RuntimeError("未配置 FBZ 地址或 API Token")
            subs = self._load_subscriptions()
            stats["subscriptions"] = len(subs)
            if not subs:
                self._log("INFO", "没有可处理的订阅（全部已完结或已暂停）")
            client = FbzResourceClient(self._config)
            provider = client.pick_provider(str(self._config.get("fbz_source_provider") or ""))
            provider_id = client.provider_id(provider)
            accounts = client.accounts()
            libraries = client.libraries()
            delivery = "share_full" if str(self._config.get("auto_delivery") or "share") == "share" else "transfer_full"
            state = self._load_state()
            limit = int(self._config.get("max_items") or 20)
            tries = int(self._config.get("max_candidates") or 3)
            processed = 0
            for item in subs:
                if stop.is_set():
                    errors.append("任务被中断")
                    break
                key = _sub_key(item)
                saved = state["items"].get(key) or {}
                if (saved.get("shareCode") and saved.get("status") not in ("expired", "removed")) or \
                        saved.get("status") in ("transferred", "submitted", "completed", "imported"):
                    stats["already"] += 1
                    continue
                if processed >= limit:
                    break
                processed += 1
                mtype = "tv" if str(item.get("type") or "") == "电视剧" else "movie"
                tmdb_id = _parse_int(item.get("media_id")) if str(item.get("media_source") or "tmdb") == "tmdb" else None
                series_id = None
                resolved_title = str(item.get("name") or "")
                if not tmdb_id:
                    self._progress = f"FBZ 匹配条目《{resolved_title}》"
                    titles = client.search_titles(resolved_title, mtype, 8).get("items") or []
                    titles = [t for t in titles if isinstance(t, dict) and (_parse_int(t.get("tmdbId")) or 0) > 0]
                    if titles:
                        picked = next(
                            (t for t in titles if _normalize_text(str(t.get("title") or "")) == _normalize_text(resolved_title)),
                            titles[0],
                        )
                        tmdb_id = _parse_int(picked.get("tmdbId"))
                        mtype = "tv" if str(picked.get("mediaType") or "").lower() in ("tv", "series") else "movie"
                        series_id = picked.get("seriesId")
                        resolved_title = str(picked.get("title") or resolved_title)
                if not tmdb_id:
                    stats["no_result"] += 1
                    rows.append(self._row(item, resolved_title, "无匹配条目", "FBZ 标题搜索没找到 TMDB ID", ""))
                    continue
                self._progress = f"FBZ 搜索《{resolved_title}》：{provider_id}"
                stats["searched"] += 1
                try:
                    resources = client.search(provider_id, mtype, tmdb_id, series_id, [])
                except Exception as err:  # noqa: BLE001
                    stats["failed"] += 1
                    errors.append(f"《{item.get('name')}》FBZ 搜索失败：{err}")
                    self._log("WARN", f"FBZ 搜索失败：《{item.get('name')}》：{err}")
                    continue
                candidates = []
                for resource in resources:
                    if not isinstance(resource, dict):
                        continue
                    if not str(resource.get("slug") or "").strip():
                        continue
                    if resource.get("supportedByFbz") is False:
                        continue
                    if str(resource.get("validateStatus") or "").lower() == "invalid":
                        continue
                    pan = str(resource.get("panType") or "")
                    if delivery.startswith("share") and pan != "115":
                        continue
                    if pan not in ("115", "guangYa", "123"):
                        continue
                    candidates.append(resource)
                candidates.sort(key=lambda res: (
                    0 if str(res.get("panType") or "") == "115" else 1,
                    _parse_int(res.get("effectivePoints")) or 0,
                ))
                if not candidates:
                    stats["no_result"] += 1
                    rows.append(self._row(item, resolved_title, "无合适资源", f"{len(resources)} 条资源均不可用", ""))
                    self._log("INFO", f"《{item.get('name')}》：FBZ 返回 {len(resources)} 条资源，没有可入库的候选")
                    continue
                notes: List[str] = []
                done = False
                for resource in candidates[:tries]:
                    pan = str(resource.get("panType") or "")
                    slug = str(resource.get("slug") or "")
                    title = str(resource.get("title") or resolved_title)
                    try:
                        account = _fbz_pick_account(
                            accounts, pan, delivery, str(self._config.get("fbz_account") or "")
                        )
                        library = _fbz_pick_library(
                            libraries, mtype, str(self._config.get("fbz_library_id") or "")
                        )
                        payload = {
                            "mediaType": mtype,
                            "tmdbId": tmdb_id,
                            "seriesId": _parse_int(series_id),
                            "requestId": None,
                            "title": resolved_title,
                            "slug": slug,
                            "resourceTitle": title,
                            "panType": pan,
                            "expectedPoints": _parse_int(resource.get("effectivePoints")) or 0,
                            "deliveryMode": delivery,
                            "accountRefKind": str(account.get("refKind") or account.get("ref_kind") or "v1"),
                            "accountId": str(account.get("id") or ""),
                            "accountProvider": str(account.get("provider") or ""),
                            "targetLibraryId": library.get("id"),
                            "targetDirId": str(self._config.get("fbz_target_dir_id") or "0"),
                            "subfolderName": resolved_title,
                            "selectedEpisodes": [],
                            "selectedFiles": [],
                        }
                        response = client.fulfill(provider_id, payload)
                    except Exception as err:  # noqa: BLE001
                        notes.append(f"{title}：{err}")
                        continue
                    job, job_status, summary, err = _fbz_job_result(response)
                    if err:
                        notes.append(f"{title}：{err}")
                        continue
                    job_id = str(job.get("id") or response.get("jobId") or "")
                    entry = {
                        "key": key,
                        "sub_id": item.get("id"),
                        "title": item.get("name"),
                        "year": item.get("year"),
                        "type": item.get("type"),
                        "season": item.get("season"),
                        "source": "fbz",
                        "providerId": provider_id,
                        "slug": slug,
                        "resourceTitle": title,
                        "panType": pan,
                        "deliveryMode": delivery,
                        "jobId": job_id,
                        "jobStatus": job_status,
                        "status": "completed" if job_status == "completed" else "submitted",
                        "message": summary,
                        "added_at": _now_text(),
                        "checked_at": _now_text(),
                    }
                    state["items"][key] = entry
                    stats["imported"] += 1
                    done = True
                    action = "已提交免转存入库" if delivery.startswith("share") else "已提交转存"
                    rows.append(self._row(item, resolved_title, action, summary or job_status or "已提交", ""))
                    self._log("INFO", f"《{item.get('name')}》FBZ 资源入库：{title}（{summary or job_status or '已提交'}）")
                    break
                if not done:
                    stats["failed"] += 1
                    rows.append(self._row(item, resolved_title, "入库失败", "；".join(notes[:3]) or "没有可用候选", ""))
            self._save_state(state)
        except Exception as err:  # noqa: BLE001
            errors.append(str(err))
            self._log("ERROR", f"FBZ 资源源搜索入库异常终止：{err}")
            logger.exception(f"盘搜订阅入库：FBZ 资源源搜索入库异常终止：{err}")
        finally:
            self._progress = ""
            stats["duration_seconds"] = round(time.time() - started, 1)
            stats["errors"] = len(errors)
            self._save_result({"finished_at": _now_text(), "mode": "sync_fbz", "stats": stats,
                              "rows": rows[:500], "errors": errors[:20]})
            lock.release()
        summary = (
            f"订阅 {stats['subscriptions']} 个，搜索 {stats['searched']} 个，"
            f"新入库 {stats['imported']} 个，已存在 {stats['duplicated'] + stats['already']} 个，"
            f"无资源 {stats['no_result']} 个，失败 {stats['failed']} 个"
        )
        self._log("INFO" if not errors else "WARN", f"FBZ 资源源搜索入库完成（{stats['duration_seconds']} 秒）：{summary}")
        self._notify("盘搜订阅入库完成", summary + (f"\n异常 {len(errors)} 条，详见插件日志" if errors else ""))

    def run_sync(self) -> None:
        """按订阅搜索 115 资源并推送到 FBZ 入库。"""
        if str(self._config.get("search_source") or "pansou") == "fbz":
            return self.run_sync_fbz()
        lock = self._sync_lock
        stop = self._stop_event
        if lock is None or stop is None:
            return
        if not lock.acquire(blocking=False):
            logger.info("盘搜订阅入库：已有任务在执行，跳过本次搜索")
            return
        started = time.time()
        stats: Dict[str, Any] = {
            "subscriptions": 0, "already": 0, "searched": 0, "imported": 0,
            "duplicated": 0, "skipped": 0, "failed": 0, "no_result": 0,
        }
        rows: List[dict] = []
        errors: List[str] = []
        self._progress = "正在读取订阅"
        try:
            if not self._config.get("fbz_url") or not self._config.get("fbz_token"):
                raise RuntimeError("未配置 FBZ 地址或 API Token")
            if str(self._config.get("auto_delivery") or "share") == "transfer" and not str(self._config.get("cloud115_cookie") or "").strip():
                raise RuntimeError("自动转存模式需要先配置 115 Cookie（或改用 FBZ 资源源搜索）")
            subs = self._load_subscriptions()
            stats["subscriptions"] = len(subs)
            if not subs:
                self._log("INFO", "没有可处理的订阅（全部已完结或已暂停）")
            state = self._load_state()
            pansou = PanSouClient(self._config)
            try:
                pansou.ensure_ready()
            except Exception as err:  # noqa: BLE001 - 端点不可用时整轮中止，只报一条
                raise RuntimeError(f"盘搜不可用：{err}") from err
            fbz = FbzClient(self._config)
            limit = int(self._config.get("max_items") or 20)
            processed = 0
            for item in subs:
                if stop.is_set():
                    errors.append("任务被中断")
                    break
                key = _sub_key(item)
                saved = state["items"].get(key) or {}
                if (saved.get("shareCode") and saved.get("status") not in ("expired", "removed")) or \
                        saved.get("status") in ("transferred", "submitted", "completed", "imported"):
                    stats["already"] += 1
                    continue
                if processed >= limit:
                    break
                processed += 1
                ladder = _keyword_ladder(item, bool(self._config.get("include_season")))
                if not ladder:
                    continue
                keyword = ladder[0]
                self._progress = f"搜索《{item.get('name')}》：{keyword}"
                stats["searched"] += 1
                candidates: List[dict] = []
                try:
                    candidates, keyword = _search_ladder(pansou, ladder)
                    stats["search_ok"] = stats.get("search_ok", 0) + 1
                except Exception as err:  # noqa: BLE001
                    stats["failed"] += 1
                    if not stats.get("search_ok"):
                        # 一条都没搜成，多半是盘搜地址不可用，整轮中止只报一次
                        errors.append(f"盘搜不可用，已中止本轮：{err}")
                        self._log("ERROR", f"盘搜不可用，已中止本轮：{err}")
                        break
                    errors.append(f"《{item.get('name')}》搜索失败：{err}")
                    self._log("WARN", f"搜索失败：《{item.get('name')}》：{err}")
                    continue
                ranked = _rank_candidates(
                    candidates, item,
                    bool(self._config.get("match_strict")),
                    bool(self._config.get("use_sub_rule")),
                )
                if not ranked:
                    stats["no_result"] += 1
                    rows.append(self._row(item, keyword, "无合适资源", f"{len(candidates)} 个候选均未通过匹配", ""))
                    self._log("INFO", f"《{item.get('name')}》：{len(candidates)} 个 115 候选均未通过匹配")
                    continue
                self._progress = f"入库《{item.get('name')}》"
                replace_mount_id = ""
                if saved.get("status") in ("expired", "removed") and saved.get("mountId"):
                    replace_mount_id = str(saved.get("mountId"))
                result = self._push_candidates(
                    fbz, item, ranked, state, stop,
                    replace_key=key if replace_mount_id else None,
                    replace_mount_id=replace_mount_id,
                )
                if result["ok"]:
                    stats["imported"] += 1
                    rows.append(self._row(item, keyword, "已入库", result["message"], result.get("shareCode") or ""))
                elif result["duplicated"]:
                    stats["duplicated"] += 1
                    rows.append(self._row(item, keyword, "已存在挂载", result["message"], result.get("shareCode") or ""))
                else:
                    stats["failed"] += 1
                    rows.append(self._row(item, keyword, "入库失败", result["message"], ""))
            self._save_state(state)
        except Exception as err:  # noqa: BLE001 - 隔离宿主任务
            errors.append(str(err))
            self._log("ERROR", f"搜索入库异常终止：{err}")
            logger.exception(f"盘搜订阅入库：搜索入库异常终止：{err}")
        finally:
            self._progress = ""
            stats["duration_seconds"] = round(time.time() - started, 1)
            stats["errors"] = len(errors)
            self._save_result({"finished_at": _now_text(), "mode": "sync", "stats": stats,
                              "rows": rows[:500], "errors": errors[:20]})
            lock.release()

        summary = (
            f"订阅 {stats['subscriptions']} 个，搜索 {stats['searched']} 个，"
            f"新入库 {stats['imported']} 个，已存在 {stats['duplicated'] + stats['already']} 个，"
            f"无资源 {stats['no_result']} 个，失败 {stats['failed']} 个"
        )
        self._log("INFO" if not errors else "WARN", f"搜索入库完成（{stats['duration_seconds']} 秒）：{summary}")
        self._notify("盘搜订阅入库完成", summary + (f"\n异常 {len(errors)} 条，详见插件日志" if errors else ""))

    # -- 失效巡检 ------------------------------------------------------

    def run_check(self) -> None:
        """巡检 FBZ 挂载，分享失效时重新搜索并换新链接。"""
        lock = self._sync_lock
        stop = self._stop_event
        if lock is None or stop is None:
            return
        if not lock.acquire(blocking=False):
            return
        started = time.time()
        stats: Dict[str, Any] = {"mounts": 0, "checked": 0, "managed": 0, "unmanaged": 0,
                                 "expired": 0, "replaced": 0, "failed": 0, "unknown": 0}
        rows: List[dict] = []
        errors: List[str] = []
        self._progress = "正在读取 FBZ 挂载"
        try:
            if not self._config.get("fbz_url") or not self._config.get("fbz_token"):
                raise RuntimeError("未配置 FBZ 地址或 API Token")
            fbz = FbzClient(self._config)
            mounts = fbz.mounts()
            items = mounts.get("items") or []
            stats["mounts"] = len(items)
            state = self._load_state()
            managed = {
                str(saved.get("shareCode") or ""): saved
                for saved in state["items"].values() if saved.get("shareCode")
            }
            baseline_keys = set(state["items"])
            now_ts = time.time()
            pansou = PanSouClient(self._config)
            try:
                pansou.ensure_ready()
            except Exception as err:  # noqa: BLE001 - 端点不可用时整轮中止，只报一条
                raise RuntimeError(f"盘搜不可用：{err}") from err
            subs: List[dict] = []
            subs_loaded = False
            for entry in items:
                if stop.is_set():
                    errors.append("任务被中断")
                    break
                code = str(entry.get("shareCode") or "")
                if not code:
                    continue
                stats["checked"] += 1
                saved = managed.get(code)
                if saved is not None:
                    key = str(saved.get("key") or _sub_key(saved))
                    stats["managed"] += 1
                else:
                    if not subs_loaded:
                        subs = self._load_subscriptions()
                        subs_loaded = True
                    key, saved = self._adopt_mount(entry, subs)
                    if saved is None:
                        stats["unmanaged"] += 1
                        if not _is_expired(entry, now_ts):
                            continue
                        stats["expired"] += 1
                        title, detail = _mount_title(entry)
                        rows.append({"title": title, "keyword": "", "action": "已失效·未纳管",
                                     "message": detail, "shareCode": code,
                                     "mountId": entry.get("mountId") or ""})
                        self._log("WARN", f"挂载 {code} 已失效但未纳入管理：{title}")
                        virtual = _virtual_subscription(entry)
                        if not self._config.get("replace_expired") or virtual is None:
                            continue
                        ladder = _keyword_ladder(virtual, bool(self._config.get("include_season")))
                        if not ladder:
                            continue
                        keyword = ladder[0]
                        try:
                            candidates, keyword = _search_ladder(pansou, ladder)
                            stats["search_ok"] = stats.get("search_ok", 0) + 1
                        except Exception as err:  # noqa: BLE001
                            stats["failed"] += 1
                            errors.append(f"未纳管《{title}》重搜失败：{err}")
                            self._log("WARN", f"未纳管《{title}》重搜失败：{err}")
                            continue
                        candidates = [c for c in candidates if c.get("shareCode") != code]
                        ranked = _rank_candidates(candidates, virtual, True, bool(self._config.get("use_sub_rule")))
                        if not ranked:
                            stats["failed"] += 1
                            rows.append({"title": title, "keyword": keyword, "action": "已失效·未纳管·重搜无资源",
                                         "message": f"{len(candidates)} 个候选均未通过匹配", "shareCode": ""})
                            continue
                        result = self._push_candidates(
                            fbz, virtual, ranked, state, stop,
                            replace_mount_id=str(entry.get("mountId") or ""),
                        )
                        if result["ok"]:
                            stats["replaced"] += 1
                            rows.append({"title": title, "keyword": keyword, "action": "已失效·未纳管·已换新链接",
                                         "message": result["message"], "shareCode": result.get("shareCode") or ""})
                        else:
                            stats["failed"] += 1
                            rows.append({"title": title, "keyword": keyword, "action": "已失效·未纳管·换链失败",
                                         "message": result["message"], "shareCode": ""})
                        continue
                    state["items"][key] = saved
                    stats["managed"] += 1
                    self._log("INFO", f"《{saved.get('title')}》挂载 {code} 不在记录里，已按 TMDB 反查订阅接管")
                expired = _is_expired(entry, now_ts)
                reason = str(entry.get("lastError") or entry.get("status") or "")
                saved["mountId"] = entry.get("mountId") or saved.get("mountId")
                saved["libraryId"] = entry.get("libraryId") or saved.get("libraryId")
                saved["checked_at"] = _now_text()
                if not expired:
                    saved["status"] = "mounted"
                    continue
                stats["expired"] += 1
                saved["status"] = "expired"
                saved["last_error"] = reason
                self._log("WARN", f"《{saved.get('title')}》分享 {code} 已失效（{reason}）")
                rows.append({
                    "title": saved.get("title") or "",
                    "keyword": saved.get("keyword") or "",
                    "action": "已失效",
                    "message": reason,
                    "shareCode": code,
                })
                if not self._config.get("replace_expired"):
                    continue
                item = self._record_to_subscription(saved)
                ladder = _keyword_ladder(item, bool(self._config.get("include_season")))
                old_keyword = str(saved.get("keyword") or "").strip()
                if old_keyword and old_keyword not in ladder:
                    ladder.insert(0, old_keyword)
                if not ladder:
                    stats["failed"] += 1
                    continue
                keyword = ladder[0]
                self._progress = f"重搜《{saved.get('title')}》"
                try:
                    candidates, keyword = _search_ladder(pansou, ladder)
                    stats["search_ok"] = stats.get("search_ok", 0) + 1
                except Exception as err:  # noqa: BLE001
                    stats["failed"] += 1
                    if not stats.get("search_ok"):
                        errors.append(f"盘搜不可用，已中止本轮：{err}")
                        self._log("ERROR", f"盘搜不可用，已中止本轮：{err}")
                        break
                    errors.append(f"《{saved.get('title')}》重搜失败：{err}")
                    continue
                candidates = [c for c in candidates if c.get("shareCode") != code]
                ranked = _rank_candidates(
                    candidates, item,
                    bool(self._config.get("match_strict")),
                    bool(self._config.get("use_sub_rule")),
                )
                if not ranked:
                    stats["failed"] += 1
                    rows.append({"title": saved.get("title") or "", "keyword": keyword,
                                 "action": "重搜无资源", "message": "候选均未通过匹配", "shareCode": ""})
                    continue
                result = self._push_candidates(
                    fbz, item, ranked, state, stop, replace_key=key,
                    replace_mount_id=str(entry.get("mountId") or saved.get("mountId") or ""),
                )
                if result["ok"]:
                    stats["replaced"] += 1
                    rows.append({"title": saved.get("title") or "", "keyword": keyword,
                                 "action": "已换新链接", "message": result["message"],
                                 "shareCode": result.get("shareCode") or ""})
                else:
                    stats["failed"] += 1
                    rows.append({"title": saved.get("title") or "", "keyword": keyword,
                                 "action": "换链接失败", "message": result["message"], "shareCode": ""})
            seen = {str(entry.get("shareCode") or "") for entry in items}
            for key, saved in state["items"].items():
                if key not in baseline_keys:
                    continue
                code = str(saved.get("shareCode") or "")
                if not code or code in seen or saved.get("status") == "expired":
                    continue
                saved["status"] = "expired"
                saved["last_error"] = "挂载已不存在"
                saved["checked_at"] = _now_text()
                stats["expired"] += 1
                rows.append({"title": saved.get("title") or "", "keyword": saved.get("keyword") or "",
                             "action": "已失效·挂载已不存在", "message": "FBZ 里找不到这个挂载",
                             "shareCode": code})
                self._log("WARN", f"《{saved.get('title')}》分享 {code} 已不在 FBZ 挂载列表")
            self._save_state(state)
        except Exception as err:  # noqa: BLE001
            errors.append(str(err))
            self._log("ERROR", f"失效巡检异常终止：{err}")
            logger.exception(f"盘搜订阅入库：失效巡检异常终止：{err}")
        finally:
            self._progress = ""
            stats["duration_seconds"] = round(time.time() - started, 1)
            self._save_result({"finished_at": _now_text(), "mode": "check", "stats": stats,
                              "rows": rows[:500], "errors": errors[:20]})
            lock.release()

        summary = (
            f"巡检 {stats['checked']} 项（插件纳管 {stats['managed']} 项，未纳管 {stats['unmanaged']} 项），"
            f"失效 {stats['expired']} 项，已换新链接 {stats['replaced']} 项，失败 {stats['failed']} 项"
        )
        self._log("INFO" if not errors else "WARN", f"失效巡检完成（{stats['duration_seconds']} 秒）：{summary}")
        if stats["expired"]:
            self._notify("盘搜订阅入库 · 分享失效", summary + (f"\n异常 {len(errors)} 条" if errors else ""))

    # -- 入库动作 ------------------------------------------------------

    def _push_candidates_transfer(
        self,
        item: dict,
        ranked: List[dict],
        state: dict,
        stop: threading.Event,
    ) -> Dict[str, Any]:
        """自动转存模式：用 115 Cookie 把候选分享转存进自己的 115 网盘。"""
        tries = int(self._config.get("max_candidates") or 3)
        used = state.get("used_codes") or {}
        notes: List[str] = []
        cloud = Cloud115Client(self._config)
        for candidate in ranked[:tries]:
            if stop.is_set():
                break
            code = candidate.get("shareCode") or ""
            link = _normalize_link(candidate.get("url") or "", candidate.get("password") or "")
            if not link or not code:
                continue
            owner = used.get(code)
            if owner and owner.get("key") != _sub_key(item):
                notes.append(f"{code} 已被其他订阅占用")
                continue
            try:
                result = cloud.transfer(link, str(candidate.get("password") or ""))
            except Exception as err:  # noqa: BLE001
                notes.append(f"{code} 转存失败：{err}")
                continue
            saved = int(result.get("savedCount") or 0)
            duplicated = int(result.get("duplicatedCount") or 0)
            if not saved and not duplicated:
                notes.append(f"{code} 转存未返回成功结果")
                continue
            key = _sub_key(item)
            entry = state["items"].get(key) or {}
            entry.update({
                "key": key,
                "sub_id": item.get("id"),
                "title": item.get("name"),
                "year": item.get("year"),
                "type": item.get("type"),
                "season": item.get("season"),
                "keyword": _build_keyword(item, bool(self._config.get("include_season"))),
                "shareCode": "",
                "code": code,
                "url": link,
                "note": candidate.get("note"),
                "source": "pansou-transfer",
                "status": "transferred",
                "savedCount": saved,
                "duplicatedCount": duplicated,
                "added_at": _now_text(),
                "checked_at": _now_text(),
                "score": candidate.get("score"),
                "reason": candidate.get("reason"),
            })
            entry.pop("last_error", None)
            state["items"][key] = entry
            state.setdefault("used_codes", {})[code] = {"key": key, "at": _now_text()}
            title = str(result.get("shareTitle") or candidate.get("note") or code)
            message = f"已转存 {saved} 个文件到 115 网盘：{title}" if saved else f"115 网盘已存在：{title}"
            self._log("INFO", f"《{item.get('name')}》自动转存 115：{title}（{saved} 新增 / {duplicated} 已存在）")
            return {"ok": True, "duplicated": False, "shareCode": code, "message": message}
        return {"ok": False, "duplicated": False, "shareCode": "",
                "message": "；".join(notes[:3]) or "没有可用候选"}

    def _push_candidates(
        self,
        fbz: FbzClient,
        item: dict,
        ranked: List[dict],
        state: dict,
        stop: threading.Event,
        replace_key: Optional[str] = None,
        replace_mount_id: str = "",
    ) -> Dict[str, Any]:
        """按排序依次尝试候选：预览通过就导入；换链时调用 FBZ 原生替换接口原地换，不新建挂载。"""
        if not replace_mount_id and str(self._config.get("auto_delivery") or "share") == "transfer":
            return self._push_candidates_transfer(item, ranked, state, stop)
        tries = int(self._config.get("max_candidates") or 3)
        used = state.get("used_codes") or {}
        notes: List[str] = []
        for candidate in ranked[:tries]:
            if stop.is_set():
                break
            code = candidate.get("shareCode") or ""
            link = _normalize_link(candidate.get("url") or "", candidate.get("password") or "")
            if not link or not code:
                continue
            owner = used.get(code)
            if owner and owner.get("key") != _sub_key(item):
                notes.append(f"{code} 已被其他订阅占用")
                continue
            try:
                preview = fbz.preview([link])
            except Exception as err:  # noqa: BLE001
                notes.append(f"{code} 预览失败：{err}")
                continue
            preview_item = self._first_item(preview)
            if not preview_item.get("ok"):
                notes.append(f"{code} 预览不通过：{preview_item.get('message') or preview_item.get('error') or ''}")
                continue
            if preview_item.get("shareState") not in (None, 1, "1"):
                notes.append(f"{code} 分享状态异常：{preview_item.get('shareState')}")
                continue
            if replace_mount_id:
                if preview_item.get("alreadyMounted"):
                    notes.append(f"{code} 已被其他挂载占用")
                    continue
                try:
                    replaced = fbz.replace_mount(replace_mount_id, link)
                except Exception as err:  # noqa: BLE001
                    notes.append(f"{code} 替换失败：{err}")
                    continue
                self._sleep(0.3)
                replaced = replaced if isinstance(replaced, dict) else {}
                mount_id = str(replaced.get("mountId") or replace_mount_id)
                self._record(state, item, candidate, link, mount_id,
                             str(replaced.get("libraryName") or ""), replace_key)
                state.setdefault("used_codes", {})[code] = {"key": _sub_key(item), "at": _now_text()}
                title = preview_item.get("shareTitle") or candidate.get("note") or ""
                return {"ok": True, "duplicated": False, "shareCode": code,
                        "message": f"已替换分享链接：{title}（{replaced.get('displayPath') or mount_id}）"}
            self._sleep(0.3)
            if preview_item.get("alreadyMounted"):
                mount_id = str(preview_item.get("existingMountId") or "")
                self._record(state, item, candidate, link, mount_id,
                             str(preview_item.get("existingLibraryName") or ""), replace_key)
                state.setdefault("used_codes", {})[code] = {"key": _sub_key(item), "at": _now_text()}
                return {"ok": False, "duplicated": True, "shareCode": code,
                        "message": f"FBZ 已有挂载（{preview_item.get('existingLibraryName') or mount_id}）"}
            try:
                imported = fbz.import_share([link])
            except Exception as err:  # noqa: BLE001
                notes.append(f"{code} 导入失败：{err}")
                continue
            self._sleep(0.3)
            imported_item = self._first_item(imported)
            status = str(imported_item.get("status") or "")
            if imported.get("failed"):
                notes.append(f"{code} 导入被拒：{imported_item.get('message') or status}")
                continue
            mount_id = str(imported_item.get("mountId") or "")
            self._record(state, item, candidate, link, mount_id,
                         str(imported.get("libraryName") or ""), replace_key)
            state.setdefault("used_codes", {})[code] = {"key": _sub_key(item), "at": _now_text()}
            title = preview_item.get("shareTitle") or candidate.get("note") or ""
            return {"ok": True, "duplicated": False, "shareCode": code,
                    "message": f"入库成功：{title}（{status or 'created'}）"}
        return {"ok": False, "duplicated": False, "shareCode": "",
                "message": "；".join(notes[:3]) or "没有可用候选"}

    @staticmethod
    def _first_item(payload: Any) -> dict:
        """取批量接口返回的第一项。"""
        if isinstance(payload, dict):
            items = payload.get("items") or []
            if isinstance(items, list) and items and isinstance(items[0], dict):
                return items[0]
            if "ok" in payload or "mountId" in payload:
                return payload
        return {}

    def _record(
        self,
        state: dict,
        item: dict,
        candidate: dict,
        link: str,
        mount_id: str,
        library_name: str,
        replace_key: Optional[str] = None,
    ) -> None:
        """把订阅与分享的对应关系写入状态。"""
        key = replace_key or _sub_key(item)
        entry = state["items"].get(key) or {}
        entry.update({
            "key": key,
            "sub_id": item.get("id"),
            "title": item.get("name"),
            "year": item.get("year"),
            "type": item.get("type"),
            "season": item.get("season"),
            "keyword": _build_keyword(item, bool(self._config.get("include_season"))),
            "shareCode": candidate.get("shareCode"),
            "url": link,
            "note": candidate.get("note"),
            "mountId": mount_id,
            "libraryName": library_name,
            "status": "mounted",
            "added_at": _now_text(),
            "checked_at": _now_text(),
            "score": candidate.get("score"),
            "reason": candidate.get("reason"),
        })
        entry.pop("last_error", None)
        if replace_key and replace_key != key and replace_key in state["items"]:
            old = state["items"][replace_key]
            old["status"] = "expired"
        state["items"][key] = entry
        self._log("INFO", f"《{item.get('name')}》入库 {candidate.get('shareCode')} → 挂载 {mount_id or '-'}")

    # -- 订阅读取 ------------------------------------------------------

    def _load_subscriptions(self) -> List[dict]:
        """逐页读取订阅，只保留需要处理的轻量字段。"""
        rows: List[dict] = []
        try:
            for page in range(1, MAX_SUBSCRIPTION_PAGES + 1):
                result = queries.list_subscriptions(page={"page": page, "count": SUBSCRIPTION_PAGE_SIZE})
                for item in result.items or []:
                    state = _plain(getattr(item, "state", "")).upper()
                    if state == "S":
                        continue
                    mtype = _plain(getattr(item, "type", ""))
                    if mtype and mtype not in ("电影", "电视剧"):
                        continue
                    rows.append({
                        "id": getattr(item, "id", None),
                        "name": _plain(getattr(item, "name", "")),
                        "year": _plain(getattr(item, "year", "")),
                        "type": mtype,
                        "media_source": _plain(getattr(item, "media_source", "")) or "tmdb",
                        "media_id": _plain(getattr(item, "media_id", "")),
                        "season": _parse_int(getattr(item, "season", None)),
                        "state": state,
                        "include": _plain(getattr(item, "include", "")),
                        "exclude": _plain(getattr(item, "exclude", "")),
                        "resolution": _plain(getattr(item, "resolution", "")),
                    })
                if not getattr(result, "has_next", False):
                    break
        except Exception as err:  # noqa: BLE001
            logger.warning(f"盘搜订阅入库：读取订阅失败：{err}")
            self._log("WARN", f"读取订阅失败：{err}")
        return rows

    @staticmethod
    def _record_to_subscription(saved: dict) -> dict:
        """把状态记录还原成订阅结构，供重搜使用。"""
        parts = str(saved.get("key") or "").split(":")
        source = parts[0] if parts and parts[0] else "tmdb"
        media_id = parts[1] if len(parts) > 1 else ""
        return {
            "id": saved.get("sub_id"),
            "name": saved.get("title") or "",
            "year": saved.get("year") or "",
            "type": saved.get("type") or "",
            "media_source": source,
            "media_id": media_id,
            "season": saved.get("season"),
            "state": "R",
        }

    def _adopt_mount(self, entry: dict, subs: List[dict]) -> Tuple[Optional[str], Optional[dict]]:
        """按 displayPath 里的 tmdbid 反查订阅，把不是插件挂的挂载接管进记录。"""
        tmdbid, _, title = _parse_display_path(entry.get("displayPath") or "")
        if not tmdbid:
            return None, None
        target = None
        if tmdbid:
            target = next(
                (sub for sub in subs if str(sub.get("media_id") or "") == tmdbid), None
            )
        if target is None:
            target = _match_sub_by_title(subs, title, "")
        if target is None:
            return None, None
        key = _sub_key(target)
        saved = {
            "key": key,
            "sub_id": target.get("id"),
            "title": target.get("name") or title,
            "year": target.get("year"),
            "type": target.get("type"),
            "season": target.get("season"),
            "keyword": _build_keyword(target, bool(self._config.get("include_season"))),
            "shareCode": entry.get("shareCode"),
            "url": "",
            "note": entry.get("displayPath"),
            "mountId": entry.get("mountId"),
            "libraryName": entry.get("libraryName"),
            "status": "mounted",
            "added_at": _now_text(),
            "checked_at": _now_text(),
            "reason": "由 FBZ 挂载反查订阅接管（原挂载不是本插件创建）",
        }
        return key, saved

    # -- 数据与日志 ----------------------------------------------------

    def _state_path(self):
        return self.get_data_path() / STATE_FILE

    def _load_state(self) -> dict:
        """读取映射文件；损坏时重建。"""
        path = self._state_path()
        try:
            with self._state_lock:
                if path.exists():
                    return json.loads(path.read_text(encoding="utf-8")) or {"items": {}, "used_codes": {}}
        except (OSError, ValueError) as err:
            logger.warning(f"盘搜订阅入库：状态文件读取失败，将重建：{err}")
        return {"items": {}, "used_codes": {}}

    def _save_state(self, state: dict) -> None:
        """原子写入映射文件。"""
        path = self._state_path()
        try:
            with self._state_lock:
                path.parent.mkdir(parents=True, exist_ok=True)
                tmp = path.with_suffix(".tmp")
                tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
                tmp.replace(path)
        except OSError as err:
            logger.warning(f"盘搜订阅入库：状态文件写入失败：{err}")

    def _save_result(self, result: dict) -> None:
        """保存最近一次运行摘要供详情页展示。"""
        path = self.get_data_path() / RESULT_FILE
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
            tmp.replace(path)
        except OSError as err:
            logger.warning(f"盘搜订阅入库：结果写入失败：{err}")

    def _load_result(self) -> Optional[dict]:
        """读取最近一次运行摘要。"""
        path = self.get_data_path() / RESULT_FILE
        try:
            if path.exists():
                return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return None

    def _save_manual(self, result: dict) -> None:
        """保存最近一次手动搜索结果。"""
        path = self.get_data_path() / MANUAL_FILE
        try:
            with self._state_lock:
                path.parent.mkdir(parents=True, exist_ok=True)
                tmp = path.with_suffix(".tmp")
                tmp.write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
                tmp.replace(path)
        except OSError as err:
            logger.warning(f"盘搜订阅入库：手动搜索结果写入失败：{err}")

    def _load_manual(self) -> Optional[dict]:
        """读取最近一次手动搜索结果。"""
        path = self.get_data_path() / MANUAL_FILE
        try:
            with self._state_lock:
                if path.exists():
                    return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return None

    def _row(self, item: dict, keyword: str, action: str, message: str, share_code: str) -> dict:
        """生成详情页表格行。"""
        return {
            "title": item.get("name") or "",
            "keyword": keyword,
            "action": action,
            "message": message,
            "shareCode": share_code,
        }

    def _log(self, level: str, message: str) -> None:
        """写入宿主日志与插件日志文件。"""
        line = f"[{datetime.now().strftime('%m-%d %H:%M:%S')}] {level} {message}"
        if level == "ERROR":
            logger.error(f"盘搜订阅入库：{message}")
        elif level == "WARN":
            logger.warning(f"盘搜订阅入库：{message}")
        else:
            logger.info(f"盘搜订阅入库：{message}")
        try:
            with self._log_lock:
                path = self.get_data_path() / LOG_FILE
                path.parent.mkdir(parents=True, exist_ok=True)
                lines: List[str] = []
                if path.exists():
                    lines = path.read_text(encoding="utf-8").splitlines()
                lines.append(line)
                if len(lines) > MAX_LOG_LINES:
                    lines = lines[-MAX_LOG_LINES:]
                path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        except OSError:
            pass

    def _read_logs(self, limit: int) -> List[str]:
        """读取最近若干条日志。"""
        path = self.get_data_path() / LOG_FILE
        try:
            if not path.exists():
                return []
            lines = path.read_text(encoding="utf-8").splitlines()
            return lines[-limit:]
        except OSError:
            return []

    # -- 调度与通知 ----------------------------------------------------

    def _queue_job(self, job_id: str, func, name: str) -> bool:
        """把任务交给宿主调度器执行一次。"""
        queued = scheduler_sdk.add_plugin_once_job(
            self.__class__.__name__, job_id, func, name, delay_seconds=3
        )
        if not queued:
            logger.warning("盘搜订阅入库：调度器未运行，无法加入一次性任务")
        return bool(queued)

    def _is_running(self) -> bool:
        """是否有任务正在执行。"""
        lock = self._sync_lock
        if lock is None:
            return False
        if lock.acquire(blocking=False):
            lock.release()
            return False
        return True

    def _notify(self, title: str, text: str) -> None:
        """通过 MoviePilot 原生通知渠道发送消息。"""
        if not self._config.get("notify"):
            return
        try:
            self.post_message(title=title, text=text)
        except Exception as err:  # noqa: BLE001 - 通知失败不影响主流程
            logger.warning(f"盘搜订阅入库：发送通知失败：{err}")

    @staticmethod
    def _sleep(seconds: float) -> None:
        """简单节流，避免连续打满外部接口。"""
        time.sleep(seconds)
