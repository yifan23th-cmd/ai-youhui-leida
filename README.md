# AI 官方优惠雷达 · ai-youhui-leida

每天**北京时间 21:00**，借用 GitHub 的云端服务器（GitHub Actions）自动巡检公开渠道，发现 **ChatGPT Plus / OpenAI** 或 **Google AI Pro / Gemini** 的新优惠线索，或官方页面内容变动；**每 3 天把这些发现汇总成一封邮件**发到你的 QQ 邮箱（微信可同步收到提醒），不是每天发信。

它只靠 GitHub 的服务器跑，**你的电脑开不开机、WorkBuddy 开不开都不影响**。

## 它怎么跑

- **每天 21:00 巡检采集**：把当天的新线索、官方页面变动记进仓库里的「待汇总」名单；没到发信日就只记录、不发信。
- **每 3 天（从上一次成功发信那天算起）**：把最近 3 天攒下来的新线索和页面变动汇总成一封邮件发出，发完清空「待汇总」。即使 3 天里没有变化，也会发一封「近 3 天无新变化」报平安。
- 想手动提前发一封：**Actions → AI 官方优惠雷达 → Run workflow**，勾上 `force`（忽略 3 天间隔，立即发一封汇总）。

## 它每天检查什么

1. **16 组 Google News 检索词**（中 / 英 / 日 / 韩 / 印地语）——标题里同时出现「产品词（Google AI Pro、Gemini、ChatGPT、OpenAI…）」和「优惠词（free / trial / offer / 免费 / 试用 / 無料 / 무료…）」才算命中；已经见过的条目只记一次，之后不再重复报。只把**最近 72 小时内发布**的线索算作新线索，每封邮件最多列出 60 条。Google News 被拦截时自动改用 Bing / Yahoo 新闻的检索接口。
2. **6 个官方页面**：Google One 的 Career Certificates 条款页、Google One 套餐页、Google 官方博客 Gemini、ChatGPT 定价页、OpenAI 新闻、ChatGPT Plus 帮助页。每天抓正文算指纹，指纹变了就记下来，在下一封汇总邮件里提示，让你点开人工核对。（正文里的「2 days ago / 3 小时前」这类相对时间会先被忽略，不然每天都算“变了”；`openai.com/chatgpt/pricing/` 会自动跳到 ChatGPT 定价页，所以只监控后者，不重复报。）

## 它做不到什么（提前说清楚）

- 只负责「发现线索」，**不判断真假，也不替你注册、填表、付款**；每条线索是否官方 / 官方合作方、地区限制、是否要绑卡，仍要你点开核对。
- 搜不到：登录后才看到的定向优惠、邮箱推送、App 内弹窗、私密群消息。
- Google 新闻收录有延迟，当天上线又当天结束的活动可能抓不到。

## 配置（只做一次）

在 GitHub 仓库页面点 **Settings → Secrets and variables → Actions → New repository secret**，添加三个 Secret：

| 名称 | 填什么 |
| --- | --- |
| `SMTP_USER` | 你的 QQ 邮箱地址（如 `xxxx@qq.com`） |
| `SMTP_PASS` | QQ 邮箱「SMTP 授权码」（不是 QQ 密码；QQ 邮箱网页版 → 设置 → 账户 → POP3/IMAP/SMTP → 开启 SMTP → 生成授权码） |
| `MAIL_TO` | 收提醒的邮箱（可和 `SMTP_USER` 相同，也可以留空） |

配好之后不需要再做任何操作。

## 文件说明

| 路径 | 作用 |
| --- | --- |
| `scripts/promo_radar.py` | 巡检脚本（只用 Python 标准库；顶部 `RSS_QUERIES` / `WATCH_PAGES` / `SUMMARY_EVERY_DAYS` 想改就改，默认 3 天一封汇总） |
| `.github/workflows/promo-radar.yml` | 定时任务：每天 UTC 13:00（北京 21:00）巡检采集一次，并把巡检记录写回 `state/` |
| `state/seen.json` | 自动生成：已见过的线索、各官方页面指纹、待汇总名单、上次汇总发信时间、上次运行时间 |

## 费用

- GitHub Actions：**公开仓库免费、不限分钟**。
- QQ 邮箱 SMTP：免费。
- 整个仓库里不含任何密码或邮箱，敏感信息只存在仓库的 Secrets 里。
