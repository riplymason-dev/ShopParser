#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Shop Parser — универсальный парсер товаров для наполнения интернет-магазина.
Разработчик: ARTEZ WEB Custom. Лицензия: MIT (см. LICENSE).

Идея: вы даёте ссылку на КАТЕГОРИЮ и на ОДИН ТОВАР с сайта поставщика.
Программа сама изучает HTML товара (JSON-LD, микроразметка, OpenGraph, структура
страницы), находит название, цену, фото, описание, характеристики и т.д.,
строит CSS-селекторы ("профиль сайта"), затем обходит все страницы категории
и собирает все товары в таблицу (XLSX / CSV / JSON).

Запуск:
    python shop_parser.py                      -> веб-интерфейс в браузере
    python shop_parser.py parse КАТЕГОРИЯ ТОВАР -o result.xlsx
    python shop_parser.py analyze КАТЕГОРИЯ ТОВАР -p profile.json
    python shop_parser.py run -p profile.json -o result.xlsx
    python shop_parser.py product URL_ТОВАРА [-p profile.json]
"""
from __future__ import annotations

import argparse
import csv
import html as htmllib
import json
import os
import re
import sys
import threading
import time
import uuid
from urllib.parse import urljoin, urlparse, urlunparse, parse_qsl, urlencode, unquote

try:
    import requests
    from bs4 import BeautifulSoup, Tag, NavigableString, Comment
    import soupsieve as sv
except ImportError:  # pragma: no cover
    print("Не установлены зависимости. Выполните:  pip install -r requirements.txt")
    sys.exit(1)

try:
    import lxml  # noqa: F401
    PARSER = "lxml"
except ImportError:  # pragma: no cover
    PARSER = "html.parser"

VERSION = "2.4"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")

FIELDS = ["name", "price", "old_price", "currency", "sku", "brand", "availability",
          "category", "description", "images", "attributes"]

# ----------------------------------------------------------------------------
# Регулярные выражения-эвристики
# ----------------------------------------------------------------------------
RELATED_RE = re.compile(
    r"related|similar|recommend|viewed|upsell|up-sell|cross-?sell|also[-_]?(bought|like|view)|"
    r"together|accessor|bestseller|popular|аналог|banner|(^|[-_])reviews?([-_]|$)|"
    r"^(header|footer|site-header|site-footer|navbar|menu|main-menu|top-menu|mega-menu)$", re.I)
GALLERY_RE = re.compile(
    r"gallery|galery|slider|swiper|carousel|fotorama|slick|owl|lightbox|zoom|photo|image|img|"
    r"picture|thumb|media|preview|foto", re.I)
STRONG_GALLERY_RE = re.compile(r"gallery|galery|swiper|fotorama|carousel|slider|lightbox|zoom", re.I)
PRICE_RE = re.compile(r"price|cost|cena|tsena|цена|ціна|cina", re.I)
OLD_RE = re.compile(r"old|cross|strike|was|regular|before|prev|compare|line-through|base-price|discount-from", re.I)
DESC_RE = re.compile(
    r"descr|opisan|opys|product[-_]?text|product[-_]?content|detail[-_]?text|tab[-_]?desc|"
    r"about[-_]?product|product[-_]?about|full[-_]?text|product[-_]?body", re.I)
SPEC_RE = re.compile(
    r"spec|charact|harakt|xarakt|attribute|attr|feature|param|props|propert|tech|"
    r"характ|options-table|info-table|details-table|(^|[-_])chars?([-_]|$)|(^|[-_])props?([-_]|$)", re.I)
CRUMB_RE = re.compile(r"breadcrumb|crumbs|bread-crumb|xleb|hleb", re.I)
SKU_CLS_RE = re.compile(r"sku|artic|artik|vendor[-_]?code|product[-_]?code|product[-_]?model|(^|[-_ ])code([-_ ]|$)", re.I)
SKU_RE = re.compile(
    r"\b(?:артикул|арт\.|код\s+товара|код\s+товару|код|sku|article|art\.|модель|model)\s*[:№#]?\s*"
    r"([A-Za-z0-9][\w\-./]{0,40})", re.I)
AVAIL_CLS_RE = re.compile(r"stock|avail|nalich|nayav|presence", re.I)
AVAIL_TXT_RE = re.compile(
    r"(нет в наличии|есть в наличии|в наличии|под заказ|ожидается|закончился|нет на складе|"
    r"немає в наявності|є в наявності|в наявності|під замовлення|очікується|закінчився|"
    r"out of stock|in stock|pre-?order|sold out|available)", re.I)
BRAND_KEY_RE = re.compile(r"бренд|производител|виробник|brand|торгов|марка|manufacturer|vendor", re.I)
HOME_RE = re.compile(r"^(главная|головна|home|домой|на главную|магазин|shop|каталог|catalog)$", re.I)
IMG_EXT_RE = re.compile(r"\.(jpe?g|png|webp|avif|gif|bmp|jfif|svg)(\?|#|$)", re.I)
# проверяется только ИМЯ файла (не папки): /logos/adidas.svg — нормально, /img/logo-white.png — логотип сайта
JUNK_IMG_RE = re.compile(
    r"^(site[-_]?|header[-_]?|footer[-_]?|main[-_]?)?logo(type)?([-_.]|\d|$)|^og[-_]|icon|sprite|placeholder|"
    r"no[-_]?image|no[-_]?photo|noimage|nophoto|^blank\.|spacer|loader|loading|^lazy\.|pixel|banner|"
    r"^flags?[-_.]|payment|^visa|mastercard|rating|^stars?[-_.]|avatar|social|facebook|instagram|telegram|"
    r"viber|youtube|whatsapp|captcha|1x1|^arrow|^close|^search|^cart|^menu", re.I)
JUNK_DIR_RE = re.compile(r"/(icons?|sprites?|ui|flags|payments?|social|svg-icons)/", re.I)
SIZE_RE = re.compile(r"[-_](\d{2,4})x(\d{2,4})(?=\.\w+$)")
NEXT_TEXT_RE = re.compile(
    r"^\s*(next|next page|далее|дальше|вперед|вперёд|следующая|следующая страница|наступна|"
    r"далі|›|»|→|>|>>|❯)\s*$", re.I)
NEXT_CLS_RE = re.compile(r"(^|[\s_-])next([\s_-]|$)|pagination__next|page-next|следующ|наступн", re.I)
PAGIN_RE = re.compile(r"pagin|pager|page-numbers|pages|nav-links|pagenav", re.I)

HI_IMG_ATTRS = ["data-zoom-image", "data-zoom", "data-zoom-src", "data-large", "data-large_image",
                "data-large-image", "data-full", "data-full-image", "data-fullsize", "data-big",
                "data-big-image", "data-original", "data-hires", "data-image", "data-img"]
LO_IMG_ATTRS = ["data-lazy-src", "data-lazy", "data-src", "src"]

CURRENCIES = [(r"грн|₴|uah", "UAH"), (r"\$|usd", "USD"), (r"€|eur\b", "EUR"), (r"₽|руб|rub", "RUB"),
              (r"zł|pln", "PLN"), (r"₸|kzt", "KZT"), (r"£|gbp", "GBP"), (r"byn|бел\.?\s*руб", "BYN"),
              (r"лв|bgn", "BGN"), (r"lei|ron", "RON"), (r"kč|czk", "CZK")]


# ----------------------------------------------------------------------------
# Утилиты
# ----------------------------------------------------------------------------
def norm_ws(s) -> str:
    return re.sub(r"\s+", " ", str(s or "")).strip()


def text_of(el) -> str:
    if el is None:
        return ""
    return norm_ws(el.get_text(" ", strip=True))


def cls_id(el) -> str:
    if not isinstance(el, Tag):
        return ""
    c = el.get("class") or []
    if isinstance(c, str):
        c = c.split()
    return (" ".join(c) + " " + (el.get("id") or "")).strip()


def tokens(el):
    return cls_id(el).split()


def is_related(el) -> bool:
    return any(RELATED_RE.search(t) for t in tokens(el))


def parse_price(val):
    if val is None:
        return None
    if isinstance(val, (int, float)):
        return float(val)
    t = str(val).replace("\xa0", " ").replace(" ", " ").replace(" ", " ")
    m = re.search(r"\d[\d \t.,']*\d|\d", t)
    if not m:
        return None
    num = re.sub(r"[ \t']", "", m.group(0))
    if "," in num and "." in num:
        if num.rfind(",") > num.rfind("."):
            num = num.replace(".", "").replace(",", ".")
        else:
            num = num.replace(",", "")
    elif "," in num:
        parts = num.split(",")
        if len(parts) == 2 and len(parts[1]) in (1, 2):
            num = num.replace(",", ".")
        else:
            num = num.replace(",", "")
    elif num.count(".") > 1:
        num = num.replace(".", "")
    elif "." in num and len(num.split(".")[1]) == 3:
        num = num.replace(".", "")
    try:
        v = float(num)
        return v if v > 0 else None
    except ValueError:
        return None


def fmt_price(v):
    if v is None:
        return ""
    return int(v) if float(v).is_integer() else round(v, 2)


def detect_currency(text):
    t = (text or "").lower()
    for pat, code in CURRENCIES:
        if re.search(pat, t):
            return code
    return None


def empty(v) -> bool:
    return v is None or v == "" or v == [] or v == {}


def abs_url(base, href):
    if not href:
        return None
    href = href.strip()
    if href.startswith(("javascript:", "mailto:", "tel:", "data:", "#")):
        return None
    try:
        return urljoin(base, href)
    except ValueError:
        return None


def host_of(url):
    h = urlparse(url).netloc.lower()
    return h[4:] if h.startswith("www.") else h


def clean_html(el) -> str:
    """Описание в аккуратном HTML: только безопасные теги, без атрибутов."""
    if el is None:
        return ""
    frag = BeautifulSoup(str(el), PARSER)
    for t in frag.find_all(["script", "style", "iframe", "form", "button", "svg", "noscript",
                            "input", "select", "textarea", "img", "video", "picture", "source"]):
        t.decompose()
    for c in frag.find_all(string=lambda s: isinstance(s, Comment)):
        c.extract()
    allowed = {"p", "br", "ul", "ol", "li", "b", "strong", "i", "em", "u", "h2", "h3", "h4", "h5",
               "table", "thead", "tbody", "tr", "td", "th", "a", "sup", "sub", "blockquote"}
    for t in frag.find_all(True):
        if t.name in ("html", "body"):
            continue
        if t.name not in allowed:
            t.unwrap()
        else:
            href = t.get("href") if t.name == "a" else None
            t.attrs = {"href": href} if href else {}
    body = frag.body or frag
    out = "".join(str(c) for c in body.contents).strip()
    out = re.sub(r"\n\s*\n+", "\n", out)
    return out


# ----------------------------------------------------------------------------
# Загрузка страниц
# ----------------------------------------------------------------------------
class Fetcher:
    def __init__(self, delay=1.0, render=False, timeout=30, cookies=None, proxy=None):
        self.delay = float(delay or 0)
        self.render = render
        self.timeout = timeout
        self._last = 0.0
        self._pw = None
        self.session = requests.Session()
        self.session.headers.update({
            "User-Agent": UA,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
            "Accept-Language": "ru-RU,ru;q=0.9,uk;q=0.8,en;q=0.7",
        })
        if cookies:
            self.session.headers["Cookie"] = cookies
        if proxy:
            self.session.proxies = {"http": proxy, "https": proxy}

    def _wait(self):
        dt = time.time() - self._last
        if dt < self.delay:
            time.sleep(self.delay - dt)
        self._last = time.time()

    def html(self, url):
        self._wait()
        if self.render:
            return self._render(url)
        err = None
        for attempt in range(3):
            try:
                r = self.session.get(url, timeout=self.timeout)
                if r.status_code in (429, 500, 502, 503, 504):
                    err = f"HTTP {r.status_code}"
                    time.sleep(3 * (attempt + 1))
                    continue
                if 400 <= r.status_code < 500:  # страницы нет / доступ запрещён — повторять бессмысленно
                    raise RuntimeError(f"Страница недоступна (HTTP {r.status_code}): {url}")
                r.raise_for_status()
                if "charset=" in r.headers.get("content-type", "").lower():
                    return r.url, r.text
                return r.url, r.content  # кодировку определит BeautifulSoup по <meta>
            except requests.RequestException as e:
                err = str(e)
                time.sleep(2 * (attempt + 1))
        raise RuntimeError(f"Не удалось загрузить {url}: {err}")

    def soup(self, url):
        final, content = self.html(url)
        return final, BeautifulSoup(content, PARSER)

    def get_bytes(self, url, referer=None):
        self._wait()
        headers = {"Referer": referer} if referer else {}
        r = self.session.get(url, timeout=self.timeout, headers=headers)
        r.raise_for_status()
        return r.content, r.headers.get("content-type", "")

    def _render(self, url):
        """Открываем страницу в браузере. Работает в отдельном потоке с жёстким тайм-аутом,
        чтобы зависший браузер не останавливал всю программу."""
        if self._pw is None:
            self._pw = _RenderWorker(self.timeout)
        return self._pw.fetch(url, limit=self.timeout * 3 + 30)

    def close(self):
        if self._pw:
            self._pw.close()
            self._pw = None


class _RenderWorker:
    def __init__(self, timeout):
        import queue
        self.timeout = timeout
        self.jobs = queue.Queue()
        self.dead = None
        threading.Thread(target=self._loop, daemon=True).start()

    def _loop(self):
        browser = pw = None
        while True:
            item = self.jobs.get()
            if item is None:
                break
            url, out = item
            try:
                if browser is None:
                    try:
                        from playwright.sync_api import sync_playwright
                    except ImportError:
                        raise RuntimeError("модуль playwright не установлен")
                    pw = sync_playwright().start()
                    errors = []
                    for channel in ("msedge", "chrome", None):  # сначала браузер, который уже стоит на компьютере
                        try:
                            browser = pw.chromium.launch(headless=True, channel=channel, timeout=60000) if channel \
                                else pw.chromium.launch(headless=True, timeout=60000)
                            break
                        except Exception as e:
                            errors.append(str(e).splitlines()[0][:150])
                    if browser is None:
                        raise RuntimeError("не найден браузер Edge/Chrome: " + "; ".join(errors))
                    ctx = browser.new_context(user_agent=UA, locale="ru-RU")
                page = ctx.new_page()
                try:
                    page.goto(url, wait_until="domcontentloaded", timeout=self.timeout * 1000)
                    try:
                        page.wait_for_load_state("networkidle", timeout=8000)
                    except Exception:
                        pass
                    page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
                    page.wait_for_timeout(1000)
                    out.put(("ok", (page.url, page.content())))
                finally:
                    page.close()
            except Exception as e:
                out.put(("err", str(e).splitlines()[0][:300] if str(e) else repr(e)))
        try:
            if browser:
                browser.close()
            if pw:
                pw.stop()
        except Exception:
            pass

    def fetch(self, url, limit):
        import queue
        if self.dead:
            raise RuntimeError(self.dead)
        out = queue.Queue()
        self.jobs.put((url, out))
        try:
            kind, val = out.get(timeout=limit)
        except queue.Empty:
            self.dead = "браузер не ответил за отведённое время"
            raise RuntimeError(self.dead)
        if kind == "err":
            raise RuntimeError("браузер: " + val)
        return val

    def close(self):
        self.jobs.put(None)


# ----------------------------------------------------------------------------
# Работа с картинками
# ----------------------------------------------------------------------------
def srcset_best(srcset):
    best, best_w = None, -1
    for part in (srcset or "").split(","):
        bits = part.strip().split()
        if not bits:
            continue
        w = 1
        if len(bits) > 1:
            m = re.match(r"([\d.]+)([wx])", bits[1])
            if m:
                w = float(m.group(1)) * (1 if m.group(2) == "w" else 1000)
        if w > best_w:
            best, best_w = bits[0], w
    return best


def best_img_url(img, base):
    for a in HI_IMG_ATTRS:
        v = img.get(a)
        if v and not v.startswith("data:") and ("/" in v or "." in v):
            return abs_url(base, v)
    for a in ("data-srcset", "srcset"):
        if img.get(a):
            u = srcset_best(img[a])
            if u and not u.startswith("data:"):
                return abs_url(base, u)
    pic = img.find_parent("picture")
    if pic:
        for s in pic.find_all("source"):
            u = srcset_best(s.get("data-srcset") or s.get("srcset"))
            if u and not u.startswith("data:"):
                return abs_url(base, u)
    for a in LO_IMG_ATTRS:
        v = img.get(a)
        if v and not v.startswith("data:"):
            return abs_url(base, v)
    return None


def junk_image(url, img=None):
    if not url or url.startswith("data:"):
        return True
    path = urlparse(url).path
    if JUNK_IMG_RE.search(unquote(path.rsplit("/", 1)[-1])) or JUNK_DIR_RE.search(path):
        return True
    if img is not None:
        for a in ("width", "height"):
            v = str(img.get(a) or "")
            if v.isdigit() and int(v) < 80:
                return True
    return False


def img_key(u):
    p = urlparse(u)
    path = SIZE_RE.sub("", p.path)
    if "/download/" in path.lower():
        path = path.lower().replace("/download/", "/")
    path = re.sub(r"/(thumbs?|small|medium|mini|preview|big|large|full|orig|original|zoom|popup|resize/\d+x\d+|\d{2,4}x\d{2,4})/", "/", path, flags=re.I)
    return host_of(u) + path.lower()


def img_area(u):
    m = SIZE_RE.search(urlparse(u).path)
    return int(m.group(1)) * int(m.group(2)) if m else 10 ** 9


def dedupe_images(urls):
    od, names = {}, {}
    for u in urls:
        if not u:
            continue
        k = img_key(u)
        name = k.rsplit("/", 1)[-1]
        if len(name) >= 8 and name in names and names[name] != k:
            k = names[name]  # тот же файл с другого адреса (CDN / ссылка "скачать")
        names.setdefault(name, k)
        if k not in od or img_area(u) > img_area(od[k]):
            od[k] = u
    return list(od.values())[:40]


def images_in(container, base):
    """Все картинки товара внутри контейнера галереи."""
    urls = []
    for el in container.find_all(["a", "img", "div", "li", "span", "source"]):
        if el.name == "a":
            h = el.get("href") or ""
            if IMG_EXT_RE.search(h):
                urls.append(abs_url(base, h))
            for a in HI_IMG_ATTRS:
                if el.get(a):
                    urls.append(abs_url(base, el[a]))
        elif el.name == "img":
            u = best_img_url(el, base)
            if u and not junk_image(u, el):
                urls.append(u)
        else:
            for a in HI_IMG_ATTRS:
                v = el.get(a)
                if v and IMG_EXT_RE.search(v):
                    urls.append(abs_url(base, v))
    if container.name == "img":
        urls.append(best_img_url(container, base))
    return dedupe_images([u for u in urls if u and not junk_image(u)])


# ----------------------------------------------------------------------------
# Пары "ключ: значение" (характеристики)
# ----------------------------------------------------------------------------
def parse_kv(el):
    pairs = []
    for tr in el.find_all("tr"):
        cells = tr.find_all(["th", "td"], recursive=False)
        if len(cells) == 2:
            pairs.append((text_of(cells[0]), text_of(cells[1])))
    dls = [el] if el.name == "dl" else el.find_all("dl")
    for dl in dls:
        for dt in dl.find_all("dt"):
            dd = dt.find_next_sibling("dd")
            if dd:
                pairs.append((text_of(dt), text_of(dd)))
    if not pairs:
        for row in el.find_all(True):
            kids = [c for c in row.children if isinstance(c, Tag)]
            if len(kids) == 2 and not any(k.find(["tr", "dt", "li", "table"]) for k in kids):
                k, v = text_of(kids[0]), text_of(kids[1])
                if k and v and len(k) <= 80 and len(v) <= 300 and len(kids[0].find_all(True)) <= 2:
                    pairs.append((k, v))
    if not pairs:
        for li in el.find_all("li"):
            m = re.match(r"^([^:]{1,80}):\s*(.+)$", text_of(li))
            if m:
                pairs.append((m.group(1), m.group(2)))
    out = {}
    for k, v in pairs:
        k = norm_ws(k).rstrip(":").strip()
        v = norm_ws(v)
        if k and v and len(k) <= 80 and len(v) <= 500 and k not in out:
            out[k] = v
    return out


# ----------------------------------------------------------------------------
# CSS-селекторы
# ----------------------------------------------------------------------------
GOOD_TOKEN = re.compile(r"^[A-Za-z_][\w-]*$")
BAD_CLASS = re.compile(
    r"^(active|selected|current|is-|js-|has-|swiper-slide-|slick-(active|current|cloned)|show|open|"
    r"hover|focus|visible|hidden|lazy|loaded|col|row|mb|mt|ml|mr|mx|my|pb|pt|pl|pr|px|py|p|m|d|"
    r"flex|justify|align|text|w|h|g|gap|order|position|clearfix)(-|$)", re.I)


def good_class(c):
    return bool(GOOD_TOKEN.match(c)) and not re.search(r"\d{3,}", c) and not BAD_CLASS.match(c)


def el_part(el):
    eid = el.get("id")
    if eid and GOOD_TOKEN.match(eid) and not re.search(r"\d{2,}", eid):
        return "#" + sv.escape(eid), True
    classes = [c for c in (el.get("class") or []) if good_class(c)][:3]
    part = el.name + "".join("." + sv.escape(c) for c in classes)
    ip = el.get("itemprop")
    if ip and GOOD_TOKEN.match(ip):
        part += f'[itemprop="{ip}"]'
    return part, bool(classes or ip)


def first_match(soup, sel):
    try:
        return soup.select_one(sel)
    except Exception:
        return None


def build_selector(soup, target):
    if target is None:
        return None
    p, _ = el_part(target)
    parts = [p]
    if first_match(soup, p) is target:
        return p
    for anc in target.parents:
        if not isinstance(anc, Tag) or anc.name in ("[document]", "html", "body"):
            break
        ap, meaningful = el_part(anc)
        if not meaningful and not ap.startswith("#"):
            continue
        parts.insert(0, ap)
        sel = " ".join(parts)
        if first_match(soup, sel) is target:
            return sel
        if ap.startswith("#"):
            break
    # запасной вариант — точный путь
    path, cur = [], target
    while isinstance(cur, Tag) and cur.name not in ("[document]", "html"):
        par = cur.parent
        if isinstance(par, Tag):
            sibs = par.find_all(cur.name, recursive=False)
            n = next((i for i, s in enumerate(sibs) if s is cur), 0) + 1
            path.insert(0, f"{cur.name}:nth-of-type({n})")
        else:
            path.insert(0, cur.name)
        cur = par
    sel = " > ".join(path)
    return sel if first_match(soup, sel) is target else None


# ----------------------------------------------------------------------------
# Извлечение данных со страницы товара
# ----------------------------------------------------------------------------
class Extractor:
    def __init__(self, soup, url):
        self.soup = soup
        self.url = url
        self._bad = {}
        self.all_tags = soup.find_all(True)
        self.idx = {id(e): i for i, e in enumerate(self.all_tags)}
        self.refs = {}  # поле -> элемент DOM (для обучения селекторов)
        self.blacklist = set()  # общие картинки сайта (og-home.png и т.п.)
        self.h1 = next((h for h in soup.find_all("h1") if text_of(h) and not self.bad(h)), None)
        self.h1_idx = self.idx.get(id(self.h1), 0) if self.h1 else 0

    def pos(self, el):
        return self.idx.get(id(el), 10 ** 9)

    def bad(self, el):
        chain, cur, res = [], el, False
        while isinstance(cur, Tag) and cur.name not in ("body", "html", "[document]"):
            k = id(cur)
            if k in self._bad:
                res = self._bad[k]
                break
            chain.append(cur)
            if (cur.name == "header" and cur.find("h1") is None) or \
                    cur.name in ("footer", "nav", "script", "style", "noscript", "template") or is_related(cur):
                res = True
                break
            cur = cur.parent
        for c in chain:
            self._bad[id(c)] = res
        return res

    # ---------- структурированные данные ----------
    def jsonld(self):
        out = {}
        product, crumbs = None, None
        for s in self.soup.find_all("script", attrs={"type": re.compile(r"ld\+json", re.I)}):
            raw = (s.string if s.string is not None else s.get_text()) or ""
            raw = raw.strip()
            if not raw:
                continue
            data = None
            cleaned = re.sub(r"[\x00-\x1f]+", " ", raw)
            for attempt in (raw, cleaned, re.sub(r",\s*([}\]])", r"\1", cleaned)):
                try:
                    data = json.loads(attempt)
                    break
                except Exception:
                    pass
            if data is None:
                continue
            stack, n = [data], 0
            while stack and n < 5000:
                n += 1
                cur = stack.pop()
                if isinstance(cur, list):
                    stack.extend(reversed(cur))
                elif isinstance(cur, dict):
                    t = cur.get("@type")
                    types = [str(x).lower() for x in (t if isinstance(t, list) else [t]) if x]
                    if product is None and any("product" in x for x in types):
                        product = cur
                    if crumbs is None and "breadcrumblist" in types:
                        crumbs = cur
                    for v in cur.values():
                        if isinstance(v, (dict, list)):
                            stack.append(v)
        if product:
            p = product
            if "productgroup" in str(p.get("@type")).lower() and isinstance(p.get("hasVariant"), list) and p["hasVariant"]:
                var = p["hasVariant"][0] if isinstance(p["hasVariant"][0], dict) else {}
                p = {**var, **{k: v for k, v in p.items() if v}}
                if not product.get("offers") and var.get("offers"):
                    p["offers"] = var["offers"]
            out["name"] = norm_ws(htmllib.unescape(str(p.get("name") or "")))
            d = p.get("description")
            if d:
                d = htmllib.unescape(str(d))
                if "<" in d:
                    frag = BeautifulSoup(d, PARSER)
                    out["description"] = text_of(frag)
                    out["description_html"] = clean_html(frag.body or frag)
                else:
                    out["description"] = norm_ws(d)
            out["sku"] = str(p.get("sku") or p.get("mpn") or p.get("productID") or "").strip()
            b = p.get("brand") or p.get("manufacturer")
            if isinstance(b, list):
                b = b[0] if b else None
            out["brand"] = norm_ws(b.get("name") if isinstance(b, dict) else b or "")
            out["images"] = [abs_url(self.url, u) for u in self._ld_images(p.get("image"))]
            off = p.get("offers")
            if isinstance(off, list):
                off = next((o for o in off if isinstance(o, dict)), None)
            if isinstance(off, dict):
                if isinstance(off.get("offers"), list) and off.get("price") is None and off.get("lowPrice") is None:
                    off = next((o for o in off["offers"] if isinstance(o, dict)), off)
                price = off.get("price", off.get("lowPrice"))
                spec = off.get("priceSpecification")
                if isinstance(spec, list):
                    spec = spec[0] if spec else None
                if price is None and isinstance(spec, dict):
                    price = spec.get("price")
                out["price"] = parse_price(price)
                out["currency"] = off.get("priceCurrency") or (spec.get("priceCurrency") if isinstance(spec, dict) else None)
                av = off.get("availability")
                if av:
                    out["availability"] = str(av).rstrip("/").split("/")[-1]
            props = p.get("additionalProperty")
            if isinstance(props, list):
                attrs = {}
                for pr in props:
                    if isinstance(pr, dict) and pr.get("name") and pr.get("value") not in (None, ""):
                        attrs[norm_ws(pr["name"])] = norm_ws(pr["value"])
                out["attributes"] = attrs
        if crumbs and isinstance(crumbs.get("itemListElement"), list):
            items = [i for i in crumbs["itemListElement"] if isinstance(i, dict)]
            items.sort(key=lambda i: int(i.get("position") or 0) if str(i.get("position") or "0").isdigit() else 0)
            names = []
            for i in items:
                nm = i.get("name") or (i.get("item", {}).get("name") if isinstance(i.get("item"), dict) else None)
                if nm:
                    names.append(norm_ws(htmllib.unescape(str(nm))))
            out["category"] = names
        return {k: v for k, v in out.items() if not empty(v)}

    @staticmethod
    def _ld_images(v):
        out = []
        if isinstance(v, str):
            out.append(v)
        elif isinstance(v, dict):
            out.append(v.get("contentUrl") or v.get("url") or "")
        elif isinstance(v, list):
            for x in v:
                out += Extractor._ld_images(x)
        return [x for x in out if x]

    def microdata(self):
        scope = self.soup.find(attrs={"itemtype": re.compile(r"schema\.org/(Product|IndividualProduct)", re.I)})
        if not scope:
            return {}

        def els(name):
            return scope.find_all(attrs={"itemprop": re.compile(rf"(^|\s){name}(\s|$)")})

        def val(e):
            for a in ("content", "datetime"):
                if e.get(a):
                    return e[a]
            if e.name in ("img", "source"):
                return best_img_url(e, self.url)
            if e.name in ("a", "link") and e.get("href"):
                return e["href"]
            return text_of(e)

        out = {}
        for f in ("name", "sku", "description"):
            e = next(iter(els(f)), None)
            if e is not None:
                out[f] = norm_ws(val(e))
        e = next(iter(els("brand")), None)
        if e is not None:
            inner = e.find(attrs={"itemprop": "name"})
            out["brand"] = norm_ws(val(inner) if inner else val(e))
        e = next(iter(els("price")), None)
        if e is not None:
            out["price"] = parse_price(val(e))
            self.refs.setdefault("price_md", e)
        e = next(iter(els("priceCurrency")), None)
        if e is not None:
            out["currency"] = val(e)
        e = next(iter(els("availability")), None)
        if e is not None:
            out["availability"] = str(val(e)).rstrip("/").split("/")[-1]
        imgs = [val(e) for e in els("image")]
        out["images"] = [abs_url(self.url, u) for u in imgs if u]
        return {k: v for k, v in out.items() if not empty(v)}

    def meta(self):
        m = {}
        for t in self.soup.find_all("meta"):
            k = (t.get("property") or t.get("name") or "").lower()
            if k and t.get("content"):
                m.setdefault(k, []).append(t["content"].strip())
        out = {}
        if m.get("og:title"):
            out["name"] = norm_ws(m["og:title"][0])
        d = (m.get("og:description") or m.get("description") or [None])[0]
        if d:
            out["description"] = norm_ws(d)
        imgs = m.get("og:image", []) + m.get("og:image:secure_url", []) + m.get("twitter:image", [])
        out["images"] = [abs_url(self.url, u) for u in imgs]
        for k in ("product:price:amount", "og:price:amount", "product:sale_price:amount"):
            if m.get(k):
                out["price"] = parse_price(m[k][0])
                break
        for k in ("product:price:currency", "og:price:currency"):
            if m.get(k):
                out["currency"] = m[k][0]
                break
        if m.get("product:brand"):
            out["brand"] = m["product:brand"][0]
        if m.get("product:availability"):
            out["availability"] = m["product:availability"][0]
        return {k: v for k, v in out.items() if not empty(v)}

    # ---------- эвристики по структуре страницы ----------
    def heur(self):
        out = {}
        if self.h1:
            out["name"] = text_of(self.h1)
            self.refs["name"] = self.h1
        self._h_price(out)
        self._h_images(out)
        self._h_description(out)
        self._h_attributes(out)
        self._h_breadcrumbs(out)
        self._h_sku(out)
        self._h_availability(out)
        self._h_brand(out)
        return {k: v for k, v in out.items() if not empty(v)}

    def _price_cands(self):
        cands = []
        for e in self.all_tags:
            if e.name in ("script", "style", "meta", "link", "option", "select"):
                continue
            ip = e.get("itemprop") == "price"
            if not ip and not PRICE_RE.search(cls_id(e)):
                continue
            if self.bad(e):
                continue
            t = e.get("content") if (ip and e.get("content")) else text_of(e)
            if not t or len(t) > 40:
                continue
            v = parse_price(t)
            if v is None:
                continue
            old = e.name in ("del", "s", "strike") or any(OLD_RE.search(cls_id(a)) for a in [e] + list(e.parents)[:2])
            cands.append((e, v, old, t))
        have = {id(c[0]) for c in cands}
        if True:
            # дополнительно: короткий текст с валютой ("12 999 грн") после заголовка
            for e in self.all_tags[self.h1_idx:]:
                if e.name in ("script", "style", "option", "select") or e.find(True) is not None:
                    continue
                t = text_of(e)
                if id(e) in have or not t or len(t) > 30 or not detect_currency(t) or self.bad(e):
                    continue
                v = parse_price(t)
                if v is None:
                    continue
                old = e.name in ("del", "s", "strike") or any(OLD_RE.search(cls_id(a)) for a in [e] + list(e.parents)[:2]) \
                    or "line-through" in (e.get("style") or "")
                cands.append((e, v, old, t))
        # оставляем самые глубокие (без дочерних кандидатов)
        ids = {id(c[0]) for c in cands}
        deep = [c for c in cands if not any(id(d) in ids for d in c[0].find_all(True))]
        return deep or cands

    def _h_price(self, out):
        cands = self._price_cands()
        cur = [c for c in cands if not c[2]]
        old = [c for c in cands if c[2]]
        def choose(lst):
            after = [c for c in lst if self.pos(c[0]) >= self.h1_idx]
            return (after or lst)[0] if lst else None
        c = choose(cur)
        if c:
            out["price"] = c[1]
            out["currency"] = detect_currency(c[3]) or detect_currency(text_of(c[0].parent))
            self.refs["price"] = c[0]
            if old:
                near = min(old, key=lambda o: abs(self.pos(o[0]) - self.pos(c[0])))
                if abs(self.pos(near[0]) - self.pos(c[0])) < 60 and near[1] > c[1]:
                    out["old_price"] = near[1]
                    self.refs["old_price"] = near[0]

    def _ref_image_names(self):
        names = set()
        for t in self.soup.find_all("meta"):
            k = (t.get("property") or t.get("name") or "").lower()
            if k in ("og:image", "twitter:image") and t.get("content"):
                names.add(img_key(abs_url(self.url, t["content"]) or "").rsplit("/", 1)[-1])
        for u in self._ld_images_all():
            names.add(img_key(abs_url(self.url, u) or "").rsplit("/", 1)[-1])
        names.discard("")
        return names

    def _ld_images_all(self):
        try:
            return self.jsonld().get("images", [])
        except Exception:
            return []

    def _h_images(self, out):
        cands = []
        for img in self.soup.find_all("img"):
            if self.bad(img):
                continue
            a = img.find_parent("a")
            u = None
            if a is not None and a.get("href") and IMG_EXT_RE.search(a["href"]) and \
                    len([p for p in img.parents if p is a]) and self._depth_between(img, a) <= 3:
                u = abs_url(self.url, a["href"])
            u = u or best_img_url(img, self.url)
            if not u or junk_image(u, img):
                continue
            cands.append((u, img))
        have = {u for u, _ in cands}
        for a in self.soup.find_all("a", href=True):  # кнопки "скачать SVG / PNG"
            if IMG_EXT_RE.search(a["href"]) and not a.find("img") and not self.bad(a):
                u = abs_url(self.url, a["href"])
                if u and u not in have and not junk_image(u):
                    cands.append((u, a))
                    have.add(u)
        cands = [c for c in cands if c[0] not in self.blacklist]
        if not cands:
            return
        ref_names = self._ref_image_names()

        def gal_anc(el):
            for i, anc in enumerate(el.parents):
                if i > 8 or not isinstance(anc, Tag) or anc.name in ("body", "html"):
                    return None
                if GALLERY_RE.search(cls_id(anc)):
                    return anc
            return None

        groups = {}
        for u, img in cands:
            g = gal_anc(img)
            if g is not None:
                groups.setdefault(id(g), [g, []])[1].append(u)

        def score(item):
            g, urls = item
            s = len(set(urls))
            if any(img_key(u).rsplit("/", 1)[-1] in ref_names for u in urls):
                s += 10
            if STRONG_GALLERY_RE.search(cls_id(g)):
                s += 3
            if self.pos(g) < self.h1_idx - 400:
                s -= 5
            return (s, -self.pos(g))

        container = None
        if groups:
            container = max(groups.values(), key=score)[0]
            # поднимаемся, чтобы объединить главное фото и миниатюры
            cur = container
            for _ in range(3):
                par = cur.parent
                if not isinstance(par, Tag) or par.name in ("body", "html") or par.find("h1"):
                    break
                inside = [img for u, img in cands if any(p is par for p in img.parents)]
                if inside and all(gal_anc(img) is not None for img in inside):
                    cur = par
                else:
                    break
            container = cur
            urls = images_in(container, self.url)
        else:
            # галереи нет: главная картинка после заголовка + её же файлы в других форматах (svg/png...)
            after = [c for c in cands if self.pos(c[1]) >= self.h1_idx] or cands
            main = after[0][0]
            stem = re.sub(r"\.\w+$", "", img_key(main).rsplit("/", 1)[-1])
            urls = [main] + [u for u, _ in cands if u != main and
                             re.sub(r"\.\w+$", "", img_key(u).rsplit("/", 1)[-1]) == stem]
            urls += [u for u, img in cands if img_key(u).rsplit("/", 1)[-1] in ref_names and u not in urls]
        if urls:
            # те же файлы в других форматах/размерах (кнопки "скачать SVG / PNG")
            def stem(u):
                return re.sub(r"\.\w+$", "", img_key(u).rsplit("/", 1)[-1])
            stems = {stem(u) for u in urls}
            urls += [u for u, el in cands if el.name == "a" and u not in urls and stem(u) in stems]
            out["images"] = dedupe_images(urls)
            if container is not None:
                self.refs["images"] = container

    @staticmethod
    def _depth_between(child, anc):
        d = 0
        for p in child.parents:
            d += 1
            if p is anc:
                return d
        return 99

    def _h_description(self, out):
        cands = []
        for e in self.soup.find_all(attrs={"itemprop": "description"}):
            if e.name != "meta" and not self.bad(e) and len(text_of(e)) >= 30:
                cands.append(e)
        if not cands:
            for e in self.all_tags:
                if e.name in ("meta", "script", "style", "link", "body", "html"):
                    continue
                if DESC_RE.search(cls_id(e)) and not self.bad(e) and not e.find("h1"):
                    n = len(text_of(e))
                    if 30 <= n <= 60000:
                        cands.append(e)
        if not cands:
            return
        best = max(cands, key=lambda e: len(text_of(e)))
        ids = {id(c) for c in cands}
        while True:
            n = len(text_of(best))
            inner = [c for c in best.find_all(True) if id(c) in ids and len(text_of(c)) >= 0.8 * n]
            if not inner:
                break
            best = inner[0]
        out["description"] = text_of(best)
        out["description_html"] = clean_html(best)
        self.refs["description"] = best

    def _h_attributes(self, out):
        best, best_kv = None, {}
        for e in self.all_tags:
            if e.name in ("script", "style", "meta", "body", "html"):
                continue
            if SPEC_RE.search(cls_id(e)) and not self.bad(e):
                kv = parse_kv(e)
                if len(kv) > len(best_kv) or (len(kv) == len(best_kv) and kv and best is not None
                                              and any(p is best for p in e.parents)):
                    best, best_kv = e, kv
        if len(best_kv) < 2:
            for e in self.soup.find_all(["table", "dl"]):
                if self.bad(e):
                    continue
                kv = parse_kv(e)
                if len(kv) >= 3 and len(kv) > len(best_kv):
                    best, best_kv = e, kv
        if len(best_kv) < 2:
            for e in self.all_tags:
                kids = [c for c in e.children if isinstance(c, Tag)]
                if len(kids) < 3 or self.bad(e):
                    continue
                rows = [r for r in kids if len([c for c in r.children if isinstance(c, Tag)]) == 2]
                if len(rows) >= 3 and len(rows) >= 0.8 * len(kids):
                    kv = parse_kv(e)
                    if len(kv) >= 3 and len(kv) > len(best_kv):
                        best, best_kv = e, kv
        if best_kv:
            out["attributes"] = best_kv
            self.refs["attributes"] = best

    def _h_breadcrumbs(self, out):
        el = self.soup.find(attrs={"itemtype": re.compile("BreadcrumbList", re.I)})
        if el is None:
            for e in self.all_tags:
                if CRUMB_RE.search(cls_id(e)) or CRUMB_RE.search(e.get("aria-label") or ""):
                    el = e
                    break
        if el is None:
            return
        out["category"] = crumbs_from(el)
        self.refs["category"] = el

    def _h_sku(self, out):
        for e in self.soup.find_all(attrs={"itemprop": "sku"}):
            v = e.get("content") or text_of(e)
            if v:
                out["sku"] = norm_ws(v)
                self.refs["sku"] = e
                return
        for e in self.all_tags:
            if e.name in ("script", "style", "meta", "body", "html", "input"):
                continue
            if SKU_CLS_RE.search(cls_id(e)) and not self.bad(e):
                t = text_of(e)
                if not t or len(t) > 80:
                    continue
                m = SKU_RE.search(t)
                v = m.group(1) if m else (t if re.fullmatch(r"[\w\-./]{2,40}", t) else None)
                if v:
                    out["sku"] = v
                    self.refs["sku"] = e
                    return
        for s in self.soup.find_all(string=SKU_RE):
            par = s.parent
            if par is None or par.name in ("script", "style", "title") or self.bad(par):
                continue
            m = SKU_RE.search(str(s))
            if m:
                out["sku"] = m.group(1)
                self.refs["sku"] = par
                return

    def _h_availability(self, out):
        e = self.soup.find(attrs={"itemprop": "availability"})
        if e is not None and (e.get("href") or e.get("content")):
            out["availability"] = str(e.get("href") or e.get("content")).rstrip("/").split("/")[-1]
            return
        cands = []
        for e in self.all_tags:
            if e.name in ("script", "style", "meta", "body", "html", "link"):
                continue
            if AVAIL_CLS_RE.search(cls_id(e)) and not self.bad(e):
                t = text_of(e)
                if t and len(t) <= 60:
                    cands.append(e)
        cands = [c for c in cands if not any(id(d) in {id(x) for x in cands} for d in c.find_all(True))] or cands
        good = [c for c in cands if AVAIL_TXT_RE.search(text_of(c))]
        cands = good or [c for c in cands if c.find(["a", "button"]) is None and c.name not in ("a", "button")
                         and len(text_of(c)) <= 25]
        if cands:
            after = [c for c in cands if self.pos(c) >= self.h1_idx] or cands
            out["availability"] = text_of(after[0])
            self.refs["availability"] = after[0]
            return
        for s in self.soup.find_all(string=AVAIL_TXT_RE):
            par = s.parent
            if par is None or par.name in ("script", "style", "title", "option") or self.bad(par):
                continue
            if self.pos(par) >= self.h1_idx and len(norm_ws(s)) <= 60:
                out["availability"] = norm_ws(s)
                self.refs["availability"] = par
                return

    def _h_brand(self, out):
        for k, v in (out.get("attributes") or {}).items():
            if BRAND_KEY_RE.search(k):
                out["brand"] = v
                return
        e = self.soup.find(attrs={"itemprop": "brand"})
        if e is not None:
            inner = e.find(attrs={"itemprop": "name"})
            v = (inner.get("content") if inner else e.get("content")) or text_of(inner or e)
            if v and len(v) < 80:
                out["brand"] = norm_ws(v)

    # ---------- по сохранённым селекторам ----------
    def css(self, fields_cfg):
        out = {}
        for f, cfg in (fields_cfg or {}).items():
            sel = (cfg or {}).get("selector")
            if not sel:
                continue
            el = first_match(self.soup, sel)
            if el is None:
                continue
            attr = cfg.get("attr")
            raw = el.get(attr) if attr else None
            if f == "images":
                v = images_in(el, self.url)
            elif f == "attributes":
                v = parse_kv(el)
            elif f == "description":
                v = text_of(el)
                out["description_html"] = clean_html(el)
            elif f == "category":
                v = crumbs_from(el)
            elif f in ("price", "old_price"):
                t = raw or el.get("content") or text_of(el)
                v = parse_price(t)
                if f == "price":
                    cur = detect_currency(text_of(el)) or detect_currency(text_of(el.parent))
                    if cur:
                        out["currency"] = cur
            elif f == "sku":
                t = raw or el.get("content") or text_of(el)
                m = SKU_RE.search(t)
                v = m.group(1) if m else t
            else:
                v = norm_ws(raw or el.get("content") or text_of(el))
            if not empty(v):
                out[f] = v
        return out

    def all_sources(self, fields_cfg=None):
        src = {"jsonld": self.jsonld(), "microdata": self.microdata(), "meta": self.meta(), "heur": self.heur()}
        if fields_cfg:
            src["css"] = self.css(fields_cfg)
        return src


def crumbs_from(el):
    items = el.find_all("li")
    texts = [text_of(i) for i in items] if items else [text_of(a) for a in el.find_all(["a", "span"]) if not a.find(["a", "span"])]
    out = []
    for t in texts:
        t = t.strip(" />»›|\\→")
        if t and len(t) < 120 and (not out or out[-1] != t):
            out.append(t)
    return out


# ----------------------------------------------------------------------------
# Сборка итоговой записи товара
# ----------------------------------------------------------------------------
ORDER = {
    "name": ["jsonld", "microdata", "css", "heur", "meta"],
    "price": ["jsonld", "microdata", "meta", "css", "heur"],
    "old_price": ["css", "heur"],
    "currency": ["jsonld", "microdata", "meta", "css", "heur"],
    "sku": ["jsonld", "microdata", "css", "heur"],
    "brand": ["jsonld", "microdata", "meta", "css", "heur"],
    "availability": ["jsonld", "microdata", "meta", "css", "heur"],
    "category": ["jsonld", "css", "heur"],
}
ALL_SOURCES = ["css", "jsonld", "microdata", "heur", "meta"]


def _order(field, cfg, default):
    order = list(default)
    src = (cfg or {}).get("source")
    if src and (cfg or {}).get("force"):
        return [src]
    if src:
        if src in order:
            order.remove(src)
        order.insert(0, src)
    return order


def assemble(sources, url, fields_cfg=None):
    fields_cfg = fields_cfg or {}
    rec, chosen = {"url": url}, {}
    for f, default in ORDER.items():
        for s in _order(f, fields_cfg.get(f), default):
            v = sources.get(s, {}).get(f)
            if not empty(v):
                rec[f], chosen[f] = v, s
                break

    # Фото — источник, где картинок больше всего
    cfg = fields_cfg.get("images") or {}
    order = _order("images", cfg, ALL_SOURCES)
    best = None
    if cfg.get("source") and not cfg.get("force"):
        imgs = dedupe_images([u for u in sources.get(cfg["source"], {}).get("images", []) if u])
        if imgs and len(imgs) >= min(2, int(cfg.get("example_count") or 1)):
            best = (cfg["source"], imgs)
            order = []
    for rank, s in enumerate(order):
        imgs = dedupe_images([u for u in sources.get(s, {}).get("images", []) if u])
        if imgs and (best is None or len(imgs) > len(best[1])):
            best = (s, imgs)
    if best:
        rec["images"], chosen["images"] = best[1], best[0]

    # Описание — самое полное (meta — в последнюю очередь)
    cfg = fields_cfg.get("description") or {}
    order = _order("description", cfg, ["css", "heur", "jsonld", "microdata"])
    cands = [(s, sources.get(s, {}).get("description")) for s in order]
    cands = [(s, d) for s, d in cands if d]
    if cands:
        mx = max(len(d) for s, d in cands)
        s, d = next((s, d) for s, d in cands if len(d) >= 0.7 * mx)
        rec["description"], chosen["description"] = d, s
        rec["description_html"] = sources[s].get("description_html") or "<p>" + htmllib.escape(d) + "</p>"
    elif sources.get("meta", {}).get("description"):
        d = sources["meta"]["description"]
        rec["description"], chosen["description"] = d, "meta"
        rec["description_html"] = "<p>" + htmllib.escape(d) + "</p>"

    # Характеристики — где пар больше
    cfg = fields_cfg.get("attributes") or {}
    order = _order("attributes", cfg, ["css", "heur", "jsonld"])
    best = None
    for s in order:
        kv = sources.get(s, {}).get("attributes") or {}
        if kv and (best is None or len(kv) > len(best[1])):
            best = (s, kv)
    if best:
        rec["attributes"], chosen["attributes"] = best[1], best[0]

    # Доводка
    if not rec.get("brand"):
        for k, v in (rec.get("attributes") or {}).items():
            if BRAND_KEY_RE.search(k):
                rec["brand"] = v
                break
    cat = [c for c in (rec.get("category") or []) if c]
    if cat and HOME_RE.match(cat[0]):
        cat = cat[1:]
    if cat and rec.get("name") and norm_ws(cat[-1]).lower() == norm_ws(rec["name"]).lower():
        cat = cat[:-1]
    rec["category"] = " > ".join(cat)
    if rec.get("old_price") and rec.get("price") and rec["old_price"] <= rec["price"]:
        rec.pop("old_price")
    if rec.get("currency"):
        rec["currency"] = str(rec["currency"]).upper()
    rec.setdefault("images", [])
    rec.setdefault("attributes", {})
    return rec, chosen


def clean_sources(sources, blacklist):
    if blacklist:
        for src in sources.values():
            if src.get("images"):
                src["images"] = [u for u in src["images"] if u not in blacklist]
    return sources


def extract_product(soup, url, profile=None):
    fields_cfg = (profile or {}).get("fields") or {}
    ex = Extractor(soup, url)
    ex.blacklist = set((profile or {}).get("image_blacklist") or [])
    rec, _ = assemble(clean_sources(ex.all_sources(fields_cfg), ex.blacklist), url, fields_cfg)
    return rec


def site_wide_images(soup, base):
    """Картинки из og:image / twitter:image страницы категории — общие для сайта, это не фото товара."""
    out = set()
    for t in soup.find_all("meta"):
        k = (t.get("property") or t.get("name") or "").lower()
        if k in ("og:image", "og:image:secure_url", "twitter:image") and t.get("content"):
            u = abs_url(base, t["content"])
            if u:
                out.add(u)
    return out


def drop_common_images(records, log=print, min_records=4):
    """Картинка, которая повторяется у большинства товаров, — это баннер/заглушка сайта."""
    if len(records) < min_records:
        return set()
    cnt = {}
    for r in records:
        for u in set(r.get("images") or []):
            cnt[u] = cnt.get(u, 0) + 1
    common = {u for u, n in cnt.items() if n >= max(3, 0.5 * len(records))}
    if common:
        for r in records:
            r["images"] = [u for u in (r.get("images") or []) if u not in common]
        log("Убраны общие картинки сайта (повторялись у большинства товаров): " + ", ".join(sorted(common)[:5]))
    return common


# ----------------------------------------------------------------------------
# Ссылки на товары в категории + пагинация
# ----------------------------------------------------------------------------
def make_link_spec(product_url, mask, use_query):
    p = urlparse(product_url)
    segs = [s for s in p.path.split("/") if s]
    spec = {"host": host_of(product_url), "segments": [], "trailing_slash": p.path.endswith("/"), "query": None}
    for i, s in enumerate(segs):
        if mask[i]:
            m = re.match(r"^.+?(\.[A-Za-z0-9]{2,5})$", s)
            spec["segments"].append({"ext": m.group(1).lower()} if m else {"any": True})
        else:
            spec["segments"].append(unquote(s))
    if use_query:
        spec["query"] = {k: (None if re.search(r"\d", v) else v) for k, v in parse_qsl(p.query, keep_blank_values=True)}
    return spec


def link_matches(profile, url):
    if profile.get("link_regex"):
        try:
            return re.search(profile["link_regex"], url) is not None
        except re.error:
            return False
    spec = profile.get("link_spec")
    if not spec:
        return False
    p = urlparse(url)
    if host_of(url) != spec["host"]:
        return False
    segs = [unquote(s) for s in p.path.split("/") if s]
    if len(segs) != len(spec["segments"]):
        return False
    if spec.get("trailing_slash") is False and p.path.endswith("/") and p.path != "/":
        return False  # пример товара без "/" на конце, а это, скорее всего, раздел каталога
    for s, rule in zip(segs, spec["segments"]):
        if isinstance(rule, str):
            if s != rule:
                return False
        elif "ext" in rule:
            if not s.lower().endswith(rule["ext"]) or len(s) <= len(rule["ext"]):
                return False
    if spec.get("query"):
        q = dict(parse_qsl(p.query, keep_blank_values=True))
        for k, v in spec["query"].items():
            if k not in q or (v is not None and q[k] != v):
                return False
    return True


def canon_url(profile, url):
    p = urlparse(url)
    spec = profile.get("link_spec") or {}
    if profile.get("link_regex") and not spec:
        return urlunparse((p.scheme, p.netloc, p.path, "", p.query, ""))
    if spec.get("query"):
        q = [(k, v) for k, v in parse_qsl(p.query, keep_blank_values=True) if k in spec["query"]]
        return urlunparse((p.scheme, p.netloc, p.path, "", urlencode(q), ""))
    return urlunparse((p.scheme, p.netloc, p.path, "", "", ""))


def _page_links(soup, base):
    for a in soup.find_all("a", href=True):
        u = abs_url(base, a["href"])
        if u:
            yield a, u


def card_image(a, base, profile):
    """Картинка из карточки товара в каталоге (ищем в ссылке или в её ближайшем «блоке-карточке»)."""
    def pick(el):
        for img in el.find_all("img"):
            u = best_img_url(img, base)
            if u and not junk_image(u, img) and u not in (profile.get("image_blacklist") or []):
                return u
        return None
    u = pick(a)
    if u:
        return u
    cur = a
    for _ in range(4):
        cur = cur.parent
        if not isinstance(cur, Tag) or cur.name in ("body", "html"):
            return None
        prods = {canon_url(profile, x) for _, x in _page_links(cur, base) if link_matches(profile, x)}
        if len(prods) > 1:
            return None
        u = pick(cur)
        if u:
            return u
    return None


def product_links(soup, base, profile, thumbs=None):
    root = soup
    if profile.get("listing_selector"):
        el = first_match(soup, profile["listing_selector"])
        if el is not None:
            root = el
    cat_urls = {canon_url(profile, u).rstrip("/") for u in profile.get("category_urls", [])}
    out, seen = [], set()
    for scope in ([root, soup] if root is not soup else [soup]):
        for a, u in _page_links(scope, base):
            if not link_matches(profile, u):
                continue
            c = canon_url(profile, u)
            if c.rstrip("/") in cat_urls or c in seen:
                continue
            seen.add(c)
            out.append(_keep_url(profile, u, c))
            if thumbs is not None:
                t = card_image(a, base, profile)
                if t:
                    thumbs[c] = t
        if out:
            break
    if len(out) < 3:
        for u in _text_urls(soup, base):
            if not link_matches(profile, u):
                continue
            c = canon_url(profile, u)
            if c.rstrip("/") in cat_urls or c in seen:
                continue
            seen.add(c)
            out.append(_keep_url(profile, u, c))
    return out


def _keep_url(profile, u, c):
    """Оставляем параметры вида ?productId=... (без них сайт может открыть другой вариант товара)."""
    ex = urlparse(profile.get("product_example") or "")
    if ex.query and any(re.search(r"\d", v) for k, v in parse_qsl(ex.query)):
        return u.split("#")[0]
    return c


URL_IN_TEXT_RE = re.compile(r"""(?:https?:)?//[^\s"'<>\\]+|/[A-Za-z0-9_\-%][^\s"'<>\\{}]*""")


