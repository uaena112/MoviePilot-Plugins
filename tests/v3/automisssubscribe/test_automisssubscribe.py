"""AutoMissSubscribe V3 纯逻辑回归测试：配置归一、订阅范围、缺集计算、缓存、清理日志与页面结构。"""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.plugins.automisssubscribe import (
    DEFAULT_CONFIG,
    PLUGIN_VERSION,
    AutoMissSubscribe,
    _build_cron_trigger,
    _build_subscription_index,
    _episode_entry,
    _episode_index,
    _format_episodes,
    _is_aired,
    _is_virtual,
    _library_episode_map,
    _normalize_config,
    _parse_int,
    _provider_tmdb_id,
    _select_libraries,
    _standard_weekdays,
    _subscription_state_text,
    _to_str_list,
    _TmdbClient,
)
from app.plugins.automisssubscribe.page import build_form, build_page

REPO_ROOT = Path(__file__).resolve().parents[3]


class _FakeReader:
    """提供媒体库单集列表的 Emby 读取桩。"""

    name = "Emby-测试"

    def __init__(self, items=None, episodes=None) -> None:
        self._items = items or []
        self._episodes = episodes or []
        self.library_calls = 0
        self.series_calls = 0

    def iter_library_episodes(self, _parent_id):
        self.library_calls += 1
        yield from self._items

    def series_episodes(self, _series_id):
        self.series_calls += 1
        return list(self._episodes)


class _FakeTmdb:
    """固定返回季集结构的 TMDB 桩。"""

    def __init__(self, seasons) -> None:
        self._seasons = seasons
        self.calls = []

    def seasons(self, tmdb_id, include_specials=False, today=None):
        self.calls.append((tmdb_id, include_specials, today))
        return self._seasons


def _bare_plugin(tmp_path: Path):
    """绕过宿主依赖构造插件实例，仅用于调用纯逻辑方法。"""
    plugin = object.__new__(AutoMissSubscribe)
    plugin._log_lock = threading.Lock()
    plugin._progress = ""
    plugin.get_data_path = lambda: tmp_path  # type: ignore[method-assign]
    plugin._log = lambda *_args, **_kwargs: None  # type: ignore[method-assign]
    return plugin


def test_package_metadata_matches_source() -> None:
    """市场索引、插件类元数据与作者必须一致。"""
    entry = json.loads((REPO_ROOT / "package.v3.json").read_text(encoding="utf-8"))["AutoMissSubscribe"]
    assert entry["version"] == AutoMissSubscribe.plugin_version == PLUGIN_VERSION == "1.1.0"
    assert entry["name"] == AutoMissSubscribe.plugin_name
    assert entry["author"] == AutoMissSubscribe.plugin_author == "uaena112"
    assert AutoMissSubscribe.author_url == "https://github.com/uaena112"
    assert AutoMissSubscribe.plugin_config_prefix == "automisssubscribe_"
    assert entry["system_version"] == ">=3.0.0"
    assert entry["release"] is True
    assert list(entry["history"])[0] == f"v{entry['version']}"


def test_parse_int_and_str_list() -> None:
    """数值与列表配置容忍字符串、空值与全角分隔符。"""
    assert _parse_int("12") == 12
    assert _parse_int(" 3.9 ") == 3
    assert _parse_int(True) is None
    assert _parse_int("abc") is None
    assert _parse_int(None) is None
    assert _to_str_list("a，b, c ") == ["a", "b", "c"]
    assert _to_str_list([" x ", "", None]) == ["x", "None"]
    assert _to_str_list(None) == []


def test_normalize_config_defaults_and_bounds() -> None:
    """配置合并默认值并钳位边界，订阅范围只接受 missing/all。"""
    cfg = _normalize_config(None)
    assert cfg == DEFAULT_CONFIG
    assert cfg["subscribe_scope"] == "missing"
    cfg = _normalize_config({
        "enabled": 1,
        "cron": "  5 5 * * * ",
        "servers": "Emby-A,Emby-B",
        "subscribe_scope": "ALL",
        "min_missing": 0,
        "max_new_per_run": 9999,
        "unknown_key": "ignored",
    })
    assert cfg["enabled"] is True
    assert cfg["cron"] == "5 5 * * *"
    assert cfg["servers"] == ["Emby-A", "Emby-B"]
    assert cfg["subscribe_scope"] == "all"
    assert cfg["min_missing"] == 1
    assert cfg["max_new_per_run"] == 200
    assert "unknown_key" not in cfg
    assert _normalize_config({"subscribe_scope": "bad"})["subscribe_scope"] == "missing"
    assert _normalize_config({"min_missing": "bad", "max_new_per_run": None})["max_new_per_run"] == 20


