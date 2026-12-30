"""盘搜订阅入库插件单测：用桩模块替代 MoviePilot 宿主，覆盖匹配、链接规范化与入库/换链闭环。"""

from __future__ import annotations

import json
import sys
import tempfile
import time
import types
import unittest
from pathlib import Path


def _install_host_stubs() -> None:
    """在没有 MoviePilot 宿主的环境里注入最小桩模块。"""
    if "app.sdk.plugin" in sys.modules:
        return
    app = types.ModuleType("app")
    schemas = types.ModuleType("app.schemas")
    sdk = types.ModuleType("app.sdk")

    class Response:  # noqa: D401 - 桩
        def __init__(self, success=False, message="", data=None):
            self.success = success
            self.message = message
            self.data = data or {}

    schemas.Response = Response

    logging_mod = types.ModuleType("app.sdk.logging")

    class _Logger:
        def info(self, *args, **kwargs):
            pass

        warning = error = debug = exception = info

    logging_mod.logger = _Logger()

    plugin_mod = types.ModuleType("app.sdk.plugin")

    class _PluginBase:
        def __init__(self):
            self._data_dir = None

        def get_data_path(self) -> Path:
            if self._data_dir is None:
                self._data_dir = Path(tempfile.mkdtemp())
            return self._data_dir

        def update_config(self, config):
            self._config = config

        def post_message(self, **kwargs):
            pass

    plugin_mod._PluginBase = _PluginBase

    scheduler_mod = types.ModuleType("app.sdk.scheduler")
    scheduler_mod.add_plugin_once_job = lambda *a, **k: True
    scheduler_mod.remove_plugin_once_job = lambda *a, **k: True

    queries_mod = types.ModuleType("app.sdk.queries")
    queries_mod._SUBS = []

    class _Page:
        def __init__(self, items, has_next):
            self.items = items
            self.has_next = has_next

    def list_subscriptions(page=None):
        page = page or {}
        size = int(page.get("count") or 200)
        index = int(page.get("page") or 1)
        chunk = queries_mod._SUBS[(index - 1) * size: index * size]
        return _Page(chunk, index * size < len(queries_mod._SUBS))

    queries_mod.list_subscriptions = list_subscriptions

    apscheduler = types.ModuleType("apscheduler")
    triggers = types.ModuleType("apscheduler.triggers")
    cron = types.ModuleType("apscheduler.triggers.cron")

    class CronTrigger:
        def __init__(self, expression):
            self.expression = expression

        @classmethod
        def from_crontab(cls, expression):
            return cls(expression)

    cron.CronTrigger = CronTrigger

    sys.modules.update({
        "app": app,
        "app.schemas": schemas,
        "app.sdk": sdk,
        "app.sdk.logging": logging_mod,
        "app.sdk.plugin": plugin_mod,
        "app.sdk.scheduler": scheduler_mod,
        "app.sdk.queries": queries_mod,
        "apscheduler": apscheduler,
        "apscheduler.triggers": triggers,
        "apscheduler.triggers.cron": cron,
    })
    app.schemas = schemas
    app.sdk = sdk


_install_host_stubs()

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))

import pansoufbz as plugin_module  # noqa: E402
from pansoufbz import page as page_module  # noqa: E402

import app.sdk.queries as queries_stub  # noqa: E402


class _Sub:
    def __init__(self, **kwargs):
        self.__dict__.update(kwargs)


CONFIG = {
    "enabled": True,
    "notify": False,
    "cron_search": "",
    "cron_check": "",
    "pansou_url": "http://pansou.local:8888",
    "fbz_url": "http://fbz.local:8888",
    "fbz_token": "token",
    "max_candidates": 3,
    "max_items": 5,
    "match_strict": True,
    "include_season": True,
    "use_sub_rule": True,
    "min_score": 4,
    "replace_expired": True,
}


def _fake_api(calls, search_results, mounts_rounds):
    """构造按 URL 分发的假接口。"""
    def _request(method, url, timeout=20, headers=None, payload=None, proxy=""):
        calls.append((method, url, payload))
        if url.endswith("/api/health"):
            return {"status": "ok", "plugins": ["pansearch"]}
        if url.endswith("/api/search"):
            results = search_results.pop(0) if search_results else []
            return {"code": 0, "message": "success",
                    "data": {"total": len(results), "merged_by_type": {"115": results}}}
        if url.endswith("/mounts"):
            return {"items": mounts_rounds.pop(0) if mounts_rounds else []}
        if url.endswith("/preview-batch"):
            link = payload["links"][0]
            return {"items": [{"ok": True, "normalizedUrl": link,
                               "shareCode": plugin_module._share_code_from_url(link),
                               "shareState": 1, "shareTitle": "示例剧", "alreadyMounted": False}]}
        if "/mounts/" in url and url.endswith("/replace"):
            mount_id = url.rsplit("/mounts/", 1)[1].rsplit("/replace", 1)[0]
            code = plugin_module._share_code_from_url(payload["link"])
            return {"mountId": mount_id, "shareCode": code, "status": "idle",
                    "displayPath": f"115分享://{code} (示例剧 (2024))"}
        if url.endswith("/import-batch"):
            code = plugin_module._share_code_from_url(payload["links"][0])
            return {"created": 1, "duplicates": [], "failed": [],
                    "items": [{"mountId": f"m-{code}", "shareCode": code, "status": "created"}],
                    "libraryName": "115 分享"}
        raise AssertionError(url)

    return _request


