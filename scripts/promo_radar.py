#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""AI 官方优惠雷达：每天巡检公开渠道，把发现的新线索/官方页面变动先攒起来，
每 3 天汇总成一封邮件提醒（不是每天发信）。
只依赖 Python 标准库，放在 GitHub Actions 上运行。"""

import gzip
import hashlib
import html as html_lib
import json
import os
import re
import smtplib
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.header import Header
from email.message import EmailMessage
from email.utils import formataddr, parsedate_to_datetime
from urllib.parse import quote
from urllib.request import Request, urlopen

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STATE_PATH = os.path.join(ROOT, "state", "seen.json")
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/141.0.0.0 Safari/537.36")
BJ = timezone(timedelta(hours=8))

# ============ 想改内容就改这里 ============

# 1) 新闻检索词：(hl, gl, ceid, 关键词)
RSS_QUERIES = [
    ("en-US", "US", "US:en", "Google AI Pro free trial"),
    ("en-US", "US", "US:en", "Google One AI Premium offer"),
    ("en-US", "US", "US:en", "Gemini Pro free offer"),
    ("en-US", "US", "US:en", "Google AI Pro student offer"),
    ("en-US", "US", "US:en", "ChatGPT Plus discount"),
    ("en-US", "US", "US:en", "ChatGPT Plus free trial"),
    ("en-US", "US", "US:en", "ChatGPT Go free"),
    ("en-US", "US", "US:en", "OpenAI ChatGPT offer"),
    ("zh-CN", "CN", "CN:zh-Hans", "Google AI Pro 免费试用"),
    ("zh-CN", "CN", "CN:zh-Hans", "ChatGPT Plus 免费 优惠"),
    ("ja", "JP", "JP:ja", "Google AI Pro 無料 キャンペーン"),
    ("ja", "JP", "JP:ja", "ChatGPT Plus 無料"),
    ("ko", "KR", "KR:ko", "Google AI Pro 무료"),
    ("ko", "KR", "KR:ko", "ChatGPT Plus 무료"),
    ("en-IN", "IN", "IN:en", "Google AI Pro free offer"),
    ("en-IN", "IN", "IN:en", "ChatGPT Plus free offer"),
]

# 2) 新闻源（按顺序尝试；哪个能用就一直用它，失败多的自动放弃）
BING_MKT = {"en-US": "en-US", "zh-CN": "zh-CN", "ja": "ja-JP", "ko": "ko-KR", "en-IN": "en-IN"}
NEWS_PROVIDERS = [
    ("google", lambda q, hl, gl, ceid: "https://news.google.com/rss/search?q=" + quote(q) + "&hl=" + hl + "&gl=" + gl + "&ceid=" + ceid),
    ("bing", lambda q, hl, gl, ceid: "https://www.bing.com/news/search?q=" + quote(q) + "&format=rss&mkt=" + BING_MKT.get(hl, "en-US")),
    ("yahoo", lambda q, hl, gl, ceid: "https://news.search.yahoo.com/rss?p=" + quote(q)),
]

# 3) 官方页面：每次抓正文算指纹，变了就提醒
#    注意：openai.com/chatgpt/pricing/ 会 301 跳到 chatgpt.com/pricing，是同一个页面，
#    所以只留「ChatGPT 定价页」这一个地址，别重复监控（否则一处变化会报成两处）。
WATCH_PAGES = [
    ("Google One 条款 · Career Certificates 2026", "https://one.google.com/offer/terms-and-conditions/google-career-certificates-2026"),
    ("Google One 套餐页", "https://one.google.com/about/plans"),
    ("Google 官方博客 · Gemini", "https://blog.google/products/gemini/"),
    ("ChatGPT 定价页", "https://chatgpt.com/pricing"),
    ("OpenAI 新闻", "https://openai.com/news/"),
    ("ChatGPT Plus 帮助页", "https://help.openai.com/en/articles/6950777-what-is-chatgpt-plus"),
]

# 4) 过滤规则：标题必须同时命中「产品词」和「优惠词」
PRODUCT_RE = re.compile(
    r"(google\s*ai\s*pro|gemini|google\s*one|chatgpt|openai|gpt-?\d|sora|antigravity)", re.I)
PROMO_RE = re.compile(
    r"(free|trial|offer|discount|promo|deal|coupon|student|giveaway|no[- ]cost|"
    r"免费|试用|优惠|学生|折扣|活动|领取|赠送|"
    r"無料|キャンペーン|割引|"
    r"무료|할인|프로모션)", re.I)

# 5) 汇总发信间隔：每天巡检采集，满 N 天汇总发一封邮件
SUMMARY_EVERY_DAYS = 3
MAX_PENDING_ITEMS = 300

# ==========================================

LAST_ERR = {"url": "", "err": ""}


def fetch(url, timeout=20, attempts=2):
    last = ""
    for _ in range(attempts):
        try:
            req = Request(url, headers={
                "User-Agent": UA,
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                "Accept-Language": "en-US,en;q=0.9,zh-CN;q=0.8,ja;q=0.7,ko;q=0.6",
            })
            with urlopen(req, timeout=timeout) as r:
                data = r.read()
                if (r.headers.get("Content-Encoding") or "").lower() == "gzip":
                    data = gzip.decompress(data)
                enc = r.headers.get_content_charset() or "utf-8"
                return data.decode(enc, errors="replace")
        except Exception as e:
            last = repr(e)[:160]
            if attempts > 1:
                time.sleep(1.5)
    LAST_ERR["url"] = url
    LAST_ERR["err"] = last
    print("[抓取失败]", url, "::", last)
    return None


def parse_rss(xml_text):
    out = []
    try:
        root = ET.fromstring(xml_text.lstrip("\ufeff \r\n\t"))
    except Exception:
        return out
    for it in root.iter("item"):
        title = (it.findtext("title") or "").strip()
        link = (it.findtext("link") or "").strip()
        pub = (it.findtext("pubDate") or "").strip()
        src = it.find("source")
        src = (src.text or "").strip() if src is not None else ""
        if title and link:
            out.append((html_lib.unescape(title), link, pub, src))
    return out


def page_text(raw_html):
    t = re.sub(r"(?is)<(script|style|noscript|svg)[^>]*>.*?</\1>", " ", raw_html)
    t = re.sub(r"(?s)<[^>]+>", " ", t)
    t = html_lib.unescape(t)
    return re.sub(r"\s+", " ", t).strip()


# 指纹算法版本：2 = 算指纹前忽略「2 days ago」这类相对时间（第 1 版没忽略，帮助页会天天误报）
FP_ALGO = 2
REL_TIME_RE = re.compile(
    r"\b(?:an?|one|\d+)\s*(?:seconds?|secs?|minutes?|mins?|hours?|hrs?|days?|weeks?|months?|years?)\s+ago\b"
    r"|\bin\s+(?:an?|one|\d+)\s*(?:seconds?|secs?|minutes?|mins?|hours?|hrs?|days?|weeks?|months?|years?)\b"
    r"|\d+\s*(?:秒|分钟|小时|天|周|个月|年)前"
    r"|\d+\s*(?:秒|分|時間|日|週間|か月|ヶ月|年)前"
    r"|\d+\s*(?:초|분|시간|일|주|개월|년)\s*전",
    re.I)


def digest(text):
    # 相对时间每天都在变（例如帮助页的 "Updated: 2 days ago" 明天就成 "3 days ago"），
    # 算指纹前先统一抹掉，免得官方页面明明没改却天天报“有变动”。
    text = REL_TIME_RE.sub("<reltime>", text)
    return hashlib.sha256(text.encode("utf-8", "ignore")).hexdigest()[:20]


def item_key(title):
    return hashlib.sha1(re.sub(r"\W+", "", title.lower()).encode("utf-8")).hexdigest()[:16]


def is_recent(pub, hours=72):
    """发布时间在最近 N 小时内才当成新鲜线索；时间解析不出来就当新鲜。"""
    if not pub:
        return True
    try:
        dt = parsedate_to_datetime(pub)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt >= datetime.now(timezone.utc) - timedelta(hours=hours)
    except Exception:
        return True


def load_state():
    try:
        with open(STATE_PATH, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def save_state(state):
    os.makedirs(os.path.dirname(STATE_PATH), exist_ok=True)
    with open(STATE_PATH, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=1, sort_keys=True)


def send_mail(subject, body):
    host = os.environ.get("SMTP_HOST", "smtp.qq.com")
    port = int(os.environ.get("SMTP_PORT", "465"))
    user = os.environ.get("SMTP_USER", "").strip()
    pwd = os.environ.get("SMTP_PASS", "").strip()
    to_addr = os.environ.get("MAIL_TO", "").strip() or user
    if not user or not pwd:
        print("[跳过发信] 没有配置 SMTP_USER / SMTP_PASS")
        return False
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = formataddr((str(Header("AI优惠雷达", "utf-8")), user))
    msg["To"] = to_addr
    msg.set_content(body)
    if port == 465:
        with smtplib.SMTP_SSL(host, port, timeout=40) as s:
            s.login(user, pwd)
            s.send_message(msg)
    else:
        with smtplib.SMTP(host, port, timeout=40) as s:
            s.starttls()
            s.login(user, pwd)
            s.send_message(msg)
    return True


def main():
    now = datetime.now(BJ)
    stamp = now.strftime("%Y-%m-%d %H:%M")
    state = load_state()
    first_run = "items" not in state
    seen = state.setdefault("items", {})
    pages = state.setdefault("pages", {})
    pending = state.setdefault("pending", {})
    pending.setdefault("items", [])
    pending.setdefault("pages", [])

    provider_ok = {name: 0 for name, _ in NEWS_PROVIDERS}
    provider_fail = {name: 0 for name, _ in NEWS_PROVIDERS}
    provider_err = {}
    active_idx = None

    def fetch_news(hl, gl, ceid, q):
        nonlocal active_idx
        order = []
        if active_idx is not None:
            order.append(active_idx)
        order += [i for i in range(len(NEWS_PROVIDERS)) if i != active_idx]
        for i in order:
            name, builder = NEWS_PROVIDERS[i]
            if provider_fail[name] >= 4:
                continue
            xml_text = fetch(builder(q, hl, gl, ceid), timeout=15, attempts=1)
            if not xml_text:
                provider_fail[name] += 1
                provider_err[name] = LAST_ERR.get("err", "")
                continue
            items = parse_rss(xml_text)
            if not items:
                provider_fail[name] += 1
                provider_err[name] = "返回的不是 RSS（可能被重定向或拦截）"
                continue
            provider_ok[name] += 1
            active_idx = i
            return items
        return None

    rss_total = rss_hits = 0
    new_items = []
    for hl, gl, ceid, q in RSS_QUERIES:
        items = fetch_news(hl, gl, ceid, q)
        if not items:
            continue
        for title, link, pub, src in items:
            rss_total += 1
            if not (PRODUCT_RE.search(title) and PROMO_RE.search(title)):
                continue
            rss_hits += 1
            k = item_key(title)
            if k in seen:
                continue
            rec = {"title": title, "link": link, "source": src, "pub": pub, "first_seen": stamp}
            seen[k] = now.strftime("%Y-%m-%d")
            if not first_run and is_recent(pub):
                new_items.append(rec)
        time.sleep(0.3)

    rss_ok = sum(provider_ok.values())

    pages_ok = 0
    changed_pages = []
    for name, url in WATCH_PAGES:
        raw = fetch(url)
        if not raw:
            continue
        pages_ok += 1
        fp = digest(page_text(raw))
        old = pages.get(url)
        if not old:
            pages[url] = {"name": name, "fp": fp, "algo": FP_ALGO, "changed_at": ""}
        elif old.get("algo") != FP_ALGO:
            # 指纹规则刚升级（老记录没有 algo 字段）：旧指纹是上一版规则算的，没法直接比，
            # 这里只按新规则把当前指纹重存一遍，不报“页面有变动”。
            old.update({"name": name, "fp": fp, "algo": FP_ALGO})
        elif old.get("fp") != fp:
            pages[url] = {"name": name, "fp": fp, "algo": FP_ALGO, "changed_at": stamp}
            changed_pages.append((name, url, stamp))
        time.sleep(0.3)

    # 只保留还在监控的页面（顺手清掉已删除的旧 URL，比如重复的 OpenAI 定价页）
    watched_urls = set(u for _, u in WATCH_PAGES)
    state["pages"] = pages = {u: v for u, v in pages.items() if u in watched_urls}

    cut_day = (now - timedelta(days=110)).strftime("%Y-%m-%d")
    state["items"] = seen = {
        k: (v if isinstance(v, str) else str(v.get("first_seen", ""))[:10])
        for k, v in seen.items()
    }
    state["items"] = seen = {k: v for k, v in seen.items() if v >= cut_day}

    # ---- 把本次巡检发现累加到「待汇总」里，等汇总日一起发 ----
    if not first_run:
        pending["items"].extend(new_items)
        pending["items"] = pending["items"][-MAX_PENDING_ITEMS:]
        changed_by_url = {p.get("url"): p for p in pending["pages"] if isinstance(p, dict)}
        for name, url, ch_at in changed_pages:
            changed_by_url[url] = {"name": name, "url": url, "changed_at": ch_at}
        pending["pages"] = list(changed_by_url.values())

    state["last_run"] = now.strftime("%Y-%m-%dT%H:%M:%S+08:00")
    state["last_result"] = {
        "rss_ok": rss_ok, "rss_total": rss_total, "rss_hits": rss_hits,
        "provider_ok": provider_ok, "provider_fail": provider_fail,
        "provider_err": provider_err,
        "pages_ok": pages_ok, "new_items": len(new_items),
        "changed_pages": len(changed_pages),
        "pending_items": len(pending["items"]), "pending_pages": len(pending["pages"]),
    }
    state["pending"] = pending

    # ---- 判断今天要不要发汇总邮件（每 SUMMARY_EVERY_DAYS 天一封）----
    force = os.environ.get("FORCE_EMAIL", "").strip().lower() in ("1", "true", "yes")
    last_email_raw = state.get("last_email_at", "")
    last_email_dt = None
    if last_email_raw:
        try:
            last_email_dt = datetime.fromisoformat(last_email_raw)
            if last_email_dt.tzinfo is None:
                last_email_dt = last_email_dt.replace(tzinfo=BJ)
        except Exception:
            last_email_dt = None

    if first_run or last_email_dt is None:
        # 首次运行 / 首次升级到「每 3 天汇总」：只建基线并开始计时，这一轮不发信
        state["last_email_at"] = now.strftime("%Y-%m-%dT%H:%M:%S+08:00")
        save_state(state)
        print("[建立基线] 本次发现已记入待汇总（线索 %d 条 / 页面 %d 个）；%d 天后发第一封汇总邮件。"
              % (len(pending["items"]), len(pending["pages"]), SUMMARY_EVERY_DAYS))
        return

    days_since = (now.date() - last_email_dt.date()).days
    due = force or days_since >= SUMMARY_EVERY_DAYS
    if not due:
        save_state(state)
        print("[跳过发信] 距上次汇总（%s）只有 %d 天，满 %d 天才发；本次发现（线索 %d 条 / 页面 %d 个）已记入待汇总，累计待发：线索 %d 条 / 页面 %d 个。"
              % (last_email_dt.strftime("%Y-%m-%d"), days_since, SUMMARY_EVERY_DAYS,
                 len(new_items), len(changed_pages), len(pending["items"]), len(pending["pages"])))
        return

    p_items = pending["items"]
    p_pages = pending["pages"]

    # 三路新闻源和页面全部抓取失败、且没有攒到东西：这次先不发，等明天重试
    if rss_ok == 0 and pages_ok == 0 and not p_items and not p_pages:
        save_state(state)
        print("[推迟发信] 本次所有新闻源和官方页面都没抓到，可能被网络拦截；不发空汇总，明天重试。")
        return

    start_day = last_email_dt.strftime("%Y-%m-%d")
    end_day = now.strftime("%Y-%m-%d")

    lines = []
    lines.append("■ 最近 %d 天新线索：%d 条（%s 至 %s）" % (SUMMARY_EVERY_DAYS, len(p_items), start_day, end_day))
    if p_items:
        for i, it in enumerate(p_items[:60], 1):
            tag = "Google" if re.search(r"google|gemini|one", it.get("title", ""), re.I) else "OpenAI"
            lines.append("%d. [%s] %s" % (i, tag, it.get("title", "")))
            lines.append("   来源：%s ｜ 发布：%s ｜ 首次发现：%s" % (
                it.get("source") or "未标注", it.get("pub") or "未知", it.get("first_seen") or "未知"))
            lines.append("   链接：%s" % it.get("link", ""))
            lines.append("   提醒：只是线索，请点开核对是不是官方/官方合作方、是否要绑卡、有无地区限制。")
        if len(p_items) > 60:
            lines.append("   …还有 %d 条没列出（邮件只列前 60 条）。" % (len(p_items) - 60))
    else:
        lines.append("   （没有。这 %d 天公开渠道没有搜到新的官方优惠线索。）" % SUMMARY_EVERY_DAYS)
    lines.append("")
    lines.append("■ 最近 %d 天官方页面有变动：%d 个" % (SUMMARY_EVERY_DAYS, len(p_pages)))
    if p_pages:
        for p in p_pages:
            lines.append("- %s（%s 变动）→ %s" % (p.get("name", ""), p.get("changed_at", "时间未知"), p.get("url", "")))
        lines.append("  页面内容变了不代表一定出了新活动（可能只是改版/更新文案），请点开看一眼。")
    else:
        lines.append("   （这 %d 天 %d 个官方页面正文指纹都没变。）" % (SUMMARY_EVERY_DAYS, len(WATCH_PAGES)))
    lines.append("")
    lines.append("■ 本次巡检（每天采集一次，每 %d 天汇总发一封）" % SUMMARY_EVERY_DAYS)
    lines.append("- 本次巡检时间：%s（北京时间）；上次发汇总：%s" % (stamp, last_email_dt.strftime("%Y-%m-%d %H:%M")))
    lines.append("- 新闻检索词 %d 组，成功 %d 组（google %d / bing %d / yahoo %d），抓到条目 %d 条，命中「产品+优惠」%d 条" % (
        len(RSS_QUERIES), rss_ok, provider_ok.get("google", 0), provider_ok.get("bing", 0),
        provider_ok.get("yahoo", 0), rss_total, rss_hits))
    if rss_ok == 0:
        lines.append("  ⚠ 三路新闻源本次都没抓到，可能都被网络拦了；详情见 run 日志里的 [抓取失败] 行。")
    lines.append("- 官方页面 %d 个，成功读取 %d 个" % (len(WATCH_PAGES), pages_ok))
    lines.append("- 覆盖不到的：登录后才看到的定向优惠/邮箱推送、App 内弹窗、私密群消息")
    body = "\n".join(lines)

    if p_items or p_pages:
        head = "新线索 %d 条 / 页面变动 %d 个" % (len(p_items), len(p_pages))
    else:
        head = "近 %d 天无新变化" % SUMMARY_EVERY_DAYS
    subject = "【AI优惠雷达】%s～%s 汇总：%s" % (last_email_dt.strftime("%m-%d"), now.strftime("%m-%d"), head)
    print("Subject:", subject)
    print(body)

    if os.environ.get("DRY_RUN") == "1":
        print("[DRY_RUN] 不发信（真实运行会发信并清空待汇总）")
        return
    try:
        ok = send_mail(subject, body)
        print("mail sent:", ok)
    except Exception as e:
        print("[发信失败]", repr(e))
        raise
    if ok:
        state["last_email_at"] = now.strftime("%Y-%m-%dT%H:%M:%S+08:00")
        state["pending"] = {"items": [], "pages": []}
        save_state(state)
        print("[汇总已发送] 待汇总已清空，下一封约 %d 天后。" % SUMMARY_EVERY_DAYS)
    else:
        print("[未发信] 没有配置 SMTP，待汇总保留，下次再试")


if __name__ == "__main__":
    main()
