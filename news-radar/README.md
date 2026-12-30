# Tidings（24 小时私人资讯助手）

> 旧名「资讯雷达」。代码目录、服务名（news-radar*.service）和数据目录（data/radar）保持原名不变，只改显示名。

24 小时抓股票和加密货币快讯，DeepSeek 打 1~5 分，重要的用 **ntfy** 推到 iPhone；手机网页能看信息流、日报、聊天改关注、
生成 Telegram 讨论文案、把资料存进 Notion。只是提醒工具，不是投资建议；小道消息经常是假的。

## 组成

| 部分 | 说明 |
|---|---|
| `news-radar.service` | 抓取 → 去重 → 打分 → 推送前检查 → ntfy 推送；每天三期日报（北京时间 07:30 / 12:30 / 21:00，DeepSeek 半价时段） |
| `news-radar-web.service` | 手机网页后端，只监听 `127.0.0.1:8790`，用 `tailscale serve` 转成 HTTPS |
| `web/` | 手机网页（PWA，苹果液态玻璃风格），接口见 [web/API.md](web/API.md) |

推送只用 ntfy（+ 可选的网页推送）。Telegram 只在两处出现：抓取公开频道（来源，只读），以及网页上**手动点“发送到群”**时用专用机器人发讨论文案（绝不自动发）。

## 数据保留

- 信息流只是缓存：没收藏的消息，北京时间过了当天就只剩**标题、来源、原网页链接**（正文、摘要、配图删掉），30 天后整条删掉；
- 点「收藏」的完整图文永久留在网页的「收藏」里；真正要长期保存的再一键存进 Notion；
- 配图缓存在 `data/radar/img/`（缩到宽 900，单张最多 4MB），没人用的图自动删掉。

## 固定时刻和三端分工（12-07）

- **手机（Tidings 网页）管看和判断**：「今天」页签——07:30「今日三件事」、12:30 午报、21:00 晚报，顶上一键听（通勤）；
  22:30–07:00 勿扰（关注标的的 5 分大事照推），其余时间只推 5 分；每条看完四个按钮：收藏 / 问 Vesper / 存 Notion / 这类少推。
- **Mini PC 管 24 小时**：抓取、打分、日报、推送、少推规则、收藏全在这里，Mac 关机也照常。
- **Mac（Deck）管在 Mac 上做**：Mac 在线时，Deck 的 memsync 每 5 分钟顺手做三件事——拉手机收藏到 Deck 资讯页、
  把 Agent 做完/磁盘快满推到手机（只这两类）、用 Vesper 的声音（本机 Qwen3-TTS）合成日报口播传回来（锁屏能听）。
  Mac 关机时：没有 Vesper 音频就退回手机朗读（锁屏会停，界面写明），其他功能不受影响。
- 清理、磁盘这些 Mac 功能不搬到手机。

## 爆款页（12-30，产品机会雷达）

给做产品用（3D 打印 + 小硬件 + 定制，先做新加坡），和股票快讯完全分开：
- 客户群（可在网页「调整」或让 Vesper 改）：影像玩家、桌面创客小硬件（主线），HDB 家居适配（副线），变现与合规（横向）；
- 来源：Hackaday、Hackster、CNX、Adafruit、3D Printing Industry、Prusa、Yanko、PetaPixel、Product Hunt、Hacker News、Reddit、新加坡热搜、TheSmartLocal、Vulcan Post，加按客户群拼的新加坡 Google 新闻搜索（可用 site:），每 1~2 小时抓一次；
- 本机初筛：屏蔽词、7 天跨源去重、关键词打本地分，不花 DeepSeek；
- 每天 20:30（半价时段）一次 DeepSeek：机会卡（信号/为什么/可以做/怎么领先/要验证/这周先做）+ 灵感果实（借鉴欧美新品 → 新加坡化 → 你的版本），周日那次顺带写本周趋势；每张卡都要过三条硬门槛：比较前沿、新加坡比较缺、自己做得出来，缺一条不出卡；
- 好机会推一条（一天最多一条，勿扰不推）；收藏/跟进/不感兴趣会影响下次分析。代码 `radar/hits.py`，接口见 web/API.md「爆款」。

## 省钱设计（DeepSeek）

| 环节 | 做法 | 调用次数 |
|---|---|---|
| 打分前 | 本机初筛：广告/抽奖/招聘、单纯价格点位播报（涨跌 < 10%）直接本地打分；关注标的、带紧急词的永远送模型 | 省掉一部分批次 |
| 打分 | 跨源去重后才打分；普通消息攒满 20 条或等 45 秒再一批，关注股、A 级官方、紧急词立刻打；3 小时前的旧闻只用规则 | 每批 1 次（每天上限 400 批） |
| 推送前检查 | 只对要推的那几条 | 每天个位数 |
| 日报 | 一期一次调用，「今日三件事」、口播稿都在同一次里；时段都在 DeepSeek 半价时段 | 每天 3 次 |
| 这类少推 | 本机话题表认类别，不调模型；规则在本地降分 | 0 |
| 爆款页 | 本机初筛；每天一次深度分析（周日顺带写趋势，不多调）；手动分析每天最多 3 次 | 每天 1 次 |
| 问 Vesper | 只在点了才调用，一次 | 按需 |
| 口播 | Mac 本机合成（Vesper 声音），不花 API | 0 |
| Mac 事件推送 | 规则判断，不调模型 | 0 |