def _text_urls(soup, base):
    """Ссылки, которые лежат не в <a>, а в JSON-данных страницы (Next.js, Nuxt, React и т.п.)."""
    raw = soup.__dict__.get("_raw_html")
    if raw is None:
        raw = "\n".join(s.string or s.get_text() for s in soup.find_all("script")) + "\n" + \
              " ".join(str(v) for t in soup.find_all(True) for k, v in t.attrs.items()
                       if k.startswith("data-") and isinstance(v, str) and "/" in v)
        soup.__dict__["_raw_html"] = raw
    raw = raw.replace("\\/", "/").replace("\\u002F", "/").replace("\\u002f", "/").replace("\\u0026", "&").replace("&amp;", "&")
    seen = set()
    for m in URL_IN_TEXT_RE.finditer(raw):
        u = m.group(0).rstrip(".,;)")
        if u in seen or len(u) > 500:
            continue
        seen.add(u)
        full = abs_url(base, u)
        if full:
            yield full


def learn_links(cat_soup, cat_url, product_url):
    """Подбираем шаблон ссылки на товар по примеру + ищем блок со списком товаров."""
    p = urlparse(product_url)
    segs = [s for s in p.path.split("/") if s]
    n = len(segs)
    q_var = any(re.search(r"\d", v) for k, v in parse_qsl(p.query))
    masks = []
    if q_var:
        masks.append(([False] * n, True))
    if n:
        dig = [bool(re.search(r"\d", s)) for s in segs]
        for k in range(1, n + 1):
            m = [i >= n - k or dig[i] for i in range(n)]
            if (m, False) not in masks:
                masks.append((m, False))
    base_prof = {"category_urls": [cat_url], "product_example": product_url}
    best = None
    for m, useq in masks:
        prof = dict(base_prof, link_spec=make_link_spec(product_url, m, useq))
        links = product_links(cat_soup, cat_url, prof)
        if best is None or (len(best[1]) < 3 and len(links) > len(best[1])):
            best = (prof["link_spec"], links)
        if len(links) >= 3:
            best = (prof["link_spec"], links)
            break
    spec, links = best if best else (make_link_spec(product_url, [True] * n, q_var), [])
    prof = dict(base_prof, link_spec=spec)
    listing = None
    anchors = [(a, canon_url(prof, u)) for a, u in _page_links(cat_soup, cat_url) if link_matches(prof, u)]
    total = len({u for a, u in anchors})
    if total >= 4:
        counts = {}
        for a, u in anchors:
            for anc in a.parents:
                if isinstance(anc, Tag) and anc.name not in ("html", "[document]"):
                    counts.setdefault(id(anc), [anc, set()])[1].add(u)
        cands = [anc for anc, s in counts.values() if len(s) >= 0.6 * total]
        if cands:
            deepest = max(cands, key=lambda e: len(list(e.parents)))
            if deepest.name != "body":
                listing = build_selector(cat_soup, deepest)
    return spec, listing, links