class TestHelpers(unittest.TestCase):
    def test_share_code(self):
        self.assertEqual(
            plugin_module._share_code_from_url("https://115cdn.com/s/swl7kv63zm6?password=RB4K"),
            "swl7kv63zm6",
        )
        self.assertEqual(plugin_module._share_code_from_url("https://115.com/s/abcd1234"), "abcd1234")

    def test_normalize_link(self):
        self.assertTrue(plugin_module._normalize_link("115.com/s/x1", "pwd").endswith("/s/x1?password=pwd"))
        self.assertTrue(plugin_module._normalize_link("https://115cdn.com/s/x1?password=a", "b").endswith("?password=a"))

    def test_keyword(self):
        self.assertEqual(
            plugin_module._build_keyword({"name": "示例剧", "year": "2024", "type": "电视剧", "season": 2}, True),
            "示例剧 S02",
        )
        self.assertEqual(
            plugin_module._build_keyword({"name": "示例电影", "year": "2024", "type": "电影"}, True),
            "示例电影",
        )

    def test_extract_115(self):
        wrapped = {"code": 0, "data": {"merged_by_type": {"115": [
            {"url": "https://115.com/s/aaa111", "password": "1111", "note": "n"}]}}}
        items = plugin_module._extract_115(wrapped)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["shareCode"], "aaa111")
        plain = {"results": [{"title": "示例剧", "links": [
            {"type": "115", "url": "https://115.com/s/bbb222", "password": "2"}]}]}
        self.assertEqual(plugin_module._extract_115(plain)[0]["shareCode"], "bbb222")

    def test_score_filters(self):
        sub = {"name": "示例剧", "year": "2024", "type": "电视剧", "season": 2,
               "include": "", "exclude": "", "resolution": ""}
        candidates = [
            {"note": "示例剧 2024 S02 完结 2160p 合集", "shareCode": "c3",
             "datetime": "2026-12-20T00:00:00Z"},
            {"note": "别的剧 2024 S02", "shareCode": "c1", "datetime": ""},
            {"note": "示例剧 2023 S01", "shareCode": "c2", "datetime": ""},
        ]
        ranked = plugin_module._rank_candidates(candidates, sub, True, True)
        self.assertEqual([row["shareCode"] for row in ranked], ["c3"])

    def test_tmdb_year_and_alias(self):
        sub = {"name": "悲惨世界", "year": "2026", "type": "电影",
               "include": "", "exclude": "", "resolution": ""}
        meta = {"names": {"悲惨世界", "孤星泪", "Les Misérables"}, "year": "2026"}
        self.assertIsNone(plugin_module._score_candidate(
            {"note": "悲惨世界 2012 1080p 内封中字"}, sub, True, True, meta)[0])
        self.assertIsNone(plugin_module._score_candidate(
            {"note": "悲惨世界 1080p 内封中字"}, sub, True, True, meta)[0])
        score, reason = plugin_module._score_candidate(
            {"note": "悲惨世界 2026 2160p 内封中字"}, sub, True, True, meta)
        self.assertIsNotNone(score)
        self.assertIn("2026", reason)
        score, reason = plugin_module._score_candidate(
            {"note": "孤星泪 2026 1080p"}, sub, True, True, meta)
        self.assertIsNotNone(score)
        self.assertIn("孤星泪", reason)
        # 未标年份在非严格模式下仍按标题放行
        self.assertIsNotNone(plugin_module._score_candidate(
            {"note": "悲惨世界 1080p"}, sub, False, True, meta)[0])

    def test_parse_display_path(self):
        tmdbid, year, title = plugin_module._parse_display_path(
            "115分享://swl7ckn36jl (不为人知的故事 (2026) [tmdbid=292044])")
        self.assertEqual(tmdbid, "292044")
        self.assertEqual(year, "2026")
        self.assertEqual(title, "不为人知的故事")

    def test_is_expired_with_last_error_under_idle(self):
        now = time.time()
        self.assertTrue(plugin_module._is_expired(
            {"status": "idle", "lastError": "分享已取消", "expiredAt": None}, now))
        self.assertTrue(plugin_module._is_expired(
            {"status": "share_expired", "lastError": None, "expiredAt": None}, now))
        self.assertFalse(plugin_module._is_expired(
            {"status": "idle", "lastError": None, "expiredAt": None}, now))

    def test_clean_mount_title(self):
        self.assertEqual(plugin_module._clean_mount_title("凡人修仙传.S01E205.2160p.WEB-DL.H265.AAC.mp4"),
                         "凡人修仙传")
        self.assertEqual(plugin_module._clean_mount_title("不为人知的故事"), "不为人知的故事")

    def test_match_sub_by_title(self):
        subs = [{"name": "示例剧", "year": "2024", "media_id": "1234"}]
        self.assertIsNotNone(plugin_module._match_sub_by_title(subs, "示例剧.S01E205.1080p.mp4", ""))
        self.assertIsNone(plugin_module._match_sub_by_title(subs, "别的剧", ""))

    def test_virtual_exact_title_requires_prefix(self):
        item = {"name": "陌生剧", "year": "2025", "type": "", "media_source": "",
                "media_id": "", "season": None, "exact_title": True}
        self.assertIsNone(plugin_module._score_candidate(
            {"note": "新版陌生剧 2025 1080p"}, item, True, True, None)[0])
        self.assertIsNotNone(plugin_module._score_candidate(
            {"note": "陌生剧 2025 1080p 内封字幕"}, item, True, True, None)[0])

    def test_newer_first_on_tie(self):
        sub = {"name": "示例剧", "year": "2024", "type": "电视剧",
               "include": "", "exclude": "", "resolution": ""}
        candidates = [
            {"note": "示例剧 2024 1080p", "shareCode": "old", "datetime": "2025-01-01T00:00:00Z"},
            {"note": "示例剧 2024 1080p 合集", "shareCode": "new", "datetime": "2026-12-20T00:00:00Z"},
        ]
        ranked = plugin_module._rank_candidates(candidates, sub, True, True)
        self.assertEqual([row["shareCode"] for row in ranked][0], "new")

    def test_keyword_ladder(self):
        item = {"name": "示例剧", "type": "电视剧", "season": 2}
        self.assertEqual(plugin_module._keyword_ladder(item, True), ["示例剧 S02", "示例剧"])
        self.assertEqual(
            plugin_module._keyword_ladder({"name": "示例电影", "type": "电影"}, True), ["示例电影"])

    def test_split_endpoints(self):
        self.assertEqual(
            plugin_module._split_endpoints("https://a.com, b:8888\nhttp://c:80/"),
            ["https://a.com", "http://b:8888", "http://c:80"],
        )
        self.assertEqual(plugin_module._split_endpoints(""), [])

    def test_expired(self):
        self.assertTrue(plugin_module._is_expired({"status": "expired"}, time.time()))
        self.assertTrue(plugin_module._is_expired(
            {"status": "idle", "expiredAt": int(time.time()) - 60}, time.time()))
        self.assertFalse(plugin_module._is_expired(
            {"status": "idle", "expiredAt": -1, "lastError": ""}, time.time()))