- 默认模型 `deepseek-flash`（旧名 deepseek-chat 已停用；Mini PC 的 `DEEPSEEK_MODEL` 设了就以它为准），关思考模式。
- 固定的系统提示词放最前、易变内容放后面，吃满缓存命中（命中价便宜约 50 倍）；usage 表按用途记账并记下缓存命中 token（`thit`），设置页显示今天调用次数和估算花费。

## 代码

- `radar/engine.py` 主循环；`sources.py` 来源；`scorer.py` 打分和推送前检查；`notify.py` 推送；`store.py` SQLite
- `radar/digest.py` 日报（参考 Deck 的 Vesper 日报：一期一次 DeepSeek 调用，只能引用候选编号，附口播稿）
- `radar/web.py` 网页后端；`assistant.py` 聊天（函数调用改关注/设置/查消息/存 Notion）；`draft.py` 讨论文案和发群；`notion.py` 存 Notion
- `radar/images.py` 配图（RSS/Telegram 图或原文 og:image，防内网地址，缓存缩小）；`memory.py` Vesper 长期记忆中心（和 Mac 同步）
- `radar/llm.py` 网页、日报、文案共用的 DeepSeek 调用，每次都按用途记账（usage 表，含缓存命中）
- `radar/less.py`「这类以后少推」规则；`radar/macbridge.py` Mac（Deck）分工通道：事件推送、收藏、口播音频

## 安装（Mini PC，不需要 sudo）

```bash
git clone -b feature/news-radar <仓库地址> ~/news-radar-app     # 和 ~/ai-council 分开，不影响机器人
bash ~/news-radar-app/news-radar/deploy/install.sh               # 备份 → 独立 venv → 离线测试 → 装服务（默认试运行）
```

- 数据 `~/ai-council/data/radar/`，配置 `~/ai-council/runtime/radar/.env`（600），日志 `~/ai-council/logs/radar/`；都不进 Git。
- DeepSeek Key 只读 `~/ai-council/runtime/deepseek/.env`，不读别的机器人 Token。
- 试运行确认没问题后：删掉 `runtime/radar/.env` 里的 `RADAR_DRY_RUN=1`，`systemctl --user restart news-radar`。

### 手机网页

```bash
sudo tailscale set --operator=$USER            # 只要一次（用户本人运行）
tailscale serve --bg --https=8443 http://127.0.0.1:8790
cd ~/news-radar-app/news-radar && ~/.local/share/news-radar/venv/bin/python -m radar login-qr   # 终端里出二维码（10 分钟有效、只能用一次）
```
iPhone 相机扫码，Safari 打开就已登录。扫不了就用 `login-code`（6 位一次性登录码，手打）或 `web-url`（带口令的长链接）。
iPhone Safari 打开链接 → 分享 → 添加到主屏幕。网页推送要从主屏幕图标打开后再开。

### ntfy

新装默认只开网页推送（iPhone 不用另装 App，内容端到端加密）；装不上 pywebpush 的机器自动退回 ntfy。以前用过 ntfy 的保持不变。
想用 ntfy（安卓推荐）：`python -m radar ntfy-topic` 显示订阅地址，手机装 ntfy App 订阅，再在网页设置里打开 ntfy。主题名相当于密码。

### 睡眠和搬家

- 机器睡过一觉（Mac 合盖、主机休眠）醒来时，8 分钟内要推的大事合成一条「刚才错过了 N 条重要消息」，不会一条条轰炸；日报晚到 2 小时内照出。
- 搬到另一台机器：旧机器 `python -m radar export tidings.tar.gz`，新机器先停服务再 `python -m radar import tidings.tar.gz`。带走收藏、关注、少推规则、设置、记忆和 ntfy 主题；不带登录口令和网页推送订阅，手机重新扫码、重新开一次通知。新机器原有数据先挪进 backups/，不删除。

### Notion

1. notion.so/profile/integrations 新建“内部集成”，复制 Token；
2. 存档数据库右上角 ··· → 连接 → 选这个集成；
3. 网页“我的 → Notion”填 Token 和数据库链接。能识别的列：标题、类型（单选）、标的（多选）、分数（数字）、链接（网址）、来源、时间（日期）、传闻（勾选）。

### 讨论文案发到 Telegram 群（可选）

BotFather 新建专用机器人 → 拉进讨论群 → 在群里发一句话 → 网页“我的 → Telegram”填 Token、选群。

## 命令

```
python -m radar run | probe | test-push | ntfy-topic | web | web-url | login-code | login-qr [--json] | mem-approve ID | export 文件 | import 文件 | demo
```
`demo` 用假数据起本地网页（口令 `demo`，DeepSeek/Notion/Telegram 都是假的），给前端调试用：
`RADAR_DATA=/tmp/rd AI_COUNCIL_HOME=/tmp/rd python -m radar demo`

## 测试

```
cd news-radar && python3 -m unittest discover -s tests -t .
```
