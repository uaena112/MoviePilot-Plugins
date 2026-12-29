import json
from pathlib import Path

VER = '1.0.4'
PKG_NOTE = (
    '修复 re0.me 持续 409 action_token_invalid：签到 Server Action 必须携带 GET 首页新签发的安全验证 Cookie '
    'hdh_sa_token，插件改为文档导航请求首页取令牌、丢弃旧令牌并由 Cookie 罐自动携带；日志打印 Cookie 名与令牌状态；'
    '新增 HTTP 428 识别，安全验证类失败不再干等重试间隔并提示出口 IP/UA 一致性。'
)
CHANGELOG = '''### v1.0.4

- 修复 re0.me 持续 409 `action_token_invalid`（“安全验证已更新，请重试”）的真正原因：站点签到 Server Action 要求带上 Cookie `hdh_sa_token`（安全验证令牌），该令牌由 GET 首页时服务端重新签发。插件此前把用户 Cookie 里的旧令牌原样发出、且首页探测不是文档导航请求，拿不到新令牌，因此每次都被拒。
- 首页 GET 改为标准文档导航请求（`upgrade-insecure-requests`、`sec-fetch-dest/mode/site/user`），让站点正常签发安全验证令牌。
- Cookie 统一交给客户端 Cookie 罐管理：写入用户 Cookie 时丢弃旧的 `hdh_sa_token`，签到 POST 自动携带本次新签发的令牌。
- 日志新增诊断：打印已获取的 Cookie 名（不含值）与安全验证 token 是否获取；取不到时提示检查代理出口 IP 与 UA。
- 安全验证类失败不再空等重试间隔，直接重新获取令牌后立即重试；全部重试仍被拒时给出可执行提示。
- 新增 HTTP 428（`action_token_required`）识别。

'''

pkg = Path('package.v3.json')
data = json.loads(pkg.read_text(encoding='utf-8'))
node = data['DailyCheckIn']
node['version'] = VER
hist = {'v' + VER: PKG_NOTE}
for key, val in node.get('history', {}).items():
    if key != 'v' + VER:
        hist[key] = val
node['history'] = hist
pkg.write_text(json.dumps(data, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')

for rel in ('README.md', 'plugins.v3/dailycheckin/README.md'):
    f = Path(rel)
    f.write_text(f.read_text(encoding='utf-8').replace('1.0.3', VER), encoding='utf-8')

rd = Path('plugins.v3/dailycheckin/README.md')
t = rd.read_text(encoding='utf-8')
if '### v1.0.4' not in t:
    t = t.replace('## 六、更新记录\n\n', '## 六、更新记录\n\n' + CHANGELOG + '\n', 1)
    rd.write_text(t, encoding='utf-8')
print('metadata bumped to', VER)