class TestEndpoints(unittest.TestCase):
    def test_failover(self):
        calls = []

        def fake(method, url, timeout=20, headers=None, payload=None, proxy=""):
            calls.append((url, proxy))
            if "blocked" in url:
                raise plugin_module._HttpError("被网关拦截（HTTP 403）")
            return {"code": 0, "data": {"merged_by_type": {"115": [
                {"url": "https://115.com/s/ok1234", "password": "", "note": "示例剧 2024"}]}}}

        plugin_module._request_json = fake
        client = plugin_module.PanSouClient({
            "pansou_url": "http://blocked:1, http://good:2", "pansou_proxy": "http://proxy:7890",
        })
        self.assertEqual(client.endpoints, ["http://blocked:1", "http://good:2"])
        hits = client.search_115("示例剧")
        self.assertEqual(hits[0]["shareCode"], "ok1234")
        self.assertEqual(client.base, "http://good:2")
        self.assertTrue(all(proxy == "http://proxy:7890" for _, proxy in calls))

    def test_all_fail_message(self):
        def fake(*args, **kwargs):
            raise plugin_module._HttpError("boom")

        plugin_module._request_json = fake
        client = plugin_module.PanSouClient({"pansou_url": "http://a:1, http://b:2"})
        with self.assertRaises(plugin_module._HttpError) as ctx:
            client.search_115("kw")
        self.assertIn("所有盘搜地址都不可用", str(ctx.exception))