def find_next_page(soup, url):
    def ok(u):
        return u and host_of(u) == host_of(url) and u.split("#")[0] != url.split("#")[0]
    for t in soup.find_all(["link", "a"], href=True):
        if "next" in [r.lower() for r in (t.get("rel") or [])]:
            u = abs_url(url, t["href"])
            if ok(u):
                return u
    anchors = list(_page_links(soup, url))
    for a, u in anchors:
        meta = cls_id(a) + " " + (a.get("aria-label") or "") + " " + (a.get("title") or "")
        par = a.parent if isinstance(a.parent, Tag) else None
        if (NEXT_CLS_RE.search(meta) or (par is not None and par.name == "li" and NEXT_CLS_RE.search(cls_id(par)))) and ok(u):
            return u
    for a, u in anchors:
        if NEXT_TEXT_RE.match(text_of(a)) and ok(u):
            return u
    for cont in soup.find_all(True):
        if not PAGIN_RE.search(cls_id(cont)):
            continue
        cur = None
        for e in cont.find_all(True):
            t = text_of(e)
            if not t.isdigit():
                continue
            if e.get("aria-current") or re.search(r"active|current|selected", cls_id(e) + " " + cls_id(e.parent)) \
                    or (e.name == "span" and not e.find_parent("a")):
                cur = int(t)
                break
        if cur:
            for a in cont.find_all("a", href=True):
                if text_of(a) == str(cur + 1):
                    u = abs_url(url, a["href"])
                    if ok(u):
                        return u
    return None