def test_format_episodes_compresses_ranges() -> None:
    """集号去重排序后压缩为区间。"""
    assert _format_episodes([]) == ""
    assert _format_episodes([3]) == "E3"
    assert _format_episodes([3, 1, 2, 5]) == "E1-E3, E5"
    assert _format_episodes([10, 11, 12, 14, 15]) == "E10-E12, E14-E15"


def test_provider_tmdb_id_and_virtual() -> None:
    """TMDB ID 键名大小写不敏感，占位条目被识别。"""
    assert _provider_tmdb_id({"ProviderIds": {"Tmdb": "123"}}) == 123
    assert _provider_tmdb_id({"ProviderIds": {"tmdb": 456}}) == 456
    assert _provider_tmdb_id({"ProviderIds": {"Tmdb": "abc"}}) is None
    assert _provider_tmdb_id({"ProviderIds": {"Tmdb": "0"}}) is None
    assert _provider_tmdb_id({}) is None
    assert _provider_tmdb_id({"ProviderIds": "bad"}) is None
    assert _is_virtual({"LocationType": "Virtual"}) is True
    assert _is_virtual({"IsMissing": True}) is True
    assert _is_virtual({"LocationType": "FileSystem"}) is False


def test_select_libraries_filters_collections_and_names() -> None:
    """跳过非影视库；显式指定库名时按名称精确筛选，家庭视频仅在未指定时跳过。"""
    libraries = [
        {"Name": "电视剧", "ItemId": "1", "CollectionType": "tvshows"},
        {"Name": "电影", "ItemId": "2", "CollectionType": "movies"},
        {"Name": "音乐", "ItemId": "3", "CollectionType": "music"},
        {"Name": "家庭视频", "ItemId": "4", "CollectionType": "homevideos"},
        {"Name": "混合", "Id": "5", "CollectionType": ""},
        {"Name": "无ID", "CollectionType": "tvshows"},
        "not-a-dict",
    ]
    assert _select_libraries(libraries, []) == [
        ("电视剧", "1", "tvshows"),
        ("电影", "2", "movies"),
        ("混合", "5", ""),
    ]
    assert _select_libraries(libraries, ["家庭视频", "音乐"]) == [("家庭视频", "4", "homevideos")]


def test_episode_index_merges_ranges_and_ignores_invalid() -> None:
    """多集文件按 IndexNumberEnd 展开，异常跨度过大时不展开。"""
    episodes = [
        {"ParentIndexNumber": 1, "IndexNumber": 1},
        {"ParentIndexNumber": "1", "IndexNumber": "2", "IndexNumberEnd": "4"},
        {"ParentIndexNumber": 1, "IndexNumber": 5, "IndexNumberEnd": 999},
        {"ParentIndexNumber": 2, "IndexNumber": 1, "IndexNumberEnd": 1},
        {"IndexNumber": 3},
        {"ParentIndexNumber": 1},
        {"ParentIndexNumber": 0, "IndexNumber": 2, "IndexNumberEnd": "1"},
    ]
    index = _episode_index(episodes)
    assert index[1] == {1, 2, 3, 4, 5}
    assert index[2] == {1}
    assert index[0] == {2}


def test_library_episode_map_groups_by_series_and_skips_virtual() -> None:
    """整库索引按 SeriesId 聚合、跳过虚拟占位与缺少剧集ID的条目。"""
    reader = _FakeReader(items=[
        {"SeriesId": "s1", "ParentIndexNumber": 1, "IndexNumber": 1},
        {"SeriesId": "s1", "ParentIndexNumber": 1, "IndexNumber": 2, "IndexNumberEnd": 3},
        {"SeriesId": "s2", "ParentIndexNumber": 2, "IndexNumber": 5},
        {"SeriesId": "s2", "ParentIndexNumber": 2, "IndexNumber": 6, "LocationType": "Virtual"},
        {"SeriesId": "", "ParentIndexNumber": 1, "IndexNumber": 1},
        {"ParentIndexNumber": 1, "IndexNumber": 2},
    ])
    episode_map = _library_episode_map(reader, "lib-1")
    assert reader.library_calls == 1
    assert reader.series_calls == 0
    assert episode_map == {"s1": {1: {1, 2, 3}}, "s2": {2: {5}}}


