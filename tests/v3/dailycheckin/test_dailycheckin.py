"""DailyCheckIn V3 纯逻辑回归测试：配置归一、re0 / 115 签到解析、扫码登录、Cookie 失效状态与页面结构。"""

from __future__ import annotations

import json
import threading
from pathlib import Path

import httpx
import pytest

import app.plugins.dailycheckin as dc
from app.plugins.dailycheckin import (
    DEFAULT_CONFIG,
    PLUGIN_VERSION,
    RE0_DEFAULT_ACTION,
    RE0_ROUTER_STATE,
    DailyCheckIn,
    _build_cron_trigger,
    _normalize_config,
    cookie_hash,
    normalize_cookie,
    p115_checkin,
    p115_qr_fetch_cookie,
    p115_qr_image_url,
    p115_qr_status,
    p115_qr_token,
    p115_user_id,
    re0_checkin,
    re0_discover_action,
)
from app.plugins.dailycheckin.page import build_form, build_page

REPO_ROOT = Path(__file__).resolve().parents[3]
# 抓包（re0.me.har）中的真实响应片段
HAR_ALREADY_FLIGHT = '1:{"error":{"success":false,"message":"签到失败","description":"你已经签到过了，明天再来吧","code":"400"}}\n'
HAR_SUCCESS_FLIGHT = '1:{"response":{"success":true,"message":"签到成功，获得 5 积分"}}\n'
HAR_JS_SNIPPET = (
    'let l=(0,r.createServerReference)("4035ea1f3d636dc87ddf10196c2103e4c8b9d442c2",'
    'r.callServer,void 0,r.findSourceMapURL,"checkIn")'
)


def _mock_client(handler) -> httpx.Client:
    """构造使用 MockTransport 的 httpx 客户端。"""
    return httpx.Client(transport=httpx.MockTransport(handler))


class _DummyClient:
    """不发起真实请求的客户端桩。"""

    def __init__(self) -> None:
        self.closed = False

    def close(self) -> None:
        self.closed = True


def _bare_plugin(tmp_path: Path, config: dict | None = None) -> DailyCheckIn:
    """绕过宿主依赖构造插件实例，仅用于调用纯逻辑与页面方法。"""
    plugin = object.__new__(DailyCheckIn)
    plugin._config = _normalize_config(config)
    plugin._enabled = bool(plugin._config.get("enabled"))
    plugin._log_lock = threading.Lock()
    plugin._run_lock = threading.Lock()
    plugin._qr_lock = threading.Lock()
    plugin._qr_stop_event = None
    plugin._qr_thread = None
    plugin.get_data_path = lambda: tmp_path  # type: ignore[method-assign]
    plugin._notices = []  # type: ignore[attr-defined]
    plugin._saved_configs = []  # type: ignore[attr-defined]
    plugin.post_message = lambda **kwargs: plugin._notices.append(kwargs)  # type: ignore[method-assign]
    plugin.update_config = lambda cfg: plugin._saved_configs.append(dict(cfg))  # type: ignore[method-assign]
    return plugin


def test_package_metadata_matches_source() -> None:
    """市场索引与插件类元数据必须一致，目录名为插件 ID 全小写。"""
    entry = json.loads((REPO_ROOT / "package.v3.json").read_text(encoding="utf-8"))["DailyCheckIn"]
    assert entry["version"] == DailyCheckIn.plugin_version == PLUGIN_VERSION == "1.0.0"
    assert entry["name"] == DailyCheckIn.plugin_name == "每日签到"
    assert entry["author"] == DailyCheckIn.plugin_author == "uaena112"
    assert DailyCheckIn.author_url == "https://github.com/uaena112"
    assert DailyCheckIn.plugin_config_prefix == "dailycheckin_"
    assert entry["system_version"] == ">=3.0.0"
    assert entry["release"] is True
    assert entry["icon"] == DailyCheckIn.plugin_icon
    assert DailyCheckIn.__name__.lower() == "dailycheckin"
    assert (REPO_ROOT / "plugins.v3" / DailyCheckIn.__name__.lower() / "__init__.py").is_file()