def collect_links(profile, fetcher, max_pages=50, log=print, stop=lambda: False, thumbs=None, stats=None, limit=0):
    links, seen = [], set()
    stats = stats if stats is not None else {}
    tpl = profile.get("pages_template")
    for cat in profile.get("category_urls", []):
        url, page, visited = cat, 1, set()
        while url and page <= max_pages and not stop():
            if url in visited:
                break
            visited.add(url)
            try:
                final, soup = fetcher.soup(url)
            except Exception as e:
                log(f"  ! {e}")
                break
            found = product_links(soup, final, profile, thumbs)
            if not found and page == 1 and profile.get("link_regex") and profile.get("link_spec"):
                log("  Шаблон ссылок (regex) не подошёл ни к одной ссылке — использую автоопределение.")
                profile["link_regex"] = None
                found = product_links(soup, final, profile, thumbs)
            if not found and page == 1:
                log("  Товары не найдены в коде страницы. Возможно, сайт подгружает их скриптом — "
                    "попробуйте режим «Рендерить JavaScript» или пришлите ссылки разработчику.")
            new = [u for u in found if u not in seen]
            for u in new:
                seen.add(u)
                links.append(u)
            stats["pages"] = stats.get("pages", 0) + 1
            stats["links"] = len(links)
            log(f"Страница {page}: товаров на странице {len(found)}, новых {len(new)} (всего {len(links)})")
            if limit and len(links) >= limit:
                log(f"  Набрано {limit} товаров (лимит) — дальше страницы не листаю.")
                return links
            if not new and page > 1:
                break
            page += 1
            if tpl and "{n}" in tpl:
                url = tpl.replace("{n}", str(page))
            else:
                url = find_next_page(soup, final)
                if not url and page == 2 and found:
                    tpl = _guess_pages(profile, fetcher, cat, seen, log)
                    if tpl:
                        url = tpl.replace("{n}", "2")
        tpl = profile.get("pages_template")
    return links


def _guess_pages(profile, fetcher, cat, seen, log):
    """Кнопки «Следующая» нет — пробуем типовые адреса 2-й страницы."""
    p = urlparse(cat)
    base = urlunparse((p.scheme, p.netloc, p.path, "", "", ""))
    q = p.query + "&" if p.query else ""
    slash = base if base.endswith("/") else base + "/"
    for tpl in (f"{base}?{q}page={{n}}", f"{base}?{q}PAGEN_1={{n}}", f"{slash}page/{{n}}/",
                f"{base}?{q}p={{n}}", f"{slash}page-{{n}}/", f"{base}/page{{n}}"):
        try:
            final, soup = fetcher.soup(tpl.replace("{n}", "2"))
        except Exception:
            continue
        found = product_links(soup, final, profile)
        if found and any(u not in seen for u in found):
            log(f"  Пагинация подобрана автоматически: {tpl}")
            return tpl
    log("  Других страниц не найдено.")
    return None


# ----------------------------------------------------------------------------
# Обучение профиля
# ----------------------------------------------------------------------------
def _find_text_el(ex, value, kind):
    if empty(value):
        return None
    cands = []
    for s in ex.soup.find_all(string=True):
        par = s.parent
        if par is None or par.name in ("script", "style", "title", "head", "meta", "option") or isinstance(s, Comment):
            continue
        t = norm_ws(s)
        if not t:
            continue
        if kind == "name" and t.lower() == str(value).lower():
            cands.append(par)
        elif kind == "price" and len(t) < 40 and parse_price(t) == value:
            cands.append(par)
        elif kind == "text" and str(value) in t and len(t) < 120:
            cands.append(par)
    cands = [c for c in cands if not ex.bad(c)]
    if not cands:
        return None
    after = [c for c in cands if ex.pos(c) >= ex.h1_idx] or cands
    return after[0]


def _close(a, b):
    if empty(a) or empty(b):
        return False
    if isinstance(a, float) or isinstance(b, float):
        return parse_price(a) == parse_price(b)
    a, b = norm_ws(a).lower(), norm_ws(b).lower()
    return a == b or a in b or b in a