def test_episode_entry_normalizes_compact_and_legacy() -> None:
    """缓存中的紧凑数组与旧版字典都能还原为单集字典。"""
    assert _episode_entry([3, "2026-01-02"]) == {"episode": 3, "air_date": "2026-01-02"}
    assert _episode_entry({"episode": "4", "air_date": "2026-02-03", "name": "旧"}) == {
        "episode": 4, "air_date": "2026-02-03",
    }
    assert _episode_entry([None, "2026-01-01"]) is None
    assert _episode_entry("bad") is None


def test_tmdb_wanted_seasons_skips_unaired_and_specials() -> None:
    """只纳入已开播、集数不为 0 且符合特别篇开关的季。"""
    entry = {
        "season_meta": {
            "0": {"air_date": "2020-01-01", "episode_count": 2},
            "1": {"air_date": "2025-01-01", "episode_count": 10},
            "2": {"air_date": "2026-12-01", "episode_count": 8},
            "3": {"air_date": "2026-12-29", "episode_count": 12},
            "4": {"air_date": "", "episode_count": 0},
        }
    }
    assert _TmdbClient._wanted_seasons(entry, False, "2026-12-28") == [1, 2]
    assert _TmdbClient._wanted_seasons(entry, True, "2026-12-28") == [0, 1, 2]


def test_tmdb_cache_load_prunes_stale_entries(tmp_path: Path) -> None:
    """加载缓存时丢弃长期未使用条目，避免无用数据常驻内存。"""
    cache_file = tmp_path / "tmdb_cache.json"
    now = time.time()
    cache_file.write_text(json.dumps({
        "fresh": {"fetched_at": now, "used_at": now, "cache_version": 2},
        "stale": {"fetched_at": now - 100 * 86400, "used_at": now - 100 * 86400, "cache_version": 2},
    }), encoding="utf-8")
    client = _TmdbClient(cache_file)
    assert set(client._cache) == {"fresh"}


def test_subscription_index_and_state_text() -> None:
    """订阅索引只保存轻量元组，状态文案包含缺口集数。"""
    subs = [
        SimpleNamespace(media_source="themoviedb", media_id="100", season=1, state="R", lack_episode=3),
        SimpleNamespace(media_source="themoviedb", media_id="100", season=1, state="P", lack_episode=9),
        SimpleNamespace(media_source="tmdb", media_id="200", season=None, state="S", lack_episode=0),
        SimpleNamespace(media_source="", media_id="300", season=1),
    ]
    index = _build_subscription_index(subs)
    assert index[("themoviedb", "100", 1)] == ("R", 3)
    assert ("tmdb", "200", None) in index
    assert len(index) == 2
    assert _subscription_state_text(("R", 3)) == "订阅中，缺 3 集"
    assert _subscription_state_text(("P", 9)) == "待定，缺 9 集"
    assert _subscription_state_text(("S", 0)) == "已暂停"
    assert _subscription_state_text(SimpleNamespace(state=None)) == "已订阅"


def test_is_aired_only_accepts_known_past_dates() -> None:
    """未知播出日期不计入，已播日期按字符串比较。"""
    assert _is_aired("2026-12-01", "2026-12-28") is True
    assert _is_aired("2026-12-28", "2026-12-28") is True
    assert _is_aired("2026-12-29", "2026-12-28") is False
    assert _is_aired("", "2026-12-28") is False


def test_standard_weekdays_maps_crontab_sunday() -> None:
    """标准 crontab 的 0/7 映射为 sun，英文缩写原样保留。"""
    assert _standard_weekdays("*") == "*"
    assert _standard_weekdays("0") == "sun"
    assert _standard_weekdays("7") == "sun"
    assert _standard_weekdays("1-5") == "mon,tue,wed,thu,fri"
    assert _standard_weekdays("0,6") == "sun,sat"
    assert _standard_weekdays("*/2") == "sun,tue,thu,sat"
    assert _standard_weekdays("mon-fri") == "mon-fri"
    with pytest.raises(ValueError):
        _standard_weekdays("1/")
    with pytest.raises(ValueError):
        _standard_weekdays("8")