def test_normalize_config_defaults() -> None:
    """默认配置：普通签到开、赌狗关、115 开、通知开。"""
    cfg = _normalize_config(None)
    assert cfg["enabled"] is False
    assert cfg["notify"] is True
    assert cfg["onlyonce"] is False
    assert cfg["cron"] == "5 8 * * *"
    assert cfg["re0_normal"] is True
    assert cfg["re0_gambler"] is False
    assert cfg["p115_enabled"] is True
    assert cfg["re0_ua"] == DEFAULT_CONFIG["re0_ua"]
    assert cfg["re0_cookie"] == "" and cfg["p115_cookie"] == ""

    cfg = _normalize_config({"enabled": True, "re0_ua": "  ", "cron": " 0 9 * * * ", "unknown": 1})
    assert cfg["enabled"] is True
    assert cfg["cron"] == "0 9 * * *"
    assert cfg["re0_ua"] == DEFAULT_CONFIG["re0_ua"]
    assert "unknown" not in cfg


def test_normalize_cookie_and_hash() -> None:
    """多行 / 带 Cookie: 前缀的 Cookie 归一为单行；摘要忽略空白差异。"""
    raw = "Cookie: UID=123_A1_1;\n CID=abc ;\n\nSEID=xyz\r\n"
    assert normalize_cookie(raw) == "UID=123_A1_1; CID=abc; SEID=xyz"
    assert cookie_hash(raw) == cookie_hash("UID=123_A1_1; CID=abc; SEID=xyz")
    assert cookie_hash("a=1") != cookie_hash("a=2")
    assert normalize_cookie(None) == ""


def test_build_cron_trigger_standard_weekdays() -> None:
    """5 位 cron 可构建触发器，星期 0 按周日处理。"""
    trigger = _build_cron_trigger("5 8 * * 0")
    fields = {f.name: str(f) for f in trigger.fields}
    assert fields["day_of_week"] == "sun"
    with pytest.raises(ValueError):
        _build_cron_trigger("bad cron")


def test_re0_discover_action_from_layout_chunk() -> None:
    """从首页 HTML 找到 layout chunk，再解析 checkIn 的 Server Action ID。"""
    home = '<html><script src="/_next/static/chunks/app/(app)/layout-c75b16dfb76a4420.js"></script></html>'
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        if request.url.path == "/":
            return httpx.Response(200, text=home)
        if "layout-c75b16dfb76a4420" in str(request.url):
            return httpx.Response(200, text=HAR_JS_SNIPPET)
        return httpx.Response(404, text="not found")

    action, error = re0_discover_action(_mock_client(handler), "a=1", "UA")
    assert error is None
    assert action == RE0_DEFAULT_ACTION
    assert len(calls) == 2
    assert "layout-c75b16dfb76a4420" in calls[1]


def test_re0_discover_action_cloudflare_403() -> None:
    """首页 403 判定为 Cookie/出口 IP 被 Cloudflare 拦截。"""
    action, error = re0_discover_action(_mock_client(lambda r: httpx.Response(403, text="Attention Required")), "a=1", "UA")
    assert action is None
    assert error is not None
    assert error["status"] == "invalid_cookie"
    assert "403" in error["message"]


def test_re0_discover_action_fallback_when_not_found() -> None:
    """首页 200 但 chunk 里没有 checkIn 时返回 (None, None)，由调用方回退默认 action。"""
    action, error = re0_discover_action(
        _mock_client(lambda r: httpx.Response(200, text="<html></html>")), "a=1", "UA"
    )
    assert action is None and error is None