class TestFlow(unittest.TestCase):
    def setUp(self):
        queries_stub._SUBS = [_Sub(id=1, name="示例剧", year="2024", type="电视剧",
                                   media_source="tmdb", media_id="42", season=2, state="R",
                                   include="", exclude="", resolution="")]
        self.calls = []

    def test_sync_then_replace(self):
        first = [{"url": "https://115cdn.com/s/aaa111", "password": "1111",
                  "note": "示例剧 2024 S02 2160p 合集", "datetime": "2026-12-20T00:00:00Z"}]
        second = [{"url": "https://115cdn.com/s/bbb222", "password": "2222",
                   "note": "示例剧 2024 S02 1080p 合集", "datetime": "2026-12-25T00:00:00Z"}]
        broken = [{"mountId": "m-1", "shareCode": "aaa111", "status": "expired",
                   "lastError": "分享已失效", "expiredAt": -1},
                  {"mountId": "m-2", "shareCode": "bbb222", "status": "idle", "expiredAt": -1}]
        plugin_module._request_json = _fake_api(self.calls, [first, second], [broken])

        plugin = plugin_module.PanSouFBZ()
        plugin.init_plugin(dict(CONFIG))
        plugin.run_sync()

        state = json.loads((plugin.get_data_path() / plugin_module.STATE_FILE).read_text(encoding="utf-8"))
        item = state["items"]["tmdb:42:2"]
        self.assertEqual(item["shareCode"], "aaa111")
        self.assertEqual(item["status"], "mounted")

        plugin.run_check()
        state = json.loads((plugin.get_data_path() / plugin_module.STATE_FILE).read_text(encoding="utf-8"))
        item = state["items"]["tmdb:42:2"]
        self.assertEqual(item["shareCode"], "bbb222")
        self.assertEqual(item["status"], "mounted")

        result = json.loads((plugin.get_data_path() / plugin_module.RESULT_FILE).read_text(encoding="utf-8"))
        self.assertEqual(result["stats"]["replaced"], 1)
        self.assertEqual(state["items"]["tmdb:42:2"]["mountId"], "m-1")
        replace_calls = [c for c in self.calls if str(c[1]).endswith("/mounts/m-1/replace")]
        self.assertEqual(len(replace_calls), 1)
        self.assertEqual(replace_calls[0][0], "POST")
        self.assertEqual(replace_calls[0][2], {"link": "https://115cdn.com/s/bbb222?password=2222"})
        # 换链只调替换接口，不再走 import-batch 新建挂载
        self.assertEqual(len([c for c in self.calls if str(c[1]).endswith("/import-batch")]), 1)

    def test_check_adopts_foreign_mount(self):
        first = [{"url": "https://115cdn.com/s/ccc333", "password": "3333",
                  "note": "示例剧 2024 S02 2160p 合集", "datetime": "2026-12-20T00:00:00Z"}]
        mounts = [{"mountId": "m-9", "shareCode": "swl7ckn36jl", "status": "idle",
                   "lastError": "分享已取消", "expiredAt": None,
                   "displayPath": "115分享://swl7ckn36jl (示例剧 (2024) [tmdbid=42])"},
                  {"mountId": "m-10", "shareCode": "other999", "status": "idle",
                   "lastError": None, "expiredAt": None,
                   "displayPath": "115分享://other999 (别人的片 (2020) [tmdbid=999])"}]
        plugin_module._request_json = _fake_api(self.calls, [first], [mounts])
        plugin = plugin_module.PanSouFBZ()
        plugin.init_plugin(dict(CONFIG))
        plugin.run_check()
        state = json.loads((plugin.get_data_path() / plugin_module.STATE_FILE).read_text(encoding="utf-8"))
        self.assertEqual(state["items"]["tmdb:42:2"]["shareCode"], "ccc333")
        result = json.loads((plugin.get_data_path() / plugin_module.RESULT_FILE).read_text(encoding="utf-8"))
        self.assertEqual(result["stats"]["checked"], 2)
        self.assertEqual(result["stats"]["managed"], 1)
        self.assertEqual(result["stats"]["unmanaged"], 1)
        self.assertEqual(result["stats"]["replaced"], 1)

    def test_unmanaged_expired_retry(self):
        first = [{"url": "https://115cdn.com/s/ddd444", "password": "4444",
                  "note": "陌生剧 2025 1080p 内封字幕", "datetime": "2026-12-20T00:00:00Z"}]
        mounts = [{"mountId": "m-77", "shareCode": "lost777", "status": "idle",
                   "lastError": "分享已取消", "expiredAt": None,
                   "displayPath": "115分享://lost777 (陌生剧 (2025) [tmdbid=999])"}]
        plugin_module._request_json = _fake_api(self.calls, [first], [mounts])
        plugin = plugin_module.PanSouFBZ()
        plugin.init_plugin(dict(CONFIG))
        plugin.run_check()
        result = json.loads((plugin.get_data_path() / plugin_module.RESULT_FILE).read_text(encoding="utf-8"))
        self.assertEqual(result["stats"]["unmanaged"], 1)
        self.assertEqual(result["stats"]["expired"], 1)
        self.assertEqual(result["stats"]["replaced"], 1)
        state = json.loads((plugin.get_data_path() / plugin_module.STATE_FILE).read_text(encoding="utf-8"))
        self.assertIn("ddd444", [v.get("shareCode") for v in state["items"].values()])
        self.assertTrue(any(str(c[1]).endswith("/mounts/m-77/replace") for c in self.calls))
        self.assertFalse(any(str(c[1]).endswith("/import-batch") for c in self.calls))

    def test_abort_when_endpoint_blocked(self):
        def fake(method, url, timeout=20, headers=None, payload=None, proxy=""):
            raise plugin_module._HttpError("被网关拦截（HTTP 403）")

        plugin_module._request_json = fake
        plugin = plugin_module.PanSouFBZ()
        plugin.init_plugin(dict(CONFIG, notify=False))
        plugin.run_sync()
        result = json.loads((plugin.get_data_path() / plugin_module.RESULT_FILE).read_text(encoding="utf-8"))
        self.assertEqual(len(result["errors"]), 1)
        self.assertIn("盘搜不可用", result["errors"][0])
        self.assertFalse((plugin.get_data_path() / plugin_module.STATE_FILE).exists()
                         and json.loads((plugin.get_data_path() / plugin_module.STATE_FILE).read_text())["items"])

    def test_form_and_page(self):
        plugin = plugin_module.PanSouFBZ()
        plugin.init_plugin(dict(CONFIG))
        form, defaults = plugin.get_form()
        json.dumps(form)
        self.assertTrue(form)
        self.assertIn("enabled", defaults)
        self.assertIn("manual_keyword", defaults)
        json.dumps(plugin.get_page())