def learn_profile(fetcher, category_url, product_url, log=print, verify=3):
    log(f"Парсер версии {VERSION}")
    log(f"Загружаю категорию: {category_url}")
    c_final, csoup = fetcher.soup(category_url)
    log(f"Загружаю пример товара: {product_url}")
    p_final, psoup = fetcher.soup(product_url)
    blacklist = site_wide_images(csoup, c_final) & site_wide_images(psoup, p_final)
    if blacklist:
        log("Общая картинка сайта (не фото товара, пропускаю): " + ", ".join(sorted(blacklist)))
    ex = Extractor(psoup, p_final)
    ex.blacklist = blacklist
    sources = clean_sources(ex.all_sources(), blacklist)
    rec, chosen = assemble(sources, p_final)
    heur = sources.get("heur", {})
    found = [k for k in ("jsonld", "microdata", "meta") if sources.get(k)]
    log("Найденная разметка: " + (", ".join(found) if found else "нет (будут использованы эвристики)"))

    fields = {}
    for f in FIELDS:
        src = chosen.get(f)
        cfg = {"source": src, "selector": None, "attr": None, "force": False}
        ref = ex.refs.get(f)
        if f in ("images", "attributes", "description", "category"):
            pass  # контейнер из эвристики
        elif ref is not None and not _close(heur.get(f), rec.get(f)):
            ref = None
        if ref is None and f == "name":
            ref = _find_text_el(ex, rec.get("name"), "name")
        if ref is None and f == "price":
            ref = _find_text_el(ex, rec.get("price"), "price")
        if ref is None and f == "sku" and rec.get("sku"):
            ref = _find_text_el(ex, rec.get("sku"), "text")
        if ref is not None and f != "currency":
            cfg["selector"] = build_selector(psoup, ref)
            if f == "price" and ref.get("itemprop") == "price" and ref.get("content"):
                cfg["attr"] = "content"
        val = rec.get(f)
        if f == "images":
            cfg["example"] = (val or [])[:3]
            cfg["example_count"] = len(val or [])
            if src not in ("heur", "css"):
                cfg["selector"] = None  # галерея из разметки надёжнее (не путаем с фото других вариантов)
        elif f == "attributes":
            cfg["example"] = dict(list((val or {}).items())[:5])
        elif isinstance(val, str):
            cfg["example"] = val[:150]
        else:
            cfg["example"] = val
        fields[f] = cfg

    spec, listing, links = learn_links(csoup, c_final, p_final)
    if len(links) < 3 and not fetcher.render:
        log("Товаров в коде страницы почти нет — сайт, похоже, рисует каталог скриптом. "
            "Открываю страницу через браузер (Edge/Chrome)...")
        try:
            fetcher.render = True
            c2, s2 = fetcher.soup(category_url)
            spec2, listing2, links2 = learn_links(s2, c2, p_final)
            if len(links2) > len(links):
                c_final, csoup, spec, listing, links = c2, s2, spec2, listing2, links2
                log(f"Через браузер найдено товаров: {len(links)}. Дальше работаю в этом режиме (медленнее).")
            else:
                fetcher.render = False
                log("Через браузер товаров больше не стало.")
        except Exception as e:
            fetcher.render = False
            log(f"  Режим браузера недоступен: {e}")
    log(f"Ссылок на товары на первой странице: {len(links)}" + (f" (блок списка: {listing})" if listing else ""))
    nxt = find_next_page(csoup, c_final)
    log("Пагинация: " + (f"следующая страница {nxt}" if nxt else "не найдена (только одна страница?)"))

    profile = {
        "version": VERSION,
        "site": host_of(c_final),
        "category_urls": [category_url],
        "product_example": product_url,
        "link_spec": spec,
        "link_regex": None,
        "listing_selector": listing,
        "pages_template": None,
        "render": bool(fetcher.render),
        "image_blacklist": sorted(blacklist),
        "fields": fields,
    }

    thumbs = {}
    product_links(csoup, c_final, profile, thumbs)
    rec["_thumb"] = thumbs.get(canon_url(profile, p_final)) or thumbs.get(canon_url(profile, product_url))
    samples = [rec]
    others = [u for u in links if canon_url(profile, u).rstrip("/") != canon_url(profile, p_final).rstrip("/")][:verify]
    for u in others:
        try:
            _, s = fetcher.soup(u)
            r = extract_product(s, u, profile)
            r["_thumb"] = thumbs.get(canon_url(profile, u))
            samples.append(r)
        except Exception as e:
            log(f"  ! проверка {u}: {e}")
    common = drop_common_images(samples, log, min_records=3) if len(samples) >= 3 else set()
    if common:
        profile["image_blacklist"] = sorted(set(profile["image_blacklist"]) | common)
    used_thumb = 0
    for r in samples:
        t = r.pop("_thumb", None)
        if not r.get("images") and t and t not in common:
            r["images"] = [t]
            used_thumb += 1
    if used_thumb:
        log("На страницах товара своих фото не нашлось — беру картинку из карточки в каталоге.")
    profile["fields"]["images"]["example"] = (rec.get("images") or [])[:3]
    return profile, samples


def report_text(profile, samples):
    names = {"name": "Название", "price": "Цена", "old_price": "Старая цена", "currency": "Валюта",
             "sku": "Артикул", "brand": "Бренд", "availability": "Наличие", "category": "Категория",
             "description": "Описание", "images": "Фото", "attributes": "Характеристики"}
    lines = ["", "Поле            | Источник  | Заполнено | Пример", "-" * 90]
    for f in FIELDS:
        cfg = profile["fields"].get(f, {})
        filled = sum(1 for s in samples if not empty(s.get(f)))
        ex = cfg.get("example")
        if f == "images":
            ex = f"{len(samples[0].get('images', []))} шт: " + ", ".join(ex or [])
        elif f == "attributes":
            ex = f"{len(samples[0].get('attributes', {}))} шт: " + "; ".join(f"{k}: {v}" for k, v in (ex or {}).items())
        ex = norm_ws(ex if ex is not None else "—")[:70]
        lines.append(f"{names[f]:<15} | {str(cfg.get('source') or '—'):<9} | {filled}/{len(samples):<7} | {ex}")
    return "\n".join(lines)


# ----------------------------------------------------------------------------
# Выгрузка
# ----------------------------------------------------------------------------
BASE_COLS = [("url", "URL"), ("name", "Название"), ("price", "Цена"), ("old_price", "Старая цена"),
             ("currency", "Валюта"), ("sku", "Артикул"), ("brand", "Бренд"), ("availability", "Наличие"),
             ("category", "Категория"), ("images", "Фото (ссылки)"), ("image_count", "Кол-во фото"),
             ("main_image", "Главное фото"), ("description", "Описание (текст)"),
             ("description_html", "Описание (HTML)"), ("attributes_json", "Характеристики (JSON)")]


# какое поле -> какие колонки
FIELD_COLS = {"name": ["name"], "price": ["price"], "old_price": ["old_price"], "currency": ["currency"],
              "sku": ["sku"], "brand": ["brand"], "availability": ["availability"], "category": ["category"],
              "images": ["images", "image_count", "main_image"], "description": ["description", "description_html"],
              "attributes": ["attributes_json"]}
FIELD_TITLES = {"name": "Название", "price": "Цена", "old_price": "Старая цена", "currency": "Валюта",
                "sku": "Артикул", "brand": "Бренд", "availability": "Наличие", "category": "Категория",
                "images": "Фото", "description": "Описание", "attributes": "Характеристики"}


def norm_fields(fields):
    """'name,images' / ['name','images'] / None -> список полей (None = все)."""
    if not fields:
        return None
    if isinstance(fields, str):
        fields = re.split(r"[,;\s]+", fields)
    aliases = {"title": "name", "photo": "images", "photos": "images", "image": "images", "img": "images",
               "desc": "description", "attrs": "attributes", "specs": "attributes", "oldprice": "old_price",
               "stock": "availability", "article": "sku"}
    out = []
    for f in fields:
        f = aliases.get(f.strip().lower(), f.strip().lower())
        if f in FIELD_COLS and f not in out:
            out.append(f)
    return out or None


def filter_record(r, fields):
    if not fields:
        return r
    keep = {"url"} | set(fields)
    if "description" in fields:
        keep.add("description_html")
    if "images" in fields:
        keep.add("local_images")
    return {k: v for k, v in r.items() if k in keep}


def to_rows(records, images_sep=", ", attr_columns=True, fields=None):
    fields = norm_fields(fields)
    cols = None if not fields else {"url"} | {c for f in fields for c in FIELD_COLS[f]}
    base = [(k, h) for k, h in BASE_COLS if cols is None or k in cols]
    attr_keys = []
    if attr_columns and (not fields or "attributes" in fields):
        for r in records:
            for k in (r.get("attributes") or {}):
                if k not in attr_keys:
                    attr_keys.append(k)
    has_local = any(r.get("local_images") for r in records) and (not fields or "images" in fields)
    headers = [h for _, h in base] + (["Фото (локально)"] if has_local else []) + [f"Х: {k}" for k in attr_keys]
    rows = []
    for r in records:
        imgs = r.get("images") or []
        vals = {"images": images_sep.join(imgs), "image_count": len(imgs), "main_image": imgs[0] if imgs else "",
                "price": fmt_price(r.get("price")), "old_price": fmt_price(r.get("old_price")),
                "attributes_json": json.dumps(r.get("attributes") or {}, ensure_ascii=False)}
        row = [vals.get(k, r.get(k, "")) for k, _ in base]
        if has_local:
            row.append(images_sep.join(r.get("local_images") or []))
        row += [(r.get("attributes") or {}).get(k, "") for k in attr_keys]
        rows.append(row)
    return headers, rows


def save_results(records, path, fmt=None, images_sep=", ", delimiter=",", fields=None):
    fmt = (fmt or os.path.splitext(path)[1].lstrip(".") or "xlsx").lower()
    fields = norm_fields(fields)
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    if fmt == "json":
        with open(path, "w", encoding="utf-8") as f:
            json.dump([filter_record(r, fields) for r in records], f, ensure_ascii=False, indent=2)
        return path
    headers, rows = to_rows(records, images_sep, fields=fields)
    if fmt == "csv":
        with open(path, "w", encoding="utf-8-sig", newline="") as f:
            w = csv.writer(f, delimiter=delimiter)
            w.writerow(headers)
            w.writerows(rows)
        return path
    try:
        from openpyxl import Workbook
        from openpyxl.styles import Font, Alignment
    except ImportError:
        raise RuntimeError("Для XLSX установите openpyxl: pip install openpyxl")
    wb = Workbook()
    ws = wb.active
    ws.title = "Товары"
    ws.append(headers)
    for c in ws[1]:
        c.font = Font(bold=True)
    for row in rows:
        ws.append([(v[:32000] if isinstance(v, str) else v) for v in row])
    ws.freeze_panes = "B2"
    widths = {"URL": 40, "Название": 45, "Фото (ссылки)": 60, "Описание (текст)": 60, "Описание (HTML)": 40, "Главное фото": 40}
    from openpyxl.utils import get_column_letter
    for i, h in enumerate(headers, 1):
        ws.column_dimensions[get_column_letter(i)].width = widths.get(h, 16)
    for row in ws.iter_rows(min_row=2):
        for c in row:
            c.alignment = Alignment(vertical="top", wrap_text=False)
    wb.save(path)
    return path


def safe_name(s, maxlen=60):
    s = re.sub(r"[^\w\-]+", "_", str(s or ""), flags=re.U).strip("_")
    return s[:maxlen] or "item"


def download_images(fetcher, rec, folder, n):
    sub = os.path.join(folder, f"{n:04d}_{safe_name(rec.get('sku') or rec.get('name'))}")
    os.makedirs(sub, exist_ok=True)
    local = []
    for i, u in enumerate(rec.get("images") or [], 1):
        try:
            data, ctype = fetcher.get_bytes(u, referer=rec.get("url"))
            ext = os.path.splitext(urlparse(u).path)[1].lower()
            if ext not in (".jpg", ".jpeg", ".png", ".webp", ".gif", ".avif", ".bmp", ".svg"):
                ext = "." + (ctype.split("/")[-1].split(";")[0].replace("svg+xml", "svg") if "image/" in ctype else "jpg")
            p = os.path.join(sub, f"{i}{ext}")
            with open(p, "wb") as f:
                f.write(data)
            local.append(os.path.relpath(p, folder))
        except Exception:
            local.append("")
    rec["local_images"] = local


# ----------------------------------------------------------------------------
# Полный прогон
# ----------------------------------------------------------------------------
def run_profile(profile, fetcher, max_pages=50, limit=0, log=print, on_record=None,
                stop=lambda: False, images_dir=None, stats=None):
    stats = stats if stats is not None else {}
    stats["stage"] = "links"
    log("Собираю ссылки на товары...")
    thumbs = {}
    links = collect_links(profile, fetcher, max_pages, log, stop, thumbs, stats, limit)
    if limit:
        links = links[:limit]
    stats["stage"] = "products"
    stats["total"] = len(links)
    stats["t_products"] = time.time()
    log(f"Всего товаров к обработке: {len(links)}")
    records, counts = [], {}
    common = set(profile.get("image_blacklist") or [])
    said = [False]

    def fix_images(r):
        r["images"] = [x for x in (r.get("images") or []) if x not in common]
        t = thumbs.get(canon_url(profile, r["url"]))
        if not r["images"] and t and t not in common:
            r["images"] = [t]
            if not said[0]:
                log("  Своих фото на странице товара нет — беру картинку из карточки в каталоге.")
                said[0] = True

    for i, u in enumerate(links, 1):
        if stop():
            log("Остановлено пользователем.")
            break
        try:
            final, soup = fetcher.soup(u)
            rec = extract_product(soup, final, profile)
            rec["url"] = u
            for x in set(rec.get("images") or []):
                counts[x] = counts.get(x, 0) + 1
            n = len(records) + 1
            if n >= 4:
                new_common = {x for x, c in counts.items() if c >= 3 and c >= 0.75 * n} - common
                if new_common:
                    common |= new_common
                    log("  Картинка повторяется у всех товаров — это не фото товара, убираю: " + ", ".join(sorted(new_common)[:3]))
                    for r in records:
                        fix_images(r)
            fix_images(rec)
            if images_dir:
                download_images(fetcher, rec, images_dir, i)
            records.append(rec)
            if on_record:
                on_record(rec, i, len(links))
            log(f"[{i}/{len(links)}] {rec.get('name') or '(без названия)'} — {fmt_price(rec.get('price'))} "
                f"{rec.get('currency') or ''}, фото: {len(rec.get('images', []))}")
        except Exception as e:
            stats["errors"] = stats.get("errors", 0) + 1
            log(f"[{i}/{len(links)}] ! ошибка {u}: {e}")
        stats["processed"] = i
    return records


# ----------------------------------------------------------------------------
# Веб-интерфейс
# ----------------------------------------------------------------------------
APP_ICON_SVG = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64"><defs><linearGradient id="g" x1="0" y1="0" x2="1" y2="1">'
                '<stop offset="0" stop-color="#6366f1"/><stop offset="1" stop-color="#4338ca"/></linearGradient></defs>'
                '<rect width="64" height="64" rx="15" fill="url(#g)"/><path d="M17 24h30l-3.2 21.5a3 3 0 0 1-3 2.5H23.2a3 3 0 0 1-3-2.5z" fill="#fff"/>'
                '<path d="M25 24v-3.5a7 7 0 0 1 14 0V24" stroke="#fff" stroke-width="4" stroke-linecap="round" fill="none"/>'
                '<circle cx="32" cy="36" r="5" fill="#4f46e5"/></svg>')