def test_re0_checkin_posts_expected_request_and_parses_already() -> None:
    """普通签到发 `[false]`、赌狗签到发 `[true]`，并带上 next-action 等请求头。"""
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, text=HAR_ALREADY_FLIGHT)

    client = _mock_client(handler)
    result = re0_checkin(client, "cookie=1", "UA", RE0_DEFAULT_ACTION, gambler=False)
    assert result["status"] == "already"
    assert "已经签到" in result["message"]
    req = seen[0]
    assert req.method == "POST"
    assert str(req.url) == "https://re0.me/"
    assert req.content == b"[false]"
    assert req.headers["next-action"] == RE0_DEFAULT_ACTION
    assert req.headers["next-router-state-tree"] == RE0_ROUTER_STATE
    assert req.headers["accept"] == "text/x-component"
    assert req.headers["origin"] == "https://re0.me"
    assert req.headers["content-type"].startswith("text/plain")
    assert req.headers["user-agent"] == "UA"
    assert req.headers["cookie"] == "cookie=1"

    result = re0_checkin(client, "cookie=1", "UA", RE0_DEFAULT_ACTION, gambler=True)
    assert seen[-1].content == b"[true]"
    assert result["status"] == "already"


def test_re0_checkin_parses_success() -> None:
    """成功响应包含 response.message 时判定为 success。"""
    result = re0_checkin(
        _mock_client(lambda r: httpx.Response(200, text=HAR_SUCCESS_FLIGHT)), "c=1", "UA", RE0_DEFAULT_ACTION
    )
    assert result["status"] == "success"
    assert "签到成功" in result["message"]


def test_re0_checkin_invalid_and_errors() -> None:
    """403 判定 Cookie/代理失效；5xx/404/未解析为错误。"""
    r = re0_checkin(_mock_client(lambda r: httpx.Response(403, text="blocked")), "c=1", "UA", RE0_DEFAULT_ACTION)
    assert r["status"] == "invalid_cookie"

    r = re0_checkin(
        _mock_client(lambda r: httpx.Response(200, text='1:{"error":{"message":"未登录","description":"请先登录","code":"401"}}')),
        "c=1", "UA", RE0_DEFAULT_ACTION,
    )
    assert r["status"] == "invalid_cookie"

    r = re0_checkin(_mock_client(lambda r: httpx.Response(500, text="oops")), "c=1", "UA", RE0_DEFAULT_ACTION)
    assert r["status"] == "error"

    r = re0_checkin(_mock_client(lambda r: httpx.Response(404, text="")), "c=1", "UA", RE0_DEFAULT_ACTION)
    assert r["status"] == "error"

    r = re0_checkin(_mock_client(lambda r: httpx.Response(200, text="<html>login page</html>")), "c=1", "UA", RE0_DEFAULT_ACTION)
    assert r["status"] == "invalid_cookie"


def test_re0_checkin_network_error() -> None:
    """网络异常（代理不可用等）返回 error 而不是抛出。"""
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("proxy down", request=request)

    r = re0_checkin(_mock_client(handler), "c=1", "UA", RE0_DEFAULT_ACTION)
    assert r["status"] == "error"
    assert "proxy down" in r["message"]


def test_p115_user_id() -> None:
    """从 UID Cookie 解析用户 ID。"""
    assert p115_user_id("UID=12345678_A1_1698567031; CID=abc; SEID=xyz") == "12345678"
    assert p115_user_id("CID=abc; UID=998877") == "998877"
    assert p115_user_id("CID=abc") is None
    assert p115_user_id("UID=abc_A1") is None


def test_p115_checkin_already() -> None:
    """is_sign_today=1 判定今日已签到，不再 POST。"""
    methods = []

    def handler(request: httpx.Request) -> httpx.Response:
        methods.append(request.method)
        return httpx.Response(200, json={"state": True, "data": {"is_sign_today": 1}})

    result = p115_checkin(_mock_client(handler), "UID=123_A1_1; CID=c; SEID=s")
    assert result["status"] == "already"
    assert methods == ["GET"]