class TestManualSearch(unittest.TestCase):
    def setUp(self):
        self.queue_calls = []
        self._orig_add = plugin_module.scheduler_sdk.add_plugin_once_job

        def fake_add(plugin_id, job_id, func, name, delay_seconds=3):
            self.queue_calls.append(job_id)
            return True

        plugin_module.scheduler_sdk.add_plugin_once_job = fake_add

    def tearDown(self):
        plugin_module.scheduler_sdk.add_plugin_once_job = self._orig_add

    def test_manual_search_returns_links_and_page_copy(self):
        seen = {}

        def fake(method, url, timeout=20, headers=None, payload=None, proxy=""):
            seen["payload"] = payload
            return {"code": 0, "data": {"merged_by_type": {"115": [
                {"url": "https://115cdn.com/s/manual01", "password": "AB12",
                 "note": "手动剧 2026 1080p 全集", "datetime": "2026-12-29T00:00:00Z"},
                {"url": "https://115.com/s/manual02", "password": "",
                 "note": "手动剧 2026 4K", "datetime": "2026-12-28T00:00:00Z"},
            ]}}}

        plugin_module._request_json = fake
        plugin = plugin_module.PanSouFBZ()
        plugin.init_plugin(dict(CONFIG, manual_keyword="手动剧"))
        self.assertIn(plugin_module.MANUAL_JOB_ID, self.queue_calls)
        resp = plugin.api_manual_search()
        self.assertTrue(resp.success)
        self.assertIn("2", resp.message)
        self.assertEqual(seen["payload"]["kw"], "手动剧")
        data = json.loads((plugin.get_data_path() / plugin_module.MANUAL_FILE).read_text(encoding="utf-8"))
        self.assertEqual(data["count"], 2)
        self.assertEqual(data["items"][0]["url"], "https://115cdn.com/s/manual01?password=AB12")
        self.assertEqual(data["items"][0]["password"], "AB12")
        # 详情页渲染：链接与复制按钮都要出现，且 HTML 可被 JSON 序列化
        page = plugin.get_page()
        raw = json.dumps(page, ensure_ascii=False)
        self.assertIn("manual01?password=AB12", raw)
        self.assertIn("复制", raw)
        self.assertIn("手动剧 2026 1080p 全集", raw)

    def test_manual_search_without_keyword(self):
        plugin = plugin_module.PanSouFBZ()
        plugin.init_plugin(dict(CONFIG))
        resp = plugin.api_manual_search()
        self.assertFalse(resp.success)
        self.assertIn("关键词", resp.message)

    def test_manual_search_error_saved(self):
        def fake(method, url, timeout=20, headers=None, payload=None, proxy=""):
            raise plugin_module._HttpError("被网关拦截（HTTP 403）")

        plugin_module._request_json = fake
        plugin = plugin_module.PanSouFBZ()
        plugin.init_plugin(dict(CONFIG, manual_keyword="坏掉的"))
        resp = plugin.api_manual_search()
        self.assertFalse(resp.success)
        self.assertIn("手动搜索失败", resp.message)
        data = json.loads((plugin.get_data_path() / plugin_module.MANUAL_FILE).read_text(encoding="utf-8"))
        self.assertEqual(data["keyword"], "坏掉的")
        self.assertIn("被网关拦截", data["error"])

    def test_same_keyword_not_requeued(self):
        def fake(method, url, timeout=20, headers=None, payload=None, proxy=""):
            return {"code": 0, "data": {"merged_by_type": {"115": [
                {"url": "https://115.com/s/onlyone", "password": "", "note": "单条"}]}}}

        plugin_module._request_json = fake
        plugin = plugin_module.PanSouFBZ()
        plugin.init_plugin(dict(CONFIG, manual_keyword="只搜一次"))
        plugin.run_manual_search()
        self.queue_calls.clear()
        # 同一关键词再次保存，不重复自动搜索
        plugin.init_plugin(dict(CONFIG, manual_keyword="只搜一次"))
        self.assertNotIn(plugin_module.MANUAL_JOB_ID, self.queue_calls)
        # 换关键词则自动搜一次
        plugin.init_plugin(dict(CONFIG, manual_keyword="换个名字"))
        self.assertIn(plugin_module.MANUAL_JOB_ID, self.queue_calls)

    def test_copy_html_escapes_link(self):
        html = page_module._copy_link_html("https://115.com/s/x?a=1&b=\"2\"")
        self.assertIn("&amp;b=&quot;2&quot;", html)
        self.assertIn("navigator.clipboard", html)