WEB_PAGE = r"""<!doctype html><html lang="ru"><head><meta charset="utf-8">
<title>Shop Parser</title><meta name="viewport" content="width=device-width,initial-scale=1">
<link rel="icon" href="/favicon.svg" type="image/svg+xml">
<style>
:root{--bg:#f3f4f8;--panel:#fff;--ink:#14161f;--ink2:#3b4152;--mute:#7a8094;--line:#e7e9f0;--soft:#f6f7fb;
--acc:#4f46e5;--acc2:#6366f1;--accbg:#eef0ff;--ok:#059669;--okbg:#e7f8f1;--warn:#d97706;--err:#dc2626;--errbg:#fdecec;
--r:14px;--sh:0 1px 2px rgba(20,22,31,.04),0 4px 16px rgba(20,22,31,.05)}
@media (prefers-color-scheme:dark){:root{--bg:#0f1117;--panel:#171a23;--ink:#eef0f6;--ink2:#c9cdda;--mute:#8a90a3;--line:#262a37;--soft:#1d2130;
--accbg:#23264a;--okbg:#0f2e25;--errbg:#3a1717;--sh:0 1px 2px rgba(0,0,0,.3)}}
*{box-sizing:border-box}html,body{height:100%}
body{margin:0;font:14px/1.45 "Segoe UI Variable Text","Segoe UI",system-ui,-apple-system,Roboto,sans-serif;background:var(--bg);color:var(--ink);-webkit-font-smoothing:antialiased}
button,input,textarea{font:inherit;color:inherit}
.top{height:58px;display:flex;align-items:center;gap:12px;padding:0 22px;background:var(--panel);border-bottom:1px solid var(--line);position:sticky;top:0;z-index:5}
.top img{width:30px;height:30px}.brand{font-weight:700;font-size:16px;letter-spacing:-.01em}.ver{color:var(--mute);font-size:12px;margin-left:2px}
.top .sp{flex:1}
.ghost{background:transparent;border:1px solid var(--line);border-radius:10px;padding:7px 12px;cursor:pointer;color:var(--ink2);display:inline-flex;gap:7px;align-items:center}
.ghost:hover{background:var(--soft)}
.wrap{display:grid;grid-template-columns:400px 1fr;gap:18px;padding:18px 22px;max-width:1600px;margin:0 auto}
@media (max-width:1000px){.wrap{grid-template-columns:1fr}}
.card{background:var(--panel);border:1px solid var(--line);border-radius:var(--r);box-shadow:var(--sh)}
.pad{padding:18px}
h2{font-size:15px;margin:0 0 14px;font-weight:650;letter-spacing:-.01em}
label.f{display:block;font-size:12.5px;font-weight:600;color:var(--ink2);margin:14px 0 6px}
input[type=text],input[type=number],textarea{width:100%;background:var(--soft);border:1px solid var(--line);border-radius:10px;padding:9px 11px;outline:none;transition:.15s}
input:focus,textarea:focus{border-color:var(--acc2);background:var(--panel);box-shadow:0 0 0 3px var(--accbg)}
textarea{resize:vertical;min-height:44px}
.row3{display:grid;grid-template-columns:repeat(3,1fr);gap:10px}
.pills{display:flex;flex-wrap:wrap;gap:7px}
.pill{border:1px dashed var(--line);background:transparent;border-radius:999px;padding:6px 12px 6px 9px;cursor:pointer;font-size:13px;color:var(--mute);
 user-select:none;transition:.12s;display:inline-flex;align-items:center;gap:6px;text-decoration:line-through;text-decoration-color:rgba(122,128,148,.5)}
.pill::before{content:"";width:15px;height:15px;border-radius:4px;border:1.5px solid var(--line);background:var(--panel);flex:none}
.pill.on{border:1px solid transparent;background:var(--accbg);color:var(--acc);font-weight:600;text-decoration:none}
.pill.on::before{content:"✓";background:var(--acc);border-color:var(--acc);color:#fff;font-size:11px;line-height:13px;text-align:center;font-weight:700}
.selinfo{font-weight:400;color:var(--mute);font-size:12px;margin-left:6px}
.presets{display:flex;flex-wrap:wrap;gap:4px 12px;margin-top:8px;font-size:12px}
.presets a{color:var(--mute);text-decoration:none;cursor:pointer}.presets a:hover{color:var(--acc)}
details{margin-top:14px;border-top:1px dashed var(--line);padding-top:10px}
summary{cursor:pointer;color:var(--ink2);font-weight:600;font-size:13px;list-style:none}summary::before{content:"▸ ";color:var(--mute)}details[open] summary::before{content:"▾ "}
.chk{display:flex;gap:8px;align-items:flex-start;margin-top:10px;font-size:13px;color:var(--ink2);cursor:pointer}
.chk input{margin-top:3px;accent-color:var(--acc)}
.hint{font-size:12px;color:var(--mute);margin-top:4px}
.go{width:100%;margin-top:18px;border:0;border-radius:12px;padding:13px;font-weight:650;font-size:15px;color:#fff;cursor:pointer;
background:linear-gradient(135deg,var(--acc2),var(--acc));box-shadow:0 6px 18px rgba(79,70,229,.28);transition:.15s}
.go:hover{transform:translateY(-1px)}.go:disabled{opacity:.55;cursor:default;transform:none;box-shadow:none}
.stop{background:var(--errbg);color:var(--err);border:0;border-radius:10px;padding:8px 14px;font-weight:600;cursor:pointer}
/* статус */
.status{padding:20px 22px}
.shead{display:flex;align-items:center;gap:14px}
.dot{width:12px;height:12px;border-radius:50%;background:var(--mute);flex:none}
.dot.run{background:var(--acc);box-shadow:0 0 0 0 rgba(79,70,229,.5);animation:pulse 1.6s infinite}
.dot.ok{background:var(--ok)}.dot.err{background:var(--err)}.dot.stop{background:var(--warn)}
@keyframes pulse{0%{box-shadow:0 0 0 0 rgba(79,70,229,.45)}70%{box-shadow:0 0 0 10px rgba(79,70,229,0)}100%{box-shadow:0 0 0 0 rgba(79,70,229,0)}}
.stitle{font-size:18px;font-weight:700;letter-spacing:-.01em}.ssub{color:var(--mute);font-size:13px}
.steps{display:grid;grid-template-columns:repeat(4,1fr);gap:8px;margin:18px 0 16px}
.step{display:flex;align-items:center;gap:9px;padding:10px 12px;border-radius:11px;background:var(--soft);color:var(--mute);font-size:13px;font-weight:600}
.step i{width:22px;height:22px;border-radius:50%;display:grid;place-items:center;font-style:normal;font-size:12px;background:var(--line);color:var(--mute);flex:none}
.step.act{background:var(--accbg);color:var(--acc)}.step.act i{background:var(--acc);color:#fff;animation:pulse 1.6s infinite}
.step.done{color:var(--ok)}.step.done i{background:var(--ok);color:#fff}
.big{display:flex;align-items:baseline;gap:12px;flex-wrap:wrap}
.pct{font-size:44px;font-weight:750;letter-spacing:-.03em;line-height:1}
.pctsub{color:var(--ink2);font-size:14px}
.bar{height:10px;border-radius:99px;background:var(--soft);overflow:hidden;margin:12px 0 6px;border:1px solid var(--line)}
.bar>div{height:100%;width:0;border-radius:99px;background:linear-gradient(90deg,var(--acc2),var(--acc));transition:width .6s ease}
.bar.ind>div{width:35%!important;animation:ind 1.3s infinite ease-in-out}
@keyframes ind{0%{margin-left:-35%}100%{margin-left:100%}}
.bar.ok>div{background:var(--ok)}
.times{display:flex;gap:18px;color:var(--mute);font-size:12.5px;flex-wrap:wrap}.times b{color:var(--ink2);font-weight:600}
.tiles{display:grid;grid-template-columns:repeat(5,1fr);gap:10px;margin-top:16px}
@media (max-width:1250px){.tiles{grid-template-columns:repeat(3,1fr)}}
.tile{background:var(--soft);border-radius:12px;padding:12px 14px}
.tile .v{font-size:22px;font-weight:700;letter-spacing:-.02em}.tile .k{font-size:12px;color:var(--mute)}
.tile.e .v{color:var(--err)}
.finish{display:none;margin-top:16px;border-radius:12px;padding:16px 18px;background:var(--okbg);border:1px solid rgba(5,150,105,.25)}
.finish.show{display:block;animation:pop .35s ease}.finish.bad{background:var(--errbg);border-color:rgba(220,38,38,.25)}
@keyframes pop{from{transform:scale(.98);opacity:0}to{transform:none;opacity:1}}
.finish h3{margin:0 0 4px;font-size:16px}.finish p{margin:0 0 12px;color:var(--ink2)}
.dl{display:flex;gap:8px;flex-wrap:wrap}
.btn{border:0;border-radius:10px;padding:9px 14px;font-weight:600;cursor:pointer;background:var(--panel);color:var(--ink);border:1px solid var(--line);text-decoration:none;display:inline-flex;gap:7px;align-items:center}
.btn.pri{background:var(--acc);color:#fff;border-color:transparent}
.btn:hover{filter:brightness(.97)}
/* вкладки */
.tabs{display:flex;gap:4px;padding:10px 12px 0;border-bottom:1px solid var(--line)}
.tab{border:0;background:transparent;padding:10px 14px;cursor:pointer;color:var(--mute);font-weight:600;border-bottom:2px solid transparent;margin-bottom:-1px}
.tab.on{color:var(--acc);border-color:var(--acc)}
.tab .n{background:var(--soft);border-radius:99px;padding:1px 8px;font-size:12px;margin-left:5px;color:var(--ink2)}
.tbar{display:flex;gap:10px;align-items:center;padding:12px 16px}
.tbar input{max-width:320px}
.pane{display:none}.pane.on{display:block}
.tw{max-height:560px;overflow:auto}
table{border-collapse:collapse;width:100%}
th{position:sticky;top:0;background:var(--panel);font-size:12px;color:var(--mute);font-weight:600;text-align:left;padding:9px 12px;border-bottom:1px solid var(--line);z-index:1}
td{padding:9px 12px;border-bottom:1px solid var(--line);vertical-align:top}
tr:hover td{background:var(--soft)}
.th{display:flex;gap:5px}.th img{width:48px;height:48px;object-fit:contain;border-radius:8px;background:#fff;border:1px solid var(--line)}
.nm a{color:var(--ink);text-decoration:none;font-weight:600}.nm a:hover{color:var(--acc)}
.cat{font-size:12px;color:var(--mute)}
.price{font-weight:700;white-space:nowrap}.old{color:var(--mute);text-decoration:line-through;font-size:12px;font-weight:400}
.badge{display:inline-block;background:var(--soft);border-radius:6px;padding:2px 7px;font-size:12px;color:var(--ink2)}
code{background:var(--soft);padding:2px 6px;border-radius:5px;font-size:12px;word-break:break-all}
#log{margin:0;padding:14px 16px;font:12px/1.6 "Cascadia Mono",Consolas,ui-monospace,monospace;white-space:pre-wrap;color:var(--ink2);max-height:560px;overflow:auto}
.empty{padding:50px 20px;text-align:center;color:var(--mute)}
.empty .ic{font-size:38px;margin-bottom:8px;opacity:.6}
.modal{position:fixed;inset:0;background:rgba(15,17,23,.45);display:none;align-items:center;justify-content:center;z-index:20;padding:20px}
.modal.show{display:flex;animation:pop .2s ease}
.mbox{background:var(--panel);border:1px solid var(--line);border-radius:18px;box-shadow:0 20px 60px rgba(0,0,0,.25);max-width:520px;width:100%;padding:26px 28px;position:relative}
.mbox .x{position:absolute;right:14px;top:12px;border:0;background:transparent;font-size:22px;color:var(--mute);cursor:pointer;line-height:1}
.mhead{display:flex;align-items:center;gap:14px;margin-bottom:16px}.mhead img{width:52px;height:52px}
.mhead .t{font-size:20px;font-weight:750;letter-spacing:-.02em}.mhead .v{color:var(--mute);font-size:13px}
.mbox p{margin:0 0 16px;color:var(--ink2);line-height:1.55}
.kv{display:grid;grid-template-columns:130px 1fr;gap:8px 12px;font-size:13.5px;border-top:1px solid var(--line);padding-top:14px}
.kv .k{color:var(--mute)}.kv .v{font-weight:600}
.lic{margin-top:14px;font-size:11.5px;color:var(--mute);background:var(--soft);border-radius:10px;padding:10px 12px;max-height:130px;overflow:auto;white-space:pre-wrap;line-height:1.45}
.toast{position:fixed;right:22px;bottom:22px;background:var(--ink);color:var(--panel);padding:12px 16px;border-radius:12px;box-shadow:var(--sh);display:none;z-index:9}
</style></head><body>
<div class="top"><button class="ghost" onclick="aboutOpen()" title="О программе">ⓘ О программе</button>
 <div class="sp"></div>
 <button class="ghost" onclick="openFolder()">📁 Папка с результатами</button>
 <button class="ghost" onclick="quitApp()" title="Закрыть программу">⏻ Выход</button></div>
<div class="wrap">
 <div class="card pad" id="form">
  <h2>Новая задача</h2>
  <label class="f">Ссылка на категорию <span class="hint">(можно несколько — каждую с новой строки)</span></label>
  <textarea id="cat" rows="2" placeholder="https://partner.com/catalog/phones/"></textarea>
  <label class="f">Ссылка на любой товар из этой категории</label>
  <input type="text" id="prod" placeholder="https://partner.com/catalog/phones/iphone-15">
  <label class="f">Что собирать <span class="selinfo" id="selinfo"></span></label>
  <div class="pills" id="flds"></div>
  <div class="presets"><a onclick="setOnly(ALL)">все</a><a onclick="setOnly(['images'])">только фото</a>
   <a onclick="setOnly(['name','description'])">название + описание</a><a onclick="setOnly(['name','price','old_price','currency','availability'])">цены и наличие</a>
   <a onclick="setOnly(['name','attributes'])">характеристики</a></div>
  <div class="row3">
   <div><label class="f">Страниц макс.</label><input type="number" id="pages" value="50" min="1"></div>
   <div><label class="f">Товаров (0=все)</label><input type="number" id="limit" value="0" min="0"></div>
   <div><label class="f">Пауза, сек</label><input type="number" id="delay" value="1" step="0.5" min="0"></div>
  </div>
  <label class="chk"><input type="checkbox" id="dl"> <span>Скачать фото на диск<div class="hint">в папку результатов, по папке на товар</div></span></label>
  <details><summary>Дополнительно</summary>
   <label class="f">Шаблон ссылки на товар (regex) — обычно оставьте пустым</label><input type="text" id="regex" placeholder="пусто = автоопределение">
   <label class="f">Шаблон страниц ({n} — номер страницы)</label><input type="text" id="tpl" placeholder="пусто = автоопределение">
   <label class="f">Cookie (если сайт требует вход)</label><input type="text" id="cookie">
   <label class="chk"><input type="checkbox" id="render"> <span>Всегда открывать страницы через браузер<div class="hint">для сайтов, где каталог рисуется скриптом (медленнее)</div></span></label>
  </details>
  <button class="go" id="go" onclick="start()">Начать сбор</button>
  <div class="hint" id="gohint" style="text-align:center;margin-top:8px">Для проверки поставьте «Товаров» = 5</div>
 </div>

 <div style="display:flex;flex-direction:column;gap:18px;min-width:0">
  <div class="card status">
   <div class="shead"><div class="dot" id="dot"></div><div style="flex:1"><div class="stitle" id="stitle">Готов к работе</div>
    <div class="ssub" id="ssub">Вставьте ссылки слева и нажмите «Начать сбор»</div></div><div id="ctl"></div></div>
   <div class="steps" id="steps">
    <div class="step" data-s="analyze"><i>1</i>Анализ страницы</div><div class="step" data-s="links"><i>2</i>Поиск товаров</div>
    <div class="step" data-s="products"><i>3</i>Сбор данных</div><div class="step" data-s="done"><i>✓</i>Готово</div></div>
   <div class="big"><div class="pct" id="pct">—</div><div class="pctsub" id="pctsub"></div></div>
   <div class="bar" id="bar"><div></div></div>
   <div class="times"><span>Прошло: <b id="tEl">—</b></span><span>Осталось: <b id="tEta">—</b></span><span>Скорость: <b id="tSp">—</b></span></div>
   <div class="tiles">
    <div class="tile"><div class="v" id="kPages">0</div><div class="k">страниц каталога</div></div>
    <div class="tile"><div class="v" id="kLinks">0</div><div class="k">товаров найдено</div></div>
    <div class="tile"><div class="v" id="kDone">0</div><div class="k">товаров собрано</div></div>
    <div class="tile"><div class="v" id="kImg">0</div><div class="k">фото</div></div>
    <div class="tile e"><div class="v" id="kErr">0</div><div class="k">ошибок</div></div>
   </div>
   <div class="finish" id="fin"><h3 id="finH"></h3><p id="finP"></p><div class="dl" id="finDl"></div></div>
  </div>

  <div class="card">
   <div class="tabs"><button class="tab on" data-t="items">Товары<span class="n" id="nItems">0</span></button>
    <button class="tab" data-t="prof">Что найдено на странице</button><button class="tab" data-t="log">Журнал</button></div>
   <div class="pane on" id="p-items">
    <div class="tbar"><input type="text" id="q" placeholder="Поиск по товарам…"><span class="hint" id="qinfo"></span></div>
    <div class="tw"><table><thead><tr><th>#</th><th>Фото</th><th>Товар</th><th>Цена</th><th>Артикул</th><th>Наличие</th><th>Хар-ки</th></tr></thead><tbody id="rows"></tbody></table>
     <div class="empty" id="empty"><div class="ic">🛍️</div>Здесь появятся собранные товары</div></div>
   </div>
   <div class="pane" id="p-prof"><div class="tw"><table><thead><tr><th>Поле</th><th>Откуда взято</th><th>Пример</th></tr></thead><tbody id="ptab"></tbody></table>
    <div class="empty" id="pempty"><div class="ic">🔎</div>После анализа здесь будет видно, что программа нашла на странице товара</div></div></div>
   <div class="pane" id="p-log"><pre id="log"></pre></div>
  </div>
 </div>
</div>
<div class="toast" id="toast"></div>
<div class="modal" id="about" onclick="if(event.target===this)aboutClose()"><div class="mbox" role="dialog" aria-label="О программе">
 <button class="x" onclick="aboutClose()" title="Закрыть">×</button>
 <div class="mhead"><img src="/favicon.svg" alt=""><div><div class="t">Shop Parser</div><div class="v">Версия __VERSION__</div></div></div>
 <p>Сбор открытых данных с сайта или из интернет-магазина поставщика (продавца) с последующим размещением фотографий, цен, описаний и других характеристик товаров на собственных ресурсах.</p>
 <div class="kv"><div class="k">Разработчик</div><div class="v">ARTEZ WEB Custom</div>
  <div class="k">Лицензия</div><div class="v">MIT</div><div class="k">Версия</div><div class="v">__VERSION__</div></div>
 <div class="lic">MIT License

Copyright (c) 2026 ARTEZ WEB Custom

Permission is hereby granted, free of charge, to any person obtaining a copy of this software and associated documentation files (the "Software"), to deal in the Software without restriction, including without limitation the rights to use, copy, modify, merge, publish, distribute, sublicense, and/or sell copies of the Software, and to permit persons to whom the Software is furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM, OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE SOFTWARE.</div>
</div></div>
<script>
const F={name:"Название",price:"Цена",old_price:"Старая цена",currency:"Валюта",sku:"Артикул",brand:"Бренд",availability:"Наличие",category:"Категория",images:"Фото",description:"Описание",attributes:"Характеристики"};
const ALL=Object.keys(F);const SRC={jsonld:"разметка JSON-LD",microdata:"микроразметка",meta:"OpenGraph",heur:"структура страницы",css:"селектор"};
let jid=null,got=0,logN=0,timer=null,lastStatus=null,celebrated=false,lastLine='';
window.addEventListener('error',e=>{try{toast('Ошибка интерфейса: '+e.message);$('log').textContent+='[интерфейс] '+e.message+'\n'}catch(x){}});
window.addEventListener('unhandledrejection',e=>{try{toast('Нет связи с программой: '+(e.reason&&e.reason.message||e.reason))}catch(x){}});
const $=id=>document.getElementById(id);
function el(t,txt,cls){const e=document.createElement(t);if(txt!==undefined&&txt!==null)e.textContent=txt;if(cls)e.className=cls;return e}
function store(k,v){try{localStorage.setItem(k,JSON.stringify(v))}catch(e){}}
function load(k,d){try{const v=JSON.parse(localStorage.getItem(k));return v==null?d:v}catch(e){return d}}
function toast(t){const e=$('toast');e.textContent=t;e.style.display='block';clearTimeout(e._t);e._t=setTimeout(()=>e.style.display='none',3500)}
/* поля */
function sel(){return ALL.filter(f=>$('f_'+f).classList.contains('on'))}
function selInfo(){const n=sel().length;$('selinfo').textContent=n===ALL.length?'— все поля':n?'— выбрано '+n+' из '+ALL.length+' (нажмите, чтобы включить/выключить)':'— ничего не выбрано'}
function setOnly(l){ALL.forEach(f=>$('f_'+f).classList.toggle('on',l.includes(f)));store('fields',sel());selInfo()}
(function(){const box=$('flds');const cur=load('fields',ALL);ALL.forEach(f=>{const p=el('span',F[f],'pill'+(cur.includes(f)?' on':''));p.id='f_'+f;
 p.onclick=()=>{p.classList.toggle('on');store('fields',sel());selInfo()};box.append(p)});selInfo();
 ['cat','prod','pages','limit','delay'].forEach(id=>{const v=load('in_'+id,null);if(v!=null)$(id).value=v;$(id).addEventListener('change',()=>store('in_'+id,$(id).value))});
 $('dl').checked=load('in_dl',false);$('dl').onchange=()=>store('in_dl',$('dl').checked)})();
/* вкладки */
document.querySelectorAll('.tab').forEach(b=>b.onclick=()=>{document.querySelectorAll('.tab').forEach(x=>x.classList.toggle('on',x===b));
 document.querySelectorAll('.pane').forEach(p=>p.classList.toggle('on',p.id==='p-'+b.dataset.t))});
$('q').oninput=()=>{const q=$('q').value.toLowerCase();let n=0;document.querySelectorAll('#rows tr').forEach(tr=>{const s=!q||tr.dataset.s.includes(q);tr.style.display=s?'':'none';if(s)n++});
 $('qinfo').textContent=q?('найдено: '+n):''};
/* время */
function fmtT(s){if(s==null||!isFinite(s))return'—';s=Math.max(0,Math.round(s));const h=Math.floor(s/3600),m=Math.floor(s%3600/60),c=s%60;
 return h?h+' ч '+m+' мин':m?m+' мин '+c+' с':c+' с'}
function plural(n,a,b,c){n=Math.abs(n)%100;const n1=n%10;if(n>10&&n<20)return c;if(n1>1&&n1<5)return b;if(n1==1)return a;return c}
/* сервер */
setInterval(()=>fetch('/api/ping').catch(()=>{}),5000);fetch('/api/ping').catch(()=>{});
window.addEventListener('pagehide',()=>{try{navigator.sendBeacon('/api/bye')}catch(e){}});
window.addEventListener('beforeunload',e=>{if(lastStatus==='running'){e.preventDefault();e.returnValue='Идёт сбор. Закрыть программу? Собранное будет сохранено.'}});
async function api(u,o){const r=await fetch(u,o);return r.json()}
async function start(){
 const body={category:$('cat').value,product:$('prod').value.trim(),max_pages:+$('pages').value,limit:+$('limit').value,delay:+$('delay').value,
  link_regex:$('regex').value.trim(),pages_template:$('tpl').value.trim(),cookie:$('cookie').value.trim(),render:$('render').checked,download:$('dl').checked,fields:sel()};
 if(!body.category.trim()||!body.product){toast('Укажите ссылку на категорию и на товар');return}
 if(!body.fields.length){toast('Выберите хотя бы одно поле');return}
 const go=$('go');go.disabled=true;go.textContent='Запускаю…';
 let j;try{j=await api('/api/start',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)})}
 catch(e){go.disabled=false;go.textContent='Начать сбор';toast('Нет связи с программой. Перезапустите ShopParser.exe');return}
 if(j.error){go.disabled=false;go.textContent='Начать сбор';toast(j.error);return}
 attach(j.id,true);
}
function resetView(){got=0;logN=0;celebrated=false;$('rows').innerHTML='';$('log').textContent='';$('ptab').innerHTML='';$('empty').style.display='';$('pempty').style.display='';
 $('fin').className='finish';$('nItems').textContent='0';$('q').value='';$('qinfo').textContent=''}
function attach(id,fresh){jid=id;resetView();if(fresh)celebrated=false;clearTimeout(timer);poll()}
async function stopJob(){await fetch('/api/job/'+jid+'/stop',{method:'POST'});toast('Останавливаю… собранное будет сохранено')}
async function openFolder(){const j=await api('/api/open-folder'+(jid?'?job='+jid:''));if(j.path)toast('Папка: '+j.path)}
async function quitApp(){if(!confirm(lastStatus==='running'?'Идёт сбор. Остановить и закрыть программу? Собранное будет сохранено.':'Закрыть программу?'))return;
 lastStatus='quit';await fetch('/api/quit',{method:'POST'}).catch(()=>{});
 document.body.innerHTML='<div class="empty" style="padding-top:20vh"><div class="ic">👋</div>Программа закрыта. Это окно можно закрыть.</div>';setTimeout(()=>window.close(),600)}
function aboutOpen(){$('about').classList.add('show')}
function aboutClose(){$('about').classList.remove('show')}
document.addEventListener('keydown',e=>{if(e.key==='Escape')aboutClose()});
function imgOn(j){return !j.fields||!j.fields.length||j.fields.includes('images')}
function chime(){try{const c=new (window.AudioContext||window.webkitAudioContext)();[[660,0],[880,.16],[1175,.32]].forEach(([f,t])=>{const o=c.createOscillator(),g=c.createGain();
 o.type='sine';o.frequency.value=f;g.gain.setValueAtTime(0,c.currentTime+t);g.gain.linearRampToValueAtTime(.18,c.currentTime+t+.02);g.gain.exponentialRampToValueAtTime(.001,c.currentTime+t+.5);
 o.connect(g);g.connect(c.destination);o.start(c.currentTime+t);o.stop(c.currentTime+t+.55)})}catch(e){}}
function renderProfile(p){$('ptab').innerHTML='';$('pempty').style.display='none';
 for(const f of ALL){const c=(p.fields||{})[f]||{};const tr=el('tr');tr.append(el('td',F[f]));
  const s=el('td');if(c.source){const bd=el('span',SRC[c.source]||c.source,'badge');if(c.selector)bd.title=c.selector;s.append(bd)}else s.textContent='не найдено';tr.append(s);
  let ex=c.example;if(Array.isArray(ex))ex=ex.join('\n');else if(ex&&typeof ex==='object')ex=Object.entries(ex).map(([k,v])=>k+': '+v).join('\n');
  const td=el('td',ex==null||ex===''?'—':String(ex),'cat');td.style.whiteSpace='pre-wrap';tr.append(td);$('ptab').append(tr)}}
function addRow(r,n){$('empty').style.display='none';const tr=el('tr');
 tr.dataset.s=((r.name||'')+' '+(r.sku||'')+' '+(r.category||'')+' '+r.url).toLowerCase();
 tr.append(el('td',String(n),'cat'));const th=el('td');const d=el('div','','th');
 (r.images||[]).slice(0,3).forEach(u=>{const a=el('a');a.href=u;a.target='_blank';const i=el('img');i.src=u;i.loading='lazy';i.referrerPolicy='no-referrer';i.onerror=()=>i.style.opacity=.25;a.append(i);d.append(a)});
 if((r.images||[]).length>3)d.append(el('span','+'+(r.images.length-3),'cat'));th.append(d);tr.append(th);
 const nm=el('td','','nm');const a=el('a',r.name||decodeURI(r.url));a.href=r.url;a.target='_blank';nm.append(a);if(r.category)nm.append(el('div',r.category,'cat'));tr.append(nm);
 const pr=el('td','','price');if(r.price!=null){pr.append(document.createTextNode(Number(r.price).toLocaleString('ru-RU')+' '+(r.currency||'')))}
 if(r.old_price){pr.append(el('div',Number(r.old_price).toLocaleString('ru-RU'),'old'))}tr.append(pr);
 tr.append(el('td',r.sku||'','cat'),el('td',r.availability||'','cat'));const at=Object.keys(r.attributes||{}).length;tr.append(el('td',at?String(at):'','cat'));
 $('rows').append(tr)}
const TITLES={analyze:['Анализирую страницу товара','Ищу название, цену, фото и остальные поля'],links:['Ищу товары в каталоге','Прохожу страницы категории'],
 products:['Собираю товары','Открываю каждый товар и забираю данные'],done:['Готово',''],stopped:['Остановлено',''],error:['Ошибка','']};
async function poll(){
 let j;try{j=await api('/api/job/'+jid+'?from='+got+'&log='+logN)}catch(e){timer=setTimeout(poll,2000);return}
 if(j.error){return}
 j.log.forEach(l=>{$('log').textContent+=l+'\n';const t=l.replace(/^\d\d:\d\d:\d\d\s*/,'').trim();
  if(t&&!/^[-|]|^Поле\s+\|/.test(t)&&!/\|\s/.test(t))lastLine=t});logN+=j.log.length;if(j.log.length)$('log').scrollTop=1e9;
 if(j.profile&&!$('ptab').children.length)renderProfile(j.profile);
 j.records.forEach(r=>{got++;addRow(r,got)});$('nItems').textContent=got;
 const st=j.status,stage=st==='running'?j.stage:(st==='done'?'done':st);const S=j.stats||{};
 $('dot').className='dot '+(st==='running'?'run':st==='done'?'ok':st==='error'?'err':'stop');
 $('stitle').textContent=TITLES[stage]?TITLES[stage][0]:'…';$('ssub').textContent=st==='running'?(lastLine||TITLES[stage][1]).slice(0,160):(j.site||'');
 const order=['analyze','links','products','done'];const ai=order.indexOf(stage==='stopped'||stage==='error'?(j.stage||'products'):stage);
 document.querySelectorAll('.step').forEach((s,i)=>{s.className='step'+(i<ai||(st==='done')?' done':i===ai&&st==='running'?' act':'')});
 const bar=$('bar');let pct=null;
 if(st==='running'&&stage!=='products'){bar.className='bar ind';$('pct').textContent=stage==='analyze'?'…':S.links||0;$('pctsub').textContent=stage==='analyze'?'изучаю устройство сайта':plural(S.links||0,'товар найден','товара найдено','товаров найдено')+' · страниц: '+(S.pages||0)}
 else{const tot=S.total||0,pr=S.processed||0;pct=tot?Math.round(100*pr/tot):(st==='done'?100:0);bar.className='bar'+(st==='done'?' ok':'');bar.firstChild.style.width=pct+'%';
  $('pct').textContent=pct+'%';$('pctsub').textContent=pr+' из '+tot+' '+plural(tot,'товара','товаров','товаров')}
 $('tEl').textContent=fmtT(j.elapsed);
 if(st==='running'&&stage==='products'&&S.processed>0&&j.products_elapsed>0){const rate=S.processed/j.products_elapsed;$('tEta').textContent=fmtT(((S.total||0)-S.processed)/rate);
  $('tSp').textContent=(rate*60).toFixed(rate*60<10?1:0)+' тов/мин'}else if(st!=='running'){$('tEta').textContent=st==='done'?'0 с':'—'}
 $('kImg').parentNode.style.opacity=imgOn(j)?1:.45;$('kImg').nextElementSibling.textContent=imgOn(j)?'фото':'фото (не выбрано)';
 $('kPages').textContent=S.pages||0;$('kLinks').textContent=S.total||S.links||0;$('kDone').textContent=j.done;$('kImg').textContent=j.images;$('kErr').textContent=S.errors||0;
 const ctl=$('ctl');ctl.innerHTML='';if(st==='running'){const b=el('button','■ Стоп','stop');b.onclick=stopJob;ctl.append(b)}
 $('go').disabled=st==='running';$('go').textContent=st==='running'?'Идёт сбор…':'Начать сбор';
 $('gohint').textContent=st==='running'?'Чтобы начать новый сбор, нажмите «Стоп» вверху справа':'Для проверки поставьте «Товаров» = 5';
 document.title=st==='running'?(pct!=null?pct+'% · ':'')+'Shop Parser':(st==='done'?'✓ Готово · Shop Parser':'Shop Parser');
 if(st!=='running'){
  const fin=$('fin');fin.className='finish show'+(st==='error'?' bad':'');
  $('finH').textContent=st==='done'?'✓ Сбор завершён':st==='stopped'?'Сбор остановлен':'Не получилось';
  const fl=j.fields&&j.fields.length&&j.fields.length<ALL.length?(' Поля: '+j.fields.map(f=>F[f]).join(', ')+'.'):'';
  $('finP').textContent=st==='error'?(j.error||'Смотрите журнал'):'Собрано '+j.done+' '+plural(j.done,'товар','товара','товаров')+(imgOn(j)?', '+j.images+' фото':'')+' за '+fmtT(j.elapsed)+(S.errors?(' · ошибок: '+S.errors):'')+'.'+fl+' Файлы сохранены в папке результатов.';
  const d=$('finDl');d.innerHTML='';
  if(j.done>0){[['xlsx','Excel','pri'],['csv','CSV',''],['json','JSON','']].forEach(([f,t,c])=>{const a=el('a','⬇ '+t,'btn '+c);a.href='/api/job/'+jid+'/download/'+f;d.append(a)})}
  const o=el('button','📁 Открыть папку','btn');o.onclick=openFolder;d.append(o);
  if(j.profile){const p=el('a','Профиль сайта','btn');p.href='/api/job/'+jid+'/download/profile';d.append(p)}
  if(!celebrated&&lastStatus==='running'){celebrated=true;if(st==='done')chime()}
 }
 lastStatus=st;
 if(st==='running')timer=setTimeout(poll,1000);
}
api('/api/current').then(j=>{if(j.id){lastStatus=null;celebrated=true;attach(j.id,false)}}).catch(()=>{});
</script></body></html>""".replace("__VERSION__", VERSION)

