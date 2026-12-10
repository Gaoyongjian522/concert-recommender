"""
合规票务爬虫（仅用于学习研究，请在您自己的环境中谨慎使用）。

重要合规提示：
- 大麦、摩天轮、秀动等平台均有 robots.txt 与用户协议（ToS）限制，大规模抓取可能违反其条款。
- 本模块仅供「小规模、低频、仅公开演出信息（名称/艺人/城市/场馆/票价档）」的研究用途。
- 严禁抓取用户隐私数据，严禁用于商业倒卖。运行前请确认目标站点的 robots.txt 与当地法律法规。
- 生产环境强烈建议优先使用官方开放 API 或授权数据源。

设计：
- 随机延时 + 随机 User-Agent 池，降低对被爬站点的压力与封禁概率。
- 解析函数与请求函数分离，便于针对页面结构变化单独维护。
- 本环境默认不自动运行；请在具备网络与合规授权的环境下调用 scrape_concerts()。
"""
import time
import random

import requests
from bs4 import BeautifulSoup

UA_POOL = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Safari/605.1.15",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/119.0 Safari/537.36",
]

# 抓取间隔（秒），随机化以避免固定频率被识别为爬虫
MIN_DELAY, MAX_DELAY = 1.5, 4.0


def _headers():
    return {"User-Agent": random.choice(UA_POOL), "Accept-Language": "zh-CN,zh;q=0.9"}


def fetch_page(url: str, timeout: int = 10) -> str:
    """带延时与 UA 伪装地抓取单个页面，返回 HTML 文本。"""
    time.sleep(random.uniform(MIN_DELAY, MAX_DELAY))
    resp = requests.get(url, headers=_headers(), timeout=timeout)
    resp.encoding = resp.apparent_encoding or "utf-8"
    resp.raise_for_status()
    return resp.text


def parse_damai_list(html: str) -> list:
    """
    解析大麦演出列表页，提取公开演出信息。
    注意：页面结构会变动，这里给出稳健的「字段抽取」骨架，实际选择器需按最新页面调整。
    """
    soup = BeautifulSoup(html, "html.parser")
    results = []
    # 示例：假设每场演出在一个 .items__item 卡片内
    for card in soup.select(".items__item, .perform__item"):
        title = card.select_one(".items__title, .perform__name")
        venue = card.select_one(".items__venue, .perform__place")
        city = card.select_one(".items__city, .perform__city")
        price = card.select_one(".items__price, .perform__price")
        results.append({
            "title": title.get_text(strip=True) if title else "",
            "venue": venue.get_text(strip=True) if venue else "",
            "city": city.get_text(strip=True) if city else "",
            "price_tier": _price_to_tier(price.get_text(strip=True) if price else ""),
        })
    return results


def _price_to_tier(price_text: str) -> str:
    """根据票价文本粗略判断档位（低/中/高），供内容过滤使用。"""
    digits = "".join(ch for ch in price_text if ch.isdigit())
    if not digits:
        return "中"
    avg = sum(int(g) for g in digits.split() or [int(digits)]) / max(1, len(digits))
    if avg < 300:
        return "低"
    if avg > 1000:
        return "高"
    return "中"


def scrape_concerts(city: str = "北京", keyword: str = "", max_pages: int = 3) -> list:
    """
    爬取指定城市/关键词的演出列表（示例入口，需按实际站点 URL 与结构实现）。
    返回与 generator 相同结构的演出 dict 列表。
    """
    collected = []
    for page in range(1, max_pages + 1):
        # 示例 URL，请替换为目标站点的真实搜索/列表接口
        url = f"https://www.damai.cn/search?city={city}&keyword={keyword}&page={page}"
        try:
            html = fetch_page(url)
            collected.extend(parse_damai_list(html))
        except requests.RequestException as e:
            print(f"[scraper] 第 {page} 页抓取失败：{e}")
            break
    return collected


if __name__ == "__main__":
    # 直接运行仅做演示，默认不抓取；如需测试请显式传入参数并确认合规。
    print("合规爬虫模块已加载。运行 scrape_concerts() 前请确认目标站点 robots.txt 与当地法规。")