class TestSidebarAndPush(unittest.TestCase):
    def _plugin(self, **extra):
        plugin = plugin_module.PanSouFBZ()
        plugin.init_plugin(dict(CONFIG, **extra))
        return plugin

    def test_vue_render_mode_and_sidebar_nav(self):
        plugin = self._plugin()
        self.assertEqual(plugin.get_render_mode(), ("vue", "dist/assets"))
        navs = plugin.get_sidebar_nav()
        self.assertEqual(len(navs), 1)
        self.assertEqual(navs[0]["nav_key"], "main")
        self.assertEqual(navs[0]["title"], "盘搜搜索")
        self.assertEqual(navs[0]["icon"], "mdi-magnify")

    def test_manual_result_returns_latest(self):
        plugin = self._plugin()
        plugin._save_manual({"keyword": "结果页", "count": 1, "items": [{"url": "https://115.com/s/abc"}], "error": ""})
        resp = plugin.api_manual_result()
        self.assertTrue(resp.success)
        self.assertEqual(resp.data["keyword"], "结果页")
        self.assertEqual(resp.data["items"][0]["url"], "https://115.com/s/abc")
        self.assertFalse(resp.data["cloud115Configured"])

    def test_push_transfer_uses_cloud115_cookie_and_target(self):
        plugin = self._plugin(
            cloud115_cookie="UID=12345_A1; CID=abcdef; SEID=secret; KID=k1",
            cloud115_target_cid="67890",
        )
        calls = []

        def fake_request(_self, method, path, params=None, form=None):
            calls.append((method, path, params, form))
            if path == "/share/snap":
                return {"state": True, "data": {"count": 2, "list": [
                    {"fid": "f1", "n": "剧01.mp4"}, {"cid": "d1", "n": "附加"},
                ]}}
            return {"state": True}

        original = plugin_module.Cloud115Client._request
        plugin_module.Cloud115Client._request = fake_request
        try:
            resp = plugin.api_push(url="https://115cdn.com/s/swabc123?password=pw12", password="pw12", mode="transfer")
        finally:
            plugin_module.Cloud115Client._request = original
        self.assertTrue(resp.success, resp.message)
        self.assertEqual(resp.data["savedCount"], 2)
        self.assertEqual(resp.data["targetDirId"], "67890")
        self.assertEqual(calls[0][1], "/share/snap")
        self.assertEqual(calls[0][2]["receive_code"], "pw12")
        self.assertEqual(calls[1][1], "/share/receive")
        self.assertEqual(calls[1][3]["file_id"], "f1,d1")
        self.assertEqual(calls[1][3]["cid"], "67890")
        self.assertEqual(calls[1][3]["share_code"], "swabc123")

    def test_push_transfer_without_cookie_reports_clear_error(self):
        plugin = self._plugin()
        resp = plugin.api_push(url="https://115cdn.com/s/swabc123?password=pw12", mode="transfer")
        self.assertFalse(resp.success)
        self.assertIn("115 Cookie", resp.message)

    def test_push_share_previews_and_imports_fbz(self):
        plugin = self._plugin(fbz_url="http://fbz.local", fbz_token="t")
        seen = {}

        def fake_preview(self, links):
            seen["preview"] = links
            return {"items": [{"ok": True, "shareTitle": "分享剧", "shareState": 1}]}

        def fake_import(self, links):
            seen["import"] = links
            return {"items": [{"status": "created", "mountId": "m1"}]}

        op, oi = plugin_module.FbzClient.preview, plugin_module.FbzClient.import_share
        plugin_module.FbzClient.preview = fake_preview
        plugin_module.FbzClient.import_share = fake_import
        try:
            resp = plugin.api_push(url="https://115cdn.com/s/swabc123", password="pw12", mode="share")
        finally:
            plugin_module.FbzClient.preview, plugin_module.FbzClient.import_share = op, oi
        self.assertTrue(resp.success, resp.message)
        self.assertIn("分享剧", resp.message)
        self.assertEqual(seen["preview"][0], "https://115cdn.com/s/swabc123?password=pw12")
        self.assertEqual(seen["import"][0], "https://115cdn.com/s/swabc123?password=pw12")

    def test_cloud115_cookie_normalize_requires_fields(self):
        with self.assertRaises(plugin_module._HttpError):
            plugin_module.Cloud115Client({"cloud115_cookie": "UID=1; SEID=x"})
        client = plugin_module.Cloud115Client({"cloud115_cookie": "foo=bar; UID=123_A; CID=c1; SEID=s1; KID=k"})
        self.assertEqual(client.cookie, "UID=123_A; CID=c1; SEID=s1; KID=k")