RESULTS_DIR = os.path.abspath("results")


class Job:
    def __init__(self, params):
        self.id = uuid.uuid4().hex[:10]
        self.params = params
        self.log, self.records = [], []
        self.profile = None
        self.status = "running"
        self.error = None
        self.stop = False
        self.stats = {"stage": "analyze", "pages": 0, "links": 0, "total": 0, "processed": 0, "errors": 0}
        self.started, self.finished = time.time(), None
        self.dir = os.path.join(RESULTS_DIR, time.strftime("%Y-%m-%d_%H-%M-%S"))
        self.fields = None
        self._saved_at = 0
        self.abandoned = False

    def abandon(self, why):
        """Задача не реагирует на «Стоп» (завис сайт/браузер) — отпускаем её, интерфейс свободен."""
        if self.status != "running":
            return
        self.abandoned = True
        self.status = "stopped"
        self.finished = time.time()
        self.logf(why)
        if self.records:
            self.save()

    @property
    def stage(self):
        return self.stats.get("stage", "analyze")

    def logf(self, msg):
        self.log.append(time.strftime("%H:%M:%S ") + str(msg))

    def save(self):
        os.makedirs(self.dir, exist_ok=True)
        for fmt in ("xlsx", "csv", "json"):
            try:
                save_results(list(self.records), os.path.join(self.dir, f"товары.{fmt}"), fields=self.fields)
            except Exception as e:
                self.logf(f"  ! не удалось сохранить {fmt}: {e}")
        self._saved_at = len(self.records)

    def run(self):
        p = self.params
        fetcher = Fetcher(delay=p.get("delay", 1), render=p.get("render"), cookies=p.get("cookie") or None)
        try:
            cats = [c.strip() for c in p["category"].splitlines() if c.strip()]
            profile, samples = learn_profile(fetcher, cats[0], p["product"], self.logf)
            profile["category_urls"] = cats
            if p.get("link_regex"):
                profile["link_regex"] = p["link_regex"]
            if p.get("pages_template"):
                profile["pages_template"] = p["pages_template"]
            self.profile = profile
            self.dir = os.path.join(RESULTS_DIR, f"{safe_name(profile['site'], 40)}_{time.strftime('%Y-%m-%d_%H-%M')}")
            os.makedirs(self.dir, exist_ok=True)
            for line in report_text(profile, samples).splitlines():
                self.logf(line)
            with open(os.path.join(self.dir, "profile.json"), "w", encoding="utf-8") as f:
                json.dump(profile, f, ensure_ascii=False, indent=2)
            self.fields = norm_fields(p.get("fields"))
            if self.fields:
                self.logf("Собираю поля: " + ", ".join(FIELD_TITLES[f] for f in self.fields))
            want_imgs = not self.fields or "images" in self.fields
            imgs = os.path.join(self.dir, "фото") if (p.get("download") and want_imgs) else None

            def on_rec(rec, i, n):
                self.records.append(rec)
                if len(self.records) - self._saved_at >= 25:
                    self.save()

            run_profile(profile, fetcher, int(p.get("max_pages") or 50), int(p.get("limit") or 0), self.logf,
                        on_rec, lambda: self.stop, imgs, self.stats)
            if self.abandoned:
                return
            self.save()
            self.logf(f"Сохранено: {self.dir}")
            self.status = "stopped" if self.stop else "done"
        except BaseException as e:
            if self.abandoned:
                return
            self.error = str(e) or repr(e)
            self.logf(f"ОШИБКА: {self.error}")
            if self.records:
                self.save()
            self.status = "error"
        finally:
            if not self.abandoned:
                self.finished = time.time()
            try:
                fetcher.close()
            except Exception:
                pass

    def info(self, frm=0, lg=0):
        now = self.finished or time.time()
        t_prod = self.stats.get("t_products")
        return dict(status=self.status, stage=self.stage, error=self.error, log=self.log[lg:],
                    records=[filter_record(r, self.fields) for r in self.records[frm:]],
                    done=len(self.records), images=sum(len(r.get("images") or []) for r in self.records),
                    stats={k: v for k, v in self.stats.items() if k != "t_products"},
                    elapsed=now - self.started, products_elapsed=(now - t_prod) if t_prod else 0,
                    profile=self.profile, site=(self.profile or {}).get("site"), dir=self.dir,
                    fields=self.fields or norm_fields(self.params.get("fields")))