def test_p115_checkin_success_with_token() -> None:
    """未签到则 POST token=sha1("UID-Points_Sign@#115-时间") 与 token_time。"""
    import hashlib
    import time as _time

    requests = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.method == "GET":
            assert request.url == "https://proapi.115.com/android/2.0/user/points_sign"
            assert request.headers["cookie"] == "UID=123_A1_1; CID=c; SEID=s"
            return httpx.Response(200, json={"state": True, "data": {"is_sign_today": 0}})
        return httpx.Response(200, json={"state": True, "data": {"continuous_day": 5, "points_num": 10}})

    before = int(_time.time())
    result = p115_checkin(_mock_client(handler), "UID=123_A1_1; CID=c; SEID=s")
    after = int(_time.time())
    assert result["status"] == "success"
    assert "连续签到 5 天" in result["message"]
    assert "获得 10 积分" in result["message"]
    post = requests[1]
    assert post.method == "POST"
    body = dict(httpx.QueryParams(post.content.decode()))
    ts = int(body["token_time"])
    assert before <= ts <= after
    expected = hashlib.sha1(f"123-Points_Sign@#115-{ts}".encode()).hexdigest()
    assert body["token"] == expected


def test_p115_checkin_invalid_cookie() -> None:
    """errno 99 / 911 / 401 判定 Cookie 失效。"""
    r = p115_checkin(
        _mock_client(lambda r: httpx.Response(200, json={"state": False, "errno": 99, "error": "请重新登录"})),
        "UID=1_A1_1; CID=c",
    )
    assert r["status"] == "invalid_cookie"
    assert "请重新登录" in r["message"]

    r = p115_checkin(
        _mock_client(lambda r: httpx.Response(200, json={"state": False, "errno": 911, "error": "请验证账号"})),
        "UID=1_A1_1; CID=c",
    )
    assert r["status"] == "invalid_cookie"

    r = p115_checkin(_mock_client(lambda r: httpx.Response(401, json={})), "UID=1_A1_1; CID=c")
    assert r["status"] == "invalid_cookie"


def test_p115_checkin_misc_errors() -> None:
    """未配置 Cookie / 缺 UID / 普通接口错误。"""
    assert p115_checkin(_mock_client(lambda r: httpx.Response(200, json={})), "")["status"] == "error"
    assert p115_checkin(_mock_client(lambda r: httpx.Response(200, json={})), "CID=c")["status"] == "error"
    r = p115_checkin(
        _mock_client(lambda r: httpx.Response(200, json={"state": False, "errno": 1001, "error": "参数错误"})),
        "UID=1_A1_1; CID=c",
    )
    assert r["status"] == "error"
    assert "参数错误" in r["message"]


def test_p115_qr_flow_helpers() -> None:
    """扫码 token / 状态 / 换取 Cookie 三个接口解析。"""
    token = p115_qr_token(_mock_client(lambda r: httpx.Response(200, json={
        "state": 1, "data": {"uid": "qr-uid-1", "time": 111, "sign": "sig"}})))
    assert token == {"uid": "qr-uid-1", "time": 111, "sign": "sig"}

    with pytest.raises(dc.CheckinError):
        p115_qr_token(_mock_client(lambda r: httpx.Response(200, json={"state": 0, "message": "err"})))

    seen = []

    def status_handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"state": 1, "data": {"status": 2}})

    assert p115_qr_status(_mock_client(status_handler), {"uid": "u", "time": 1, "sign": "s"}) == 2
    assert "uid=u" in str(seen[0].url) and "sign=s" in str(seen[0].url)

    cookie = p115_qr_fetch_cookie(
        _mock_client(lambda r: httpx.Response(200, json={"cookie": {"UID": "123_A1_1", "CID": "c", "SEID": "s"}})),
        "qr-uid-1",
    )
    assert cookie == "UID=123_A1_1; CID=c; SEID=s"

    cookie = p115_qr_fetch_cookie(
        _mock_client(lambda r: httpx.Response(200, json={"state": 1, "data": {"cookie": {"UID": "1", "CID": "c"}}})),
        "qr-uid-1",
    )
    assert cookie == "UID=1; CID=c"

    with pytest.raises(dc.CheckinError):
        p115_qr_fetch_cookie(_mock_client(lambda r: httpx.Response(200, json={"cookie": {}})), "qr-uid-1")

    assert p115_qr_image_url("qr-uid-1").endswith("/qrcode?uid=qr-uid-1")