def test_build_cron_trigger_fields() -> None:
    """cron 表达式要求 5 段，并可按标准星期含义构建触发器。"""
    pytest.importorskip("apscheduler")
    with pytest.raises(ValueError):
        _build_cron_trigger("* * * *")
    trigger = _build_cron_trigger("0 4 * * 0")
    assert trigger is not None


def test_process_series_missing_scope_skips_complete_season(tmp_path: Path) -> None:
    """默认「仅缺集季」：库内完整的季不创建订阅，缺集季按缺少集数订阅。"""
    plugin = _bare_plugin(tmp_path)
    created = []
    plugin._add_subscription = lambda title, year, tmdb_id, season: (created.append(season) or (101, ""))  # type: ignore[method-assign]
    reader = _FakeReader(items=[
        {"SeriesId": "s1", "ParentIndexNumber": 1, "IndexNumber": 1},
        {"SeriesId": "s1", "ParentIndexNumber": 1, "IndexNumber": 2},
    ])
    seasons = {
        1: [{"episode": 1, "air_date": "2026-12-01"}, {"episode": 2, "air_date": "2026-12-02"}],
        2: [
            {"episode": 1, "air_date": "2026-12-03"},
            {"episode": 2, "air_date": "2026-12-04"},
            {"episode": 3, "air_date": "2026-12-30"},
        ],
        3: [{"episode": 1, "air_date": "2026-12-30"}],
    }
    stats = {"series": 0, "unmatched": 0, "tmdb_failed": 0, "missing_seasons": 0,
             "missing_episodes": 0, "existing_subscriptions": 0, "new_subscriptions": 0,
             "subscribe_failures": 0}
    rows, errors = [], []
    config = _normalize_config({"auto_subscribe": True, "subscribe_scope": "missing", "min_missing": 1})
    plugin._process_series(
        reader=reader, raw={"Id": "s1", "Name": "测试剧", "ProviderIds": {"Tmdb": "42"}},
        lib_name="电视剧", config=config, sub_index={}, tmdb=_FakeTmdb(seasons),
        today="2026-12-28", stats=stats, rows=rows, errors=errors, new_counter=[0],
        episode_map=_library_episode_map(reader, "lib"),
    )
    assert created == [2]
    assert stats["missing_seasons"] == 1 and stats["missing_episodes"] == 2
    assert stats["new_subscriptions"] == 1 and not errors
    assert [row["season"] for row in rows] == [2]
    assert reader.series_calls == 0


def test_process_series_all_scope_subscribes_every_aired_unsubscribed_season(tmp_path: Path) -> None:
    """「全部已播季」：无缺集的已播季也会订阅，已存在订阅与未开播季跳过。"""
    plugin = _bare_plugin(tmp_path)
    created = []
    plugin._add_subscription = lambda title, year, tmdb_id, season: (created.append(season) or (200 + season, ""))  # type: ignore[method-assign]
    reader = _FakeReader(items=[
        {"SeriesId": "s1", "ParentIndexNumber": 1, "IndexNumber": 1},
        {"SeriesId": "s1", "ParentIndexNumber": 1, "IndexNumber": 2},
    ])
    seasons = {
        1: [{"episode": 1, "air_date": "2026-12-01"}, {"episode": 2, "air_date": "2026-12-02"}],
        2: [{"episode": 1, "air_date": "2026-12-03"}, {"episode": 2, "air_date": "2026-12-04"}],
        3: [{"episode": 1, "air_date": "2026-12-30"}],
    }
    sub_index = {("themoviedb", "42", 2): ("R", 0)}
    stats = {"series": 0, "unmatched": 0, "tmdb_failed": 0, "missing_seasons": 0,
             "missing_episodes": 0, "existing_subscriptions": 0, "new_subscriptions": 0,
             "subscribe_failures": 0}
    rows, errors = [], []
    config = _normalize_config({"auto_subscribe": True, "subscribe_scope": "all", "min_missing": 99})
    plugin._process_series(
        reader=reader, raw={"Id": "s1", "Name": "测试剧", "ProviderIds": {"Tmdb": "42"}},
        lib_name="电视剧", config=config, sub_index=sub_index, tmdb=_FakeTmdb(seasons),
        today="2026-12-28", stats=stats, rows=rows, errors=errors, new_counter=[0],
        episode_map={"s1": {1: {1, 2}, 2: {1, 2}}},
    )
    # 第 1 季无缺集也订阅；第 2 季已存在订阅；第 3 季未开播不处理
    assert created == [1]
    assert stats["existing_subscriptions"] == 1
    assert stats["new_subscriptions"] == 1
    assert stats["missing_seasons"] == 0 and stats["missing_episodes"] == 0
    assert [(row["season"], row["action"]) for row in rows] == [
        (1, "已自动订阅"), (2, "已存在订阅"),
    ]
    assert rows[0]["missing_text"] == ""
    assert rows[0]["message"] == "无缺集，按「订阅全部已播季」处理"


