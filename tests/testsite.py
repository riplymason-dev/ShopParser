"""Два тестовых "магазина" на локальном сервере."""
import json, sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

N = 23  # товаров в категории


def head(title):
    return f"""<html><head><meta charset="utf-8"><title>{title} | Shop</title>
<meta property="og:title" content="{title} | Shop"></head><body>
<header class="site-header"><nav class="menu"><a href="/">Главная</a></nav></header>"""


# ------------- Сайт A: OpenCart-подобный, JSON-LD, query-ссылки -------------
def a_product(pid):
    name = f"Смартфон Model {pid} 128GB"
    ld = {"@context": "https://schema.org", "@type": "Product", "name": name, "sku": f"SM-{pid}",
          "brand": {"@type": "Brand", "name": "Acme"}, "image": f"/image/catalog/p{pid}_main.jpg",
          "description": f"Отличный смартфон {pid}.",
          "offers": {"@type": "Offer", "price": f"{9000 + pid}.00", "priceCurrency": "UAH",
                     "availability": "https://schema.org/InStock"}}
    bc = {"@context": "https://schema.org", "@type": "BreadcrumbList", "itemListElement": [
        {"@type": "ListItem", "position": 1, "name": "Главная", "item": "/"},
        {"@type": "ListItem", "position": 2, "name": "Телефоны", "item": "/c"},
        {"@type": "ListItem", "position": 3, "name": name}]}
    thumbs = "".join(
        f'<li><a class="thumbnail" href="/image/cache/catalog/p{pid}_{i}-1000x1000.jpg">'
        f'<img src="/image/cache/catalog/p{pid}_{i}-74x74.jpg" width="74" height="74"></a></li>' for i in range(1, 5))
    return head(name) + f"""
<script type="application/ld+json">{json.dumps(ld, ensure_ascii=False)}</script>
<script type="application/ld+json">{json.dumps(bc, ensure_ascii=False)}</script>
<ul class="breadcrumb"><li><a href="/">Главная</a></li><li><a href="/c">Телефоны</a></li><li>{name}</li></ul>
<div class="row"><div class="col-sm-8"><ul class="thumbnails">
<li><a class="thumbnail" href="/image/cache/catalog/p{pid}_main-1000x1000.jpg"><img src="/image/cache/catalog/p{pid}_main-500x500.jpg"></a></li>
{thumbs}</ul>
<ul class="nav nav-tabs"><li><a href="#tab-description">Описание</a></li></ul>
<div class="tab-content"><div class="tab-pane active" id="tab-description"><p>Полное <b>описание</b> смартфона {pid}. Большой экран, мощная батарея и отличная камера для любых задач.</p><ul><li>Экран 6.1"</li></ul></div>
<div class="tab-pane" id="tab-specification"><table class="table table-bordered"><tbody>
<tr><td>Диагональ</td><td>6.1"</td></tr><tr><td>Память</td><td>128 ГБ</td></tr><tr><td>Цвет</td><td>Черный</td></tr></tbody></table></div></div>
</div><div class="col-sm-4"><h1>{name}</h1><ul class="list-unstyled"><li>Производитель: Acme</li><li>Код товара: SM-{pid}</li><li>Наличие: Есть в наличии</li></ul>
<ul class="list-unstyled"><li><span style="text-decoration: line-through;" class="price-old">{9500 + pid} грн</span></li><li><h2 class="price-new">{9000 + pid} грн</h2></li></ul></div></div>
<h3>Рекомендуемые</h3><div class="related-products">
<div class="product-thumb"><a href="/index.php?route=product/product&product_id=900"><img src="/image/cache/catalog/rel-200x200.jpg"></a><p class="price">100 грн</p></div></div>
<footer>(c)</footer></body></html>"""