def test_execute_success_flow_saves_result_and_notifies(monkeypatch, tmp_path: Path) -> None:
    """完整执行：re0 普通成功 + 115 成功 → 保存结果、Cookie 状态正常、发送通知。"""
    plugin = _bare_plugin(tmp_path, {
        "enabled": True, "notify": True, "re0_normal": True, "re0_gambler": True,
        "p115_enabled": True, "re0_cookie": "a=1; cf_clearance=x", "p115_cookie": "UID=123_A1_1; CID=c",
    })
    monkeypatch.setattr(dc, "_make_client", lambda proxy="", timeout=30.0: _DummyClient())
    monkeypatch.setattr(dc, "re0_discover_action", lambda client, cookie, ua: ("f" * 40, None))
    monkeypatch.setattr(dc, "re0_checkin", lambda client, cookie, ua, action, gambler=False: {
        "status": "success", "message": "签到成功" if not gambler else "赌狗签到成功"})
    monkeypatch.setattr(dc, "p115_checkin", lambda client, cookie: {
        "status": "success", "message": "签到成功，连续签到 5 天，获得 10 积分"})

    result = plugin._try_execute("manual")
    assert result is not None
    assert [i["label"] for i in result["items"]] == ["re0 普通签到", "re0 赌狗签到", "115 枫叶签到"]
    assert all(i["status"] == "success" for i in result["items"])
    saved = json.loads((tmp_path / dc.RESULT_FILE).read_text(encoding="utf-8"))
    assert saved["items"] == result["items"]
    state_path = tmp_path / dc.STATE_FILE
    state = json.loads(state_path.read_text(encoding="utf-8")) if state_path.exists() else {}
    assert state.get("re0_invalid", False) is False
    assert state.get("p115_invalid", False) is False
    assert len(plugin._notices) == 1
    notice = plugin._notices[0]
    assert notice["title"] == "每日签到"
    assert "re0 普通签到：签到成功" in notice["text"]
    assert "115 枫叶签到" in notice["text"]


def test_execute_invalid_cookie_sets_state_and_notice_hint(monkeypatch, tmp_path: Path) -> None:
    """Cookie 失效：记录失效状态并在通知里给出替换 Cookie / 扫码的修复方法。"""
    plugin = _bare_plugin(tmp_path, {
        "enabled": True, "notify": True, "re0_normal": True, "re0_gambler": False,
        "p115_enabled": True, "re0_cookie": "a=1", "p115_cookie": "UID=123_A1_1",
    })
    monkeypatch.setattr(dc, "_make_client", lambda proxy="", timeout=30.0: _DummyClient())
    monkeypatch.setattr(dc, "re0_discover_action", lambda client, cookie, ua: (
        None, {"status": "invalid_cookie", "message": "re0.me 返回 403（Cloudflare）"}))
    monkeypatch.setattr(dc, "p115_checkin", lambda client, cookie: {
        "status": "invalid_cookie", "message": "115 Cookie 已失效：请重新登录"})

    result = plugin._try_execute("cron")
    assert result is not None
    notices = plugin._notices[0]
    assert notices["title"] == "每日签到：Cookie 已失效"
    assert "替换「re0 Cookie」并保存" in notices["text"]
    assert "115 扫码登录" in notices["text"]
    state = json.loads((tmp_path / dc.STATE_FILE).read_text(encoding="utf-8"))
    assert state["re0_invalid"] is True and "403" in state["re0_reason"]
    assert state["p115_invalid"] is True and "请重新登录" in state["p115_reason"]