def test_process_series_falls_back_to_series_episodes_without_library_index(tmp_path: Path) -> None:
    """整库索引不可用时回退为逐剧读取 Emby 单集，结果保持一致。"""
    plugin = _bare_plugin(tmp_path)
    plugin._add_subscription = lambda *_args: (301, "")  # type: ignore[method-assign]
    reader = _FakeReader(
        items=[],
        episodes=[{"ParentIndexNumber": 1, "IndexNumber": 1}],
    )
    seasons = {1: [{"episode": 1, "air_date": "2026-12-01"}, {"episode": 2, "air_date": "2026-12-02"}]}
    stats = {"series": 0, "unmatched": 0, "tmdb_failed": 0, "missing_seasons": 0,
             "missing_episodes": 0, "existing_subscriptions": 0, "new_subscriptions": 0,
             "subscribe_failures": 0}
    rows, errors = [], []
    plugin._process_series(
        reader=reader, raw={"Id": "s1", "Name": "测试剧", "ProviderIds": {"Tmdb": "42"}},
        lib_name="电视剧", config=_normalize_config({"auto_subscribe": True}),
        sub_index={}, tmdb=_FakeTmdb(seasons), today="2026-12-28",
        stats=stats, rows=rows, errors=errors, new_counter=[0], episode_map=None,
    )
    assert reader.series_calls == 1
    assert stats["missing_episodes"] == 1
    assert rows[0]["missing_text"] == "E2"


def test_clear_log_handles_missing_and_existing_file(tmp_path: Path) -> None:
    """清空日志在日志尚未生成和已有内容时都成功清空。"""
    plugin = _bare_plugin(tmp_path)
    log_path = tmp_path / "history.log"
    assert plugin.api_clear_log().success is True
    assert log_path.exists() and log_path.read_text(encoding="utf-8") == ""
    log_path.write_text("line1\nline2\n", encoding="utf-8")
    assert plugin.api_clear_log().success is True
    assert log_path.read_text(encoding="utf-8") == ""
    assert plugin._read_logs(10) == []


def test_page_builders_smoke() -> None:
    """配置表单与详情页均可生成合法结构，含订阅范围下拉与截断提示。"""
    form = build_form(["Emby-家里"])
    assert form[0]["component"] == "VForm"
    form_text = json.dumps(form, ensure_ascii=False)
    assert "Emby-家里" in form_text
    assert "subscribe_scope" in form_text
    assert "全部已播季（含无缺集）" in form_text

    empty = build_page("AutoMissSubscribe", None, "", [])
    assert empty[0]["component"] == "div"

    result = {
        "finished_at": "2026-12-28 04:00:00",
        "duration_seconds": 1.5,
        "aborted": False,
        "stats": {
            "series": 1, "unmatched": 0, "tmdb_failed": 0,
            "missing_seasons": 1, "missing_episodes": 2,
            "existing_subscriptions": 0, "new_subscriptions": 1, "subscribe_failures": 0,
        },
        "rows": [{
            "title": "测试剧", "year": "2026", "tmdb_id": 123, "server": "Emby-家里",
            "library": "电视剧", "season": 1, "missing": [1, 2], "missing_text": "E1-E2",
            "aired": 10, "have": 8, "state": "已创建订阅（ID 9）", "action": "已自动订阅", "message": "",
        }],
        "rows_total": 1500,
        "errors": [],
    }
    page = build_page("AutoMissSubscribe", result, "", ["[12-28 04:00:00] INFO 完成"])
    text = json.dumps(page, ensure_ascii=False)
    assert "VTable" in text
    assert "测试剧" in text
    assert "E1-E2" in text
    assert "运行日志" in text
    assert "1500" in text