def a_category(page):
    per = 10
    ids = list(range(1, N + 1))[(page - 1) * per: page * per]
    cards = "".join(
        f'<div class="product-layout col-lg-4"><div class="product-thumb"><div class="image"><a href="/index.php?route=product/product&amp;path=20&amp;product_id={i}">'
        f'<img src="/image/cache/catalog/p{i}_main-228x228.jpg"></a></div><h4><a href="/index.php?route=product/product&amp;path=20&amp;product_id={i}">Model {i}</a></h4>'
        f'<p class="price">{9000 + i} грн</p></div></div>' for i in ids)
    pages = (N + per - 1) // per
    pag = "".join(f'<li class="active"><span>{p}</span></li>' if p == page else
                  f'<li><a href="/index.php?route=product/category&amp;path=20&amp;page={p}">{p}</a></li>' for p in range(1, pages + 1))
    if page < pages:
        pag += f'<li><a href="/index.php?route=product/category&amp;path=20&amp;page={page + 1}">&gt;</a></li>'
    side = '<aside id="column-left"><div class="bestseller"><a href="/index.php?route=product/product&product_id=777">Хит</a></div></aside>'
    return head("Телефоны") + side + f'<div id="content"><h1>Телефоны</h1><div class="row">{cards}</div><ul class="pagination">{pag}</ul></div></body></html>'


# ------------- Сайт B: без разметки, .html-ссылки, ленивые фото -------------
def b_product(slug):
    i = int(slug.split("-")[-1])
    name = f"Пылесос Turbo X{i}"
    gal = "".join(f'<div class="swiper-slide"><a data-fancybox="g" href="/upload/big/x{i}_{k}.webp">'
                  f'<img class="lazy" src="/img/blank.gif" data-src="/upload/medium/x{i}_{k}.webp" alt=""></a></div>' for k in range(1, 4))
    return f"""<html><head><meta charset="windows-1251"><title>{name}</title></head><body>
<div class="top-line"><a href="/"><img src="/img/logo.png"></a></div>
<div class="crumbs"><a href="/">Главная</a> / <a href="/catalog/vacuum/">Пылесосы</a> / <span>{name}</span></div>
<div class="card-product"><div class="card-product__media"><div class="swiper main-swiper"><div class="swiper-wrapper">{gal}</div></div></div>
<div class="card-product__info"><h1 class="card-product__title">{name}</h1>
<div class="card-product__code">Артикул: TX-{i}00</div>
<div class="card-product__stock">Есть в наличии</div>
<div class="card-product__prices"><span class="pr-new">{1000 + i * 10} 999 грн</span> <span class="pr-old">{2000 + i * 10} 999 грн</span></div>
<button>Купить</button></div></div>
<div class="tabs"><div class="tab-body" data-tab="1"><div class="product-description"><h2>О товаре</h2><p>Мощный пылесос X{i} с циклонным фильтром. Подходит для ковров и твердых полов, тихая работа.</p></div></div>
<div class="tab-body" data-tab="2"><div class="chars"><div class="chars__row"><span class="chars__name">Мощность</span><span class="chars__val">2000 Вт</span></div>
<div class="chars__row"><span class="chars__name">Бренд</span><span class="chars__val">Turbo</span></div>
<div class="chars__row"><span class="chars__name">Объём пылесборника</span><span class="chars__val">3 л</span></div></div></div></div>
<section class="similar"><h3>Похожие</h3><div class="item"><a href="/catalog/vacuum/turbo-x-99.html"><img src="/upload/medium/x99_1.webp"></a><span class="pr-new">5 000 грн</span></div></section>
</body></html>""".encode("cp1251")