class TestFbzResourceSource(unittest.TestCase):
    def _plugin(self, **extra):
        plugin = plugin_module.PanSouFBZ()
        plugin.init_plugin(dict(CONFIG, **extra))
        return plugin

    def test_manual_search_fbz_expands_resource_cards(self):
        plugin = self._plugin(search_source="fbz")
        seen = {}

        def fake_pick(_self, preferred=""):
            return {"pluginId": "community.source.hdhive", "name": "HDHive"}

        def fake_titles(_self, keyword, media_type="all", limit=8):
            seen["titles"] = (keyword, media_type)
            return {"items": [{"tmdbId": 123, "mediaType": "tv", "title": "测试剧", "seriesId": 88}]}

        def fake_search(_self, provider, media_type, tmdb_id, series_id=None, missing_episodes=None):
            seen["search"] = (provider, media_type, tmdb_id, series_id)
            return [{
                "slug": "res-slug-1", "title": "测试剧 4K 全集", "panType": "115",
                "panLabel": "115", "effectivePoints": 5, "pointsLabel": "5 积分",
                "shareSize": "12.3 GB", "validateStatus": "valid", "supportedByFbz": True,
                "tags": [{"label": "4K"}, {"label": "中字"}], "remark": "完结",
            }]

        op, ot, os_ = (plugin_module.FbzResourceClient.pick_provider,
                       plugin_module.FbzResourceClient.search_titles,
                       plugin_module.FbzResourceClient.search)
        plugin_module.FbzResourceClient.pick_provider = fake_pick
        plugin_module.FbzResourceClient.search_titles = fake_titles
        plugin_module.FbzResourceClient.search = fake_search
        try:
            resp = plugin.api_manual_search(keyword="测试剧", source="fbz")
        finally:
            plugin_module.FbzResourceClient.pick_provider, plugin_module.FbzResourceClient.search_titles, plugin_module.FbzResourceClient.search = op, ot, os_
        self.assertTrue(resp.success, resp.message)
        self.assertEqual(resp.data["source"], "fbz")
        self.assertEqual(resp.data["count"], 1)
        item = resp.data["items"][0]
        self.assertEqual(item["kind"], "fbz")
        self.assertEqual(item["providerId"], "community.source.hdhive")
        self.assertEqual(item["slug"], "res-slug-1")
        self.assertEqual(item["pointsLabel"], "5 积分")
        self.assertIn("测试剧 4K 全集", item["copyText"])
        self.assertIn("res-slug-1", item["copyText"])
        self.assertEqual(seen["titles"][0], "测试剧")
        self.assertEqual(seen["search"], ("community.source.hdhive", "tv", 123, 88))

    def test_push_fbz_resource_fulfills_with_account_and_library(self):
        plugin = self._plugin(fbz_target_dir_id="777", search_source="fbz")
        seen = {}

        def fake_accounts(_self):
            return [{"refKind": "v1", "id": "acc1", "name": "115账号", "panType": "115",
                     "provider": "cloud115", "supportsTransfer": True, "supportsUnpackTransfer": True,
                     "supportsDirectShare": True}]

        def fake_libraries(_self):
            return [{"id": "lib1", "name": "剧集", "libraryType": "tvshows"}]

        def fake_fulfill(_self, provider, payload):
            seen["provider"] = provider
            seen["payload"] = payload
            return {"summary": "已转存 3 个文件", "job": {"id": "job-1", "status": "completed"}}

        oa, ol, of = (plugin_module.FbzResourceClient.accounts, plugin_module.FbzResourceClient.libraries,
                      plugin_module.FbzResourceClient.fulfill)
        plugin_module.FbzResourceClient.accounts = fake_accounts
        plugin_module.FbzResourceClient.libraries = fake_libraries
        plugin_module.FbzResourceClient.fulfill = fake_fulfill
        try:
            resp = plugin.api_push(source="fbz", provider_id="community.source.hdhive", slug="res-slug-1",
                                   pan_type="115", media_type="tv", tmdb_id="123", series_id="55",
                                   resource_title="测试剧 4K 全集", expected_points=5, title="测试剧",
                                   mode="transfer")
        finally:
            plugin_module.FbzResourceClient.accounts, plugin_module.FbzResourceClient.libraries, plugin_module.FbzResourceClient.fulfill = oa, ol, of
        self.assertTrue(resp.success, resp.message)
        self.assertIn("已转存 3 个文件", resp.message)
        self.assertEqual(seen["provider"], "community.source.hdhive")
        payload = seen["payload"]
        self.assertEqual(payload["deliveryMode"], "transfer_full")
        self.assertEqual(payload["accountRefKind"], "v1")
        self.assertEqual(payload["accountId"], "acc1")
        self.assertEqual(payload["targetLibraryId"], "lib1")
        self.assertEqual(payload["targetDirId"], "777")
        self.assertEqual(payload["tmdbId"], 123)
        self.assertEqual(payload["seriesId"], 55)
        self.assertEqual(payload["slug"], "res-slug-1")
        self.assertEqual(payload["expectedPoints"], 5)
        self.assertEqual(payload["subfolderName"], "测试剧")

    def test_push_fbz_resource_requires_cloud_account(self):
        plugin = self._plugin()
        op = plugin_module.FbzResourceClient.accounts
        plugin_module.FbzResourceClient.accounts = lambda _self: []
        try:
            resp = plugin.api_push(source="fbz", provider_id="community.source.hdhive", slug="s1", pan_type="115", media_type="movie",
                                   tmdb_id="9", mode="transfer")
        finally:
            plugin_module.FbzResourceClient.accounts = op
        self.assertFalse(resp.success)
        self.assertIn("云盘账号", resp.message)

    def test_sync_fbz_uses_native_subscription_and_fulfills(self):
        queries_stub._SUBS = [_Sub(id=1, name="示例剧", year="2024", type="电视剧",
                                   media_source="tmdb", media_id="42", season=2, state="R",
                                   include="", exclude="", resolution="")]
        plugin = self._plugin(search_source="fbz", auto_delivery="transfer")
        seen = {}

        def fake_pick(_self, preferred=""):
            return {"pluginId": "community.source.hdhive", "name": "HDHive"}

        def fake_search(_self, provider, media_type, tmdb_id, series_id=None, missing_episodes=None):
            seen["search"] = (provider, media_type, tmdb_id)
            return [{"slug": "slug-42", "title": "示例剧 4K", "panType": "115",
                     "effectivePoints": 2, "validateStatus": "valid", "supportedByFbz": True}]

        def fake_accounts(_self):
            return [{"refKind": "v1", "id": "acc1", "name": "115账号", "panType": "115",
                     "supportsTransfer": True, "supportsDirectShare": True}]

        def fake_libraries(_self):
            return [{"id": "lib-tv", "name": "剧集", "libraryType": "tvshows"}]

        def fake_fulfill(_self, provider, payload):
            seen["fulfill"] = payload
            return {"summary": "已提交转存", "job": {"id": "job-9", "status": "completed"}}

        names = ["pick_provider", "search", "accounts", "libraries", "fulfill"]
        originals = {name: getattr(plugin_module.FbzResourceClient, name) for name in names}
        plugin_module.FbzResourceClient.pick_provider = fake_pick
        plugin_module.FbzResourceClient.search = fake_search
        plugin_module.FbzResourceClient.accounts = fake_accounts
        plugin_module.FbzResourceClient.libraries = fake_libraries
        plugin_module.FbzResourceClient.fulfill = fake_fulfill
        try:
            plugin.run_sync()
        finally:
            for name, original in originals.items():
                setattr(plugin_module.FbzResourceClient, name, original)
        self.assertEqual(seen["search"], ("community.source.hdhive", "tv", 42))
        payload = seen["fulfill"]
        self.assertEqual(payload["deliveryMode"], "transfer_full")
        self.assertEqual(payload["tmdbId"], 42)
        self.assertEqual(payload["subfolderName"], "示例剧")
        state = json.loads((plugin.get_data_path() / plugin_module.STATE_FILE).read_text(encoding="utf-8"))
        item = state["items"]["tmdb:42:2"]
        self.assertEqual(item["source"], "fbz")
        self.assertEqual(item["status"], "completed")
        self.assertEqual(item["slug"], "slug-42")
        self.assertEqual(item["jobId"], "job-9")
        result = json.loads((plugin.get_data_path() / plugin_module.RESULT_FILE).read_text(encoding="utf-8"))
        self.assertEqual(result["mode"], "sync_fbz")
        self.assertEqual(result["stats"]["imported"], 1)

    def test_sync_pansou_auto_transfer_uses_cloud115(self):
        queries_stub._SUBS = [_Sub(id=1, name="示例剧", year="2024", type="电视剧",
                                   media_source="tmdb", media_id="42", season=2, state="R",
                                   include="", exclude="", resolution="")]
        plugin = self._plugin(auto_delivery="transfer",
                              cloud115_cookie="UID=12345_A1; CID=abcdef; SEID=secret")
        self.calls = []
        orig_request = plugin_module._request_json
        plugin_module._request_json = _fake_api(self.calls, [[{
            "url": "https://115cdn.com/s/aaa111", "password": "1111",
            "note": "示例剧 2024 S02 2160p 合集",
        }]], [])
        transferred = []

        def fake_transfer(_self, link, password=""):
            transferred.append((link, password))
            return {"shareTitle": "示例剧", "savedCount": 2, "duplicatedCount": 0,
                    "targetDirId": "0", "shareCode": "aaa111"}

        orig_transfer = plugin_module.Cloud115Client.transfer
        plugin_module.Cloud115Client.transfer = fake_transfer
        try:
            plugin.run_sync()
        finally:
            plugin_module._request_json = orig_request
            plugin_module.Cloud115Client.transfer = orig_transfer
        self.assertEqual(len(transferred), 1)
        self.assertEqual(transferred[0][0], "https://115cdn.com/s/aaa111?password=1111")
        self.assertFalse(any(str(c[1]).endswith("/preview-batch") for c in self.calls))
        state = json.loads((plugin.get_data_path() / plugin_module.STATE_FILE).read_text(encoding="utf-8"))
        item = state["items"]["tmdb:42:2"]
        self.assertEqual(item["status"], "transferred")
        self.assertEqual(item["savedCount"], 2)
        self.assertEqual(item["shareCode"], "")


if __name__ == "__main__":
    unittest.main()