def test_onlyonce_and_disabled_do_not_notify(monkeypatch, tmp_path: Path) -> None:
    """notify 关闭时不发通知；没有启用任何任务时记录警告。"""
    plugin = _bare_plugin(tmp_path, {"enabled": True, "notify": False, "re0_normal": False, "p115_enabled": False})
    result = plugin._try_execute("cron")
    assert result is not None and result["items"] == []
    assert plugin._notices == []
    assert plugin._notification_title(result) == "每日签到：未启用任何任务"


def test_init_plugin_clears_invalid_flag_when_cookie_replaced(tmp_path: Path) -> None:
    """替换 Cookie 保存后（init_plugin）自动清除失效标记，无需重启。"""
    plugin = _bare_plugin(tmp_path)
    old_cookie = "a=1; cf_clearance=old"
    plugin._save_state({
        "re0_invalid": True, "re0_reason": "403", "re0_cookie_hash": cookie_hash(old_cookie),
        "p115_invalid": True, "p115_reason": "99", "p115_cookie_hash": cookie_hash("UID=1_A1_1"),
    })

    plugin.init_plugin({
        "enabled": True, "cron": "5 8 * * *",
        "re0_cookie": "a=1; cf_clearance=new", "p115_cookie": "UID=2_A1_2; CID=c",
    })
    state = plugin._load_state()
    assert state["re0_invalid"] is False and state["re0_reason"] == ""
    assert state["p115_invalid"] is False
    assert state["re0_cookie_hash"] == cookie_hash("a=1; cf_clearance=new")
    assert state["p115_cookie_hash"] == cookie_hash("UID=2_A1_2; CID=c")

    # 若 Cookie 未变化，失效标记保留
    plugin._save_state({"re0_invalid": True, "re0_reason": "403", "re0_cookie_hash": cookie_hash("a=1")})
    plugin.init_plugin({"enabled": True, "cron": "5 8 * * *", "re0_cookie": "a=1"})
    assert plugin._load_state()["re0_invalid"] is True


def test_init_plugin_onlyonce_queues_job(monkeypatch, tmp_path: Path) -> None:
    """保存配置勾选「立即签到」时清除开关并排队一次性任务。"""
    plugin = _bare_plugin(tmp_path)
    queued = []
    monkeypatch.setattr(dc.scheduler_sdk, "add_plugin_once_job",
                        lambda *args, **kwargs: queued.append((args, kwargs)) or True)
    plugin.init_plugin({"enabled": True, "onlyonce": True, "cron": "5 8 * * *"})
    assert plugin._config["onlyonce"] is False
    assert plugin._saved_configs and plugin._saved_configs[-1]["onlyonce"] is False
    assert len(queued) == 1
    assert queued[0][0][0] == "DailyCheckIn" and queued[0][0][1] == dc.RUN_ONCE_JOB_ID


def test_api_run_requires_enabled_and_returns_result(monkeypatch, tmp_path: Path) -> None:
    """手动签到接口：未启用直接报错；启用后同步返回结果。"""
    plugin = _bare_plugin(tmp_path, {"enabled": False})
    r = plugin.api_run()
    assert r.success is False

    plugin = _bare_plugin(tmp_path, {"enabled": True, "re0_normal": False, "p115_enabled": True,
                                     "p115_cookie": "UID=123_A1_1; CID=c"})
    monkeypatch.setattr(dc, "_make_client", lambda proxy="", timeout=30.0: _DummyClient())
    monkeypatch.setattr(dc, "p115_checkin", lambda client, cookie: {"status": "already", "message": "今日已签到"})
    r = plugin.api_run()
    assert r.success is True
    assert r.data["items"][0]["status"] == "already"
    assert r.message == "每日签到"


def test_api_clear_log(tmp_path: Path) -> None:
    """清空日志：已有日志与日志文件不存在两种情况都能正常清空。"""
    plugin = _bare_plugin(tmp_path)
    r = plugin.api_clear_log()
    assert r.success is True
    assert (tmp_path / dc.LOG_FILE).exists() and (tmp_path / dc.LOG_FILE).read_text() == ""

    (tmp_path / dc.LOG_FILE).write_text("line1\nline2\n", encoding="utf-8")
    r = plugin.api_clear_log()
    assert r.success is True
    assert (tmp_path / dc.LOG_FILE).read_text() == ""