def b_category(page):
    per = 9
    ids = list(range(1, N + 1))[(page - 1) * per: page * per]
    cards = "".join(f'<div class="catalog-item"><a class="catalog-item__link" href="/catalog/vacuum/turbo-x-{i}.html?from=cat#top">'
                    f'<img data-src="/upload/medium/x{i}_1.webp"></a><a href="/catalog/vacuum/turbo-x-{i}.html">Turbo X{i}</a></div>' for i in ids)
    pages = (N + per - 1) // per
    nav = ""
    if page < pages:
        nav = f'<div class="paging"><a class="paging__btn" href="/catalog/vacuum/page-{page + 1}/">Следующая</a></div>'
    sub = '<div class="subcats"><a href="/catalog/vacuum/robots/">Роботы</a><a href="/catalog/vacuum/vertical/">Вертикальные</a></div>'
    return f'<html><head><meta charset="windows-1251"></head><body>{sub}<div class="catalog-grid">{cards}</div>{nav}</body></html>'.encode("cp1251")


# ------------- Сайт C: Next.js, товары только в JSON, ?page=N без ссылок -------------
def c_category(page):
    per = 12
    ids = list(range(1, N + 1))[(page - 1) * per: page * per]
    items = [{"name": f"Кресло {i}", "href": f"/product/kreslo-model-{i}?productId=guid-{i}&configurationId=cfg-{i}"} for i in ids]
    data = json.dumps({"props": {"pageProps": {"items": items}}}).replace("/", "\\/")
    nav = '<div class="Nav-sc-1 abc"><a href="/product-category/sofas">Диваны</a><a href="/product-category/chairs">Стулья</a><a href="/product-category/tables">Столы</a><a href="/product-category/beds">Кровати</a></div>'
    return f'<html><body>{nav}<div id="__next"><div class="PageProductCategory__Wrapper-sc-ss0f3n-0 gLlXdb">Загрузка...</div></div><script id="__NEXT_DATA__" type="application/json">{data}</script></body></html>'


def c_product(slug):
    i = int(slug.split("-")[-1])
    imgs = [f"https://cdn.example/media/{i}_{k}--origin.webp" for k in range(1, 5)]
    ld = {"@context": "https://schema.org", "@type": "Product", "name": f"Кресло поворотное М{i}", "sku": f"guid-{i}",
          "brand": "SK", "image": imgs, "description": "Комфортная модель с поворотным механизмом.",
          "offers": {"@type": "Offer", "price": 70000 + i, "priceCurrency": "RUB"}}
    var = "".join(f'<div class="embla__slide"><img src="https://cdn.example/media/var{i}_{k}--origin.webp"></div>' for k in range(1, 8))
    return f"""<html><body><script type="application/ld+json">{json.dumps(ld, ensure_ascii=False)}</script>
<h1 class="GeneralInfoBlocksc__OrderSubtitleArea-sc-psca8v-5 hlMnvd">Кресло поворотное М{i}</h1>
<div class="GeneralInfoBlocksc__ActualPrice-sc-psca8v-14 khstxR">{70000 + i} ₽</div>
<div class="ShippingInfoBlocksc__StockInformation-sc-11erxs5-8 hMcDFr"><a href="/where">Где посмотреть</a></div>
<div class="ChangeConfigurationBlocksc__VariationTable-sc-l8brpc-2 ebDayj"><div class="embla"><div class="embla__viewport"><div class="embla__container">{var}</div></div></div></div>
<div class="ProductCharacteristicsListsc__ContentWrapper-sc-1n25qa0-2 RVQuZ"><div class="r"><span>Коллекция</span><span>М</span></div><div class="r"><span>Механизм</span><span>Вращающийся</span></div><div class="r"><span>Цвет</span><span>Серый</span></div></div>
</body></html>"""


# ------------- Сайт D: каталог логотипов (svg/png, общий og:image) -------------
BRANDS = [f"brand{i}" for i in range(1, 15)]
def d_head():
    return '<html><head><meta property="og:image" content="https://cdn.wvl/og-home.png"><meta name="twitter:image" content="https://cdn.wvl/og-home.png"></head><body><div class="top"><a href="/"><img src="/img/logo.svg" alt="site"></a></div>'
def d_category():
    cards = "".join(f'<a class="logo" href="/ru/logo/{b}"><img src="https://cdn.wvl/logos/{b}-9.svg" alt="{b}"></a>' for b in BRANDS)
    return d_head() + f'<h1>Логотипы</h1><div class="logos">{cards}</div></body></html>'