def open_folder(path):
    os.makedirs(path, exist_ok=True)
    try:
        if os.name == "nt":
            os.startfile(path)  # noqa
        elif sys.platform == "darwin":
            import subprocess
            subprocess.Popen(["open", path])
        else:
            import subprocess
            subprocess.Popen(["xdg-open", path])
    except Exception:
        pass


def open_app_window(url):
    """Открываем интерфейс отдельным окном (Edge/Chrome в режиме приложения), иначе — в браузере."""
    import subprocess
    import shutil
    exes = []
    if os.name == "nt":
        for env in ("PROGRAMFILES(X86)", "PROGRAMFILES", "LOCALAPPDATA"):
            base = os.environ.get(env)
            if base:
                exes.append(os.path.join(base, "Microsoft", "Edge", "Application", "msedge.exe"))
        for env in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA"):
            base = os.environ.get(env)
            if base:
                exes.append(os.path.join(base, "Google", "Chrome", "Application", "chrome.exe"))
    else:
        exes = [shutil.which(x) for x in ("google-chrome", "chromium", "chromium-browser", "microsoft-edge")]
    profile_dir = os.path.join(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"), "ShopParser", "window")
    for exe in exes:
        if exe and os.path.exists(exe):
            try:
                cmd = [exe, f"--app={url}", "--window-size=1380,920", f"--user-data-dir={profile_dir}",
                       "--no-first-run", "--no-default-browser-check", "--disable-features=Translate"]
                if os.name == "nt":
                    try:
                        return subprocess.Popen(cmd, close_fds=True, creationflags=0x01000000)  # CREATE_BREAKAWAY_FROM_JOB
                    except OSError:
                        pass
                return subprocess.Popen(cmd, close_fds=True)
            except Exception:
                pass
    import webbrowser
    webbrowser.open(url)
    return None


def kill_children_on_exit():
    """Windows: всё, что программа запускает (служебный браузер, node), завершается вместе с ней."""
    if os.name != "nt":
        return
    try:
        import ctypes
        from ctypes import wintypes
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)

        class IO_COUNTERS(ctypes.Structure):
            _fields_ = [(n, ctypes.c_ulonglong) for n in ("a", "b", "c", "d", "e", "f")]

        class BASIC(ctypes.Structure):
            _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                        ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                        ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                        ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD), ("SchedulingClass", wintypes.DWORD)]

        class EXT(ctypes.Structure):
            _fields_ = [("Basic", BASIC), ("Io", IO_COUNTERS), ("ProcessMemoryLimit", ctypes.c_size_t),
                        ("JobMemoryLimit", ctypes.c_size_t), ("PeakProcessMemoryUsed", ctypes.c_size_t),
                        ("PeakJobMemoryUsed", ctypes.c_size_t)]

        k32.CreateJobObjectW.restype = wintypes.HANDLE
        k32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
        k32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
        k32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
        k32.GetCurrentProcess.restype = wintypes.HANDLE
        job = k32.CreateJobObjectW(None, None)
        if not job:
            return
        info = EXT()
        info.Basic.LimitFlags = 0x2000 | 0x800  # KILL_ON_JOB_CLOSE | BREAKAWAY_OK
        if k32.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info)):
            k32.AssignProcessToJobObject(job, k32.GetCurrentProcess())
        globals()["_JOB_HANDLE"] = job  # держим открытым до выхода
    except Exception:
        pass


def _our_server(port):
    import urllib.request
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(f"http://127.0.0.1:{port}/api/ping", timeout=1.5) as r:
            return json.loads(r.read().decode()).get("app") == "shopparser"
    except Exception:
        return False


def run_web(host="127.0.0.1", port=8000, open_browser=True, app_mode=False):
    try:
        from flask import Flask, request, jsonify, send_file, Response
    except ImportError:
        print("Для веб-интерфейса установите Flask: pip install flask")
        sys.exit(1)
    import socket

    # уже запущено? — просто показываем окно
    if _our_server(port):
        if open_browser:
            open_app_window(f"http://{host}:{port}/")
        return
    for p in range(port, port + 20):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind((host, p))
                port = p
                break
            except OSError:
                if _our_server(p):
                    if open_browser:
                        open_app_window(f"http://{host}:{p}/")
                    return
    app = Flask(__name__)
    jobs = {}
    state = {"current": None, "ping": None, "bye": None, "win": None, "win_t": 0}

    def running():
        return [j for j in jobs.values() if j.status == "running"]

    def shutdown(reason=""):
        print(f"Выход: {reason}")
        for j in running():
            j.stop = True
        t0 = time.time()
        while running() and time.time() - t0 < 6:
            time.sleep(0.3)
        for j in jobs.values():
            if j.records and j._saved_at != len(j.records):
                try:
                    j.save()
                except Exception:
                    pass
        w = state.get("win")
        if w is not None and w.poll() is None:
            try:
                w.terminate()
            except Exception:
                pass
        os._exit(0)

    @app.get("/")
    def index():
        return Response(WEB_PAGE, mimetype="text/html")

    @app.get("/favicon.svg")
    @app.get("/favicon.ico")
    def favicon():
        return Response(APP_ICON_SVG, mimetype="image/svg+xml")

    @app.get("/api/ping")
    def ping():
        state["ping"] = time.time()
        return jsonify(app="shopparser", version=VERSION)

    @app.post("/api/bye")
    def bye():
        state["bye"] = time.time()  # окно закрывается (или перезагружается — тогда сразу придёт ping)
        return ("", 204)

    @app.post("/api/start")
    def start():
        p = request.get_json(force=True)
        if running():
            return jsonify(error="Уже идёт сбор. Дождитесь окончания или нажмите «Стоп».")
        cats = [c.strip() for c in (p.get("category") or "").splitlines() if c.strip()]
        if not cats or not all(c.startswith("http") for c in cats) or not (p.get("product") or "").startswith("http"):
            return jsonify(error="Ссылки должны начинаться с http:// или https://")
        job = Job(p)
        jobs[job.id] = job
        state["current"] = job.id
        threading.Thread(target=job.run, daemon=True).start()
        return jsonify(id=job.id)

    @app.get("/api/current")
    def current():
        return jsonify(id=state["current"])

    @app.get("/api/job/<jid>")
    def status(jid):
        job = jobs.get(jid)
        if not job:
            return jsonify(error="нет задачи"), 404
        return jsonify(job.info(int(request.args.get("from", 0)), int(request.args.get("log", 0))))

    @app.post("/api/job/<jid>/stop")
    def stop(jid):
        job = jobs.get(jid)
        if job and job.status == "running":
            job.stop = True
            job.logf("Останавливаю…")

            def force():
                time.sleep(8)
                job.abandon("Задача не ответила на «Стоп» — остановлена принудительно. Можно начинать новый сбор.")
            threading.Thread(target=force, daemon=True).start()
        return jsonify(ok=True)

    @app.get("/api/job/<jid>/download/<fmt>")
    def download(jid, fmt):
        job = jobs.get(jid)
        if not job:
            return "нет задачи", 404
        os.makedirs(job.dir, exist_ok=True)
        site = safe_name((job.profile or {}).get("site") or "result")
        if fmt == "profile":
            path = os.path.join(job.dir, "profile.json")
            with open(path, "w", encoding="utf-8") as f:
                json.dump(job.profile or {}, f, ensure_ascii=False, indent=2)
            name = f"{site}_profile.json"
        elif fmt in ("xlsx", "csv", "json"):
            path = save_results(list(job.records), os.path.join(job.dir, f"товары.{fmt}"), fields=job.fields)
            name = f"{site}_товары.{fmt}"
        else:
            return "формат?", 400
        return send_file(os.path.abspath(path), as_attachment=True, download_name=name)

    @app.get("/api/open-folder")
    def openf():
        job = jobs.get(request.args.get("job") or "")
        path = job.dir if job and os.path.isdir(job.dir) else RESULTS_DIR
        open_folder(path)
        return jsonify(path=path)

    @app.post("/api/quit")
    def quit_():
        threading.Thread(target=lambda: (time.sleep(0.4), shutdown("quit")), daemon=True).start()
        return jsonify(ok=True)

    if app_mode:
        def monitor():
            while True:
                time.sleep(1)
                now = time.time()
                w = state["win"]
                if w is not None and w.poll() is not None:
                    if now - state["win_t"] < 8:
                        state["win"] = None  # окно передано уже открытому браузеру — следим по сигналам страницы
                    else:
                        shutdown("окно закрыто")
                if state["bye"] and (state["ping"] or 0) < state["bye"] and now - state["bye"] > 6:
                    shutdown("окно закрыто")
                if state["ping"] and now - state["ping"] > 150 and not running():
                    shutdown("окно давно не отвечает")
        threading.Thread(target=monitor, daemon=True).start()

    url = f"http://{host}:{port}/"
    print(f"Shop Parser {VERSION}: {url}  (остановить — Ctrl+C)")
    if open_browser:
        def show():
            if app_mode:
                state["win_t"] = time.time()
                state["win"] = open_app_window(url)
            else:
                __import__("webbrowser").open(url)
        threading.Timer(0.8, show).start()
    import logging
    logging.getLogger("werkzeug").setLevel(logging.WARNING)
    app.run(host=host, port=port, debug=False, threaded=True)


# ----------------------------------------------------------------------------
# Командная строка
# ----------------------------------------------------------------------------
def _fix_streams():
    """В оконном режиме (pythonw) нет консоли — пишем вывод в файл журнала."""
    if sys.stdout is None or sys.stderr is None:
        try:
            os.makedirs("results", exist_ok=True)
            f = open(os.path.join("results", "app.log"), "a", encoding="utf-8", buffering=1)
        except Exception:
            f = open(os.devnull, "w")
        sys.stdout = sys.stdout or f
        sys.stderr = sys.stderr or f


def main(argv=None):
    _fix_streams()
    ap = argparse.ArgumentParser(description="Универсальный парсер товаров (по примеру товара и категории)")
    sub = ap.add_subparsers(dest="cmd")

    def common(p):
        p.add_argument("--delay", type=float, default=1.0, help="пауза между запросами, сек (по умолч. 1)")
        p.add_argument("--render", action="store_true", help="рендерить JS через Playwright")
        p.add_argument("--cookie", help="строка Cookie для сайта")
        p.add_argument("--proxy", help="прокси, напр. http://user:pass@host:port")

    def output(p):
        p.add_argument("-o", "--out", default="result.xlsx", help="файл результата: .xlsx / .csv / .json")
        p.add_argument("--max-pages", type=int, default=50, help="максимум страниц категории")
        p.add_argument("--limit", type=int, default=0, help="максимум товаров (0 = все)")
        p.add_argument("--images-sep", default=", ", help="разделитель ссылок на фото (по умолч. ', ')")
        p.add_argument("--csv-delimiter", default=",", help="разделитель колонок CSV (для Excel можно ';')")
        p.add_argument("--download-images", metavar="DIR", help="скачать фото в папку")
        p.add_argument("--fields", help="какие поля выгружать, через запятую: name,price,old_price,currency,sku,"
                                         "brand,availability,category,images,description,attributes (по умолч. все)")
        p.add_argument("--link-pattern", help="regex для ссылок на товары (вместо авто)")
        p.add_argument("--pages-template", help="шаблон страниц, напр. 'https://site/cat?page={n}'")

    a = sub.add_parser("analyze", help="изучить сайт и сохранить профиль")
    a.add_argument("category"); a.add_argument("product")
    a.add_argument("-p", "--profile", default="profile.json")
    common(a)

    r = sub.add_parser("run", help="собрать товары по профилю")
    r.add_argument("-p", "--profile", default="profile.json")
    r.add_argument("--category", action="append", help="другая категория (можно несколько раз)")
    common(r); output(r)

    pa = sub.add_parser("parse", help="analyze + run за один раз")
    pa.add_argument("category"); pa.add_argument("product")
    pa.add_argument("-p", "--profile", default=None, help="куда сохранить профиль")
    common(pa); output(pa)

    pr = sub.add_parser("product", help="разобрать один товар и вывести JSON")
    pr.add_argument("url"); pr.add_argument("-p", "--profile")
    common(pr)

    w = sub.add_parser("web", help="веб-интерфейс")
    w.add_argument("--host", default="127.0.0.1"); w.add_argument("--port", type=int, default=8000)
    w.add_argument("--no-browser", action="store_true")

    args = ap.parse_args(argv)
    if args.cmd is None:  # двойной клик по программе — режим приложения (своё окно)
        kill_children_on_exit()
        return run_web(open_browser=True, app_mode=True)
    if args.cmd == "web":
        return run_web(args.host, args.port, not args.no_browser)

    fetcher = Fetcher(delay=args.delay, render=args.render, cookies=args.cookie, proxy=args.proxy)
    try:
        if args.cmd == "product":
            prof = json.load(open(args.profile, encoding="utf-8")) if args.profile else None
            final, soup = fetcher.soup(args.url)
            print(json.dumps(extract_product(soup, final, prof), ensure_ascii=False, indent=2))
            return

        if args.cmd in ("analyze", "parse"):
            profile, samples = learn_profile(fetcher, args.category, args.product)
            print(report_text(profile, samples))
            ppath = args.profile or f"profile_{safe_name(profile['site'])}.json"
            with open(ppath, "w", encoding="utf-8") as f:
                json.dump(profile, f, ensure_ascii=False, indent=2)
            print(f"\nПрофиль сохранён: {ppath}")
            if args.cmd == "analyze":
                return
        else:
            profile = json.load(open(args.profile, encoding="utf-8"))
            if profile.get("render"):
                fetcher.render = True
            if args.category:
                profile["category_urls"] = args.category

        if args.link_pattern:
            profile["link_regex"] = args.link_pattern
        if args.pages_template:
            profile["pages_template"] = args.pages_template
        records = []
        try:
            run_profile(profile, fetcher, args.max_pages, args.limit,
                        on_record=lambda rec, i, n: records.append(rec), images_dir=args.download_images)
        except KeyboardInterrupt:
            print("\nПрервано — сохраняю то, что успели собрать.")
        save_results(records, args.out, images_sep=args.images_sep, delimiter=args.csv_delimiter, fields=args.fields)
        print(f"\nГотово: {len(records)} товаров -> {os.path.abspath(args.out)}")
    finally:
        fetcher.close()


if __name__ == "__main__":
    main()