def test_log_written_and_read(tmp_path: Path) -> None:
    """运行日志能写入并读回。"""
    plugin = _bare_plugin(tmp_path)
    plugin._log("INFO", "测试日志一条")
    logs = plugin._read_logs(10)
    assert len(logs) == 1 and "测试日志一条" in logs[0]


def test_qr_step_success_applies_cookie(monkeypatch, tmp_path: Path) -> None:
    """扫码确认后：换取 Cookie → 写入配置 → 清除失效标记 → 会话成功 → 发送通知。"""
    plugin = _bare_plugin(tmp_path, {"enabled": True, "notify": True, "p115_cookie": "UID=1_A1_1; CID=old"})
    plugin._save_state({"p115_invalid": True, "p115_reason": "已失效", "p115_cookie_hash": cookie_hash("UID=1_A1_1; CID=old")})
    plugin._save_qr_session({"uid": "qr1", "time": 1, "sign": "s", "status": "waiting", "created_at": __import__("time").time()})

    monkeypatch.setattr(dc, "_make_client", lambda proxy="", timeout=30.0: _DummyClient())
    monkeypatch.setattr(dc, "p115_qr_status", lambda client, session: 2)
    monkeypatch.setattr(dc, "p115_qr_fetch_cookie", lambda client, uid: "UID=2_A1_2; CID=new; SEID=n")

    assert plugin._qr_step() is True
    session = plugin._load_qr_session()
    assert session["status"] == "success" and "已更新" in session["message"]
    assert plugin._config["p115_cookie"] == "UID=2_A1_2; CID=new; SEID=n"
    assert plugin._saved_configs[-1]["p115_cookie"] == "UID=2_A1_2; CID=new; SEID=n"
    state = plugin._load_state()
    assert state["p115_invalid"] is False
    assert state["p115_cookie_hash"] == cookie_hash("UID=2_A1_2; CID=new; SEID=n")
    assert len(plugin._notices) == 1
    assert "115 Cookie 已更新" in plugin._notices[0]["title"]


def test_qr_step_scanned_and_expired(monkeypatch, tmp_path: Path) -> None:
    """已扫码待确认时更新状态并继续轮询；二维码过期时结束会话。"""
    import time as _time

    plugin = _bare_plugin(tmp_path)
    plugin._save_qr_session({"uid": "qr1", "time": 1, "sign": "s", "status": "waiting", "created_at": _time.time()})
    monkeypatch.setattr(dc, "_make_client", lambda proxy="", timeout=30.0: _DummyClient())
    monkeypatch.setattr(dc, "p115_qr_status", lambda client, session: 1)
    assert plugin._qr_step() is False
    assert plugin._load_qr_session()["status"] == "scanned"

    monkeypatch.setattr(dc, "p115_qr_status", lambda client, session: -1)
    assert plugin._qr_step() is True
    assert plugin._load_qr_session()["status"] == "expired"

    # 已过期的会话不再轮询
    monkeypatch.setattr(dc, "p115_qr_status", lambda client, session: pytest.fail("expired session should stop"))
    assert plugin._qr_step() is True


def test_qr_step_network_error_keeps_session(monkeypatch, tmp_path: Path) -> None:
    """查询状态临时失败时保留会话继续重试。"""
    import time as _time

    plugin = _bare_plugin(tmp_path)
    plugin._save_qr_session({"uid": "qr1", "time": 1, "sign": "s", "status": "waiting", "created_at": _time.time()})
    monkeypatch.setattr(dc, "_make_client", lambda proxy="", timeout=30.0: _DummyClient())

    def boom(client, session):
        raise dc.CheckinError("timeout")

    monkeypatch.setattr(dc, "p115_qr_status", boom)
    assert plugin._qr_step() is False
    session = plugin._load_qr_session()
    assert session["status"] == "waiting"
    assert "重试中" in session["message"]