def d_product(b):
    others = "".join(f'<a class="logo" href="/ru/logo/{o}"><img src="https://cdn.wvl/logos/{o}-9.svg"></a>' for o in BRANDS[:6] if o != b)
    return d_head() + f"""<div class="content"><h1>{b} логотип</h1>
<div class="logo-preview"><img class="larger" src="https://cdn.wvl/logos/{b}-9.svg" alt="{b} logo"></div>
<p>Логотип {b} в векторном формате SVG. Скачать бесплатно, формат svg и png.</p>
<div class="downloads"><a class="button" href="/download/{b}-9.svg">Скачать SVG</a><a class="button" href="/download/{b}-9.png">Скачать PNG</a></div>
<h2>Похожие логотипы</h2><div class="logos">{others}</div></div></body></html>"""


def e_category():
    cards = "".join(f'<div class="item"><a href="/ru/logo/{b}">{b}</a><div class="pic"><img src="https://cdn.wvl/logos/{b}-9.svg"></div></div>' for b in BRANDS)
    return '<html><head><meta property="og:image" content="https://cdn.wvl/og-cat.png"></head><body><h1>Логотипы</h1><div class="grid">' + cards + '</div></body></html>'
def e_product(b):
    return d_head() + f'<div id="app"><h1>{b} логотип</h1><div id="logo-root"></div><p>Описание {b}</p></div></body></html>'


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        u = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        body, ctype = None, "text/html"
        port = self.server.server_address[1]
        if port == 8801:
            if q.get("route") == "product/product":
                body = a_product(int(q["product_id"])).encode()
                ctype = "text/html; charset=utf-8"
            elif q.get("route") == "product/category":
                body = a_category(int(q.get("page", 1))).encode()
                ctype = "text/html; charset=utf-8"
        elif port == 8804:
            if u.path == "/ru/brands":
                body = d_category().encode(); ctype = "text/html; charset=utf-8"
            elif u.path.startswith("/ru/logo/"):
                body = d_product(u.path.rsplit("/", 1)[-1]).encode(); ctype = "text/html; charset=utf-8"
        elif port == 8805:
            if u.path == "/ru/brands":
                body = e_category().encode(); ctype = "text/html; charset=utf-8"
            elif u.path.startswith("/ru/logo/"):
                body = e_product(u.path.rsplit("/", 1)[-1]).encode(); ctype = "text/html; charset=utf-8"
        elif port == 8803:
            if u.path == "/product-category/armchairs":
                pg = int(q.get("page", 1))
                body = c_category(pg).encode() if pg <= 2 else c_category(99).encode()
                ctype = "text/html; charset=utf-8"
            elif u.path.startswith("/product/"):
                body = c_product(u.path.rsplit("/", 1)[-1]).encode()
                ctype = "text/html; charset=utf-8"
        else:
            p = u.path
            if p.startswith("/catalog/vacuum/turbo-x-"):
                body = b_product(p.rsplit("/", 1)[-1].replace(".html", ""))
            elif p == "/catalog/vacuum/":
                body = b_category(1)
            elif p.startswith("/catalog/vacuum/page-"):
                body = b_category(int(p.strip("/").split("-")[-1]))
        if body is None:
            if u.path.endswith((".jpg", ".webp")):
                self.send_response(200); self.send_header("Content-Type", "image/jpeg"); self.end_headers()
                self.wfile.write(b"\xff\xd8fakejpeg"); return
            self.send_response(404); self.end_headers(); return
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.end_headers()
        self.wfile.write(body)


if __name__ == "__main__":
    import threading
    for port in (8801, 8802, 8803, 8804, 8805):
        s = ThreadingHTTPServer(("127.0.0.1", port), H)
        threading.Thread(target=s.serve_forever, daemon=True).start()
    import time
    while True:
        time.sleep(3600)