def test_api_115_qr_start_saves_session(monkeypatch, tmp_path: Path) -> None:
    """生成二维码接口：保存会话并启动线程（线程用桩替代，不真正轮询）。"""
    plugin = _bare_plugin(tmp_path)
    monkeypatch.setattr(dc, "_make_client", lambda proxy="", timeout=30.0: _DummyClient())
    monkeypatch.setattr(dc, "p115_qr_token", lambda client: {"uid": "qr9", "time": 9, "sign": "sig9"})
    started = []
    monkeypatch.setattr(plugin, "_start_qr_thread", lambda session: started.append(session))

    r = plugin.api_115_qr_start()
    assert r.success is True
    session = plugin._load_qr_session()
    assert session["uid"] == "qr9" and session["status"] == "waiting"
    assert started and started[0]["uid"] == "qr9"

    # get_page 在 waiting 时包含二维码图片地址
    page = plugin.get_page()
    blob = json.dumps(page, ensure_ascii=False)
    assert "qrcodeapi.115.com/api/1.0/android/1.0/qrcode?uid=qr9" in blob
    assert "刷新扫码状态" in blob


def test_api_115_qr_start_failure(monkeypatch, tmp_path: Path) -> None:
    """获取二维码失败时返回失败提示。"""
    plugin = _bare_plugin(tmp_path)
    monkeypatch.setattr(dc, "_make_client", lambda proxy="", timeout=30.0: _DummyClient())

    def bad(client):
        raise dc.CheckinError("网络不通")

    monkeypatch.setattr(dc, "p115_qr_token", bad)
    r = plugin.api_115_qr_start()
    assert r.success is False and "网络不通" in r.message


def test_build_form_fields() -> None:
    """配置表单包含全部配置项（启用、通知、立即签到、cron、re0 与 115 字段）。"""
    form = build_form()
    blob = json.dumps(form, ensure_ascii=False)
    for key in ("enabled", "notify", "onlyonce", "cron", "re0_normal", "re0_gambler",
                "re0_cookie", "re0_ua", "re0_proxy", "p115_enabled", "p115_cookie"):
        assert f'"model": "{key}"' in blob


def test_build_page_variants() -> None:
    """详情页：无结果提示、Cookie 失效告警、结果表、扫码区与日志面板。"""
    page = build_page("DailyCheckIn", None, {"re0_invalid": True, "re0_reason": "403"},
                      {"status": "expired", "message": "二维码已过期"}, ["log-line"],
                      enabled=True, flags={"has_re0_cookie": True, "has_p115_cookie": False,
                                           "re0_normal": True, "p115_enabled": True})
    blob = json.dumps(page, ensure_ascii=False)
    assert "re0.me Cookie 已失效：403" in blob
    assert "替换「re0 Cookie」并保存" in blob
    assert "还没有签到记录" in blob
    assert "运行日志" in blob
    assert "115 扫码登录（获取 Cookie）" in blob
    assert "plugin/DailyCheckIn/run" in blob
    assert "plugin/DailyCheckIn/clear_log" in blob

    result = {"finished_at": "2026-12-29 08:05:00", "duration_seconds": 2.1, "trigger": "cron",
              "items": [{"label": "re0 普通签到", "status": "success", "message": "签到成功", "at": "08:05:01"}]}
    page = build_page("DailyCheckIn", result, {}, {"status": "success", "message": "扫码登录成功"},
                      [], enabled=True, flags={"has_p115_cookie": True})
    blob = json.dumps(page, ensure_ascii=False)
    assert "上次签到 2026-12-29 08:05:00" in blob
    assert "re0 普通签到" in blob and "签到成功" in blob
    assert "扫码登录成功" in blob

    page = build_page("DailyCheckIn", {"items": []}, {}, None, [], enabled=False, flags={})
    blob = json.dumps(page, ensure_ascii=False)
    assert "插件未启用" in blob and "上次签到没有执行任何任务" in blob
