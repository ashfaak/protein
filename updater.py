"""
Whey Protein Price & Product Updater for South African Retailers
Supports: Clicks, Dis-Chem, Takealot, Amazon.co.za, Nutritech Direct, My Wellness
Updates raw JSON files, SQLite database (data/proteins.db), JSON export (data/proteins.json),
and embedded JS payload (data/products_data.js).
"""

import os
import re
import time
import json
import argparse
import requests
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from bs4 import BeautifulSoup

# Import parsing & normalization routines
from core.normalizers import is_valid_protein_powder
from process_master import (
    clean_brand, parse_weight_g, determine_type, determine_flavor,
    determine_nutrition, run_consolidation, find_data_file
)


def get_raw_data_path(filename):
    found = find_data_file(filename)
    if found:
        return found
    raw_dir = os.path.join('data', 'raw')
    os.makedirs(raw_dir, exist_ok=True)
    return os.path.join(raw_dir, filename)


HEADERS = {
    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36',
    'Accept-Language': 'en-US,en;q=0.9',
}


def _today_iso():
    return datetime.now().strftime('%Y-%m-%d')


def _parse_rand_price(text):
    if not text:
        return None
    cleaned = text.replace('\xa0', ' ').replace('\u202f', ' ')
    m = re.search(r'R\s*([0-9][0-9\s,]*(?:\.[0-9]{1,2})?)', cleaned)
    if not m:
        return None
    num = m.group(1).replace(' ', '').replace(',', '')
    try:
        val = float(num)
        return val if val > 0 else None
    except ValueError:
        return None


def _extract_clicks_pid(url_or_id):
    if not url_or_id:
        return None
    s = str(url_or_id)
    if s.isdigit():
        return s
    m = re.search(r'/p/(\d+)', s)
    return m.group(1) if m else None


def _parse_clicks_promo_text(promo_text, price_zar):
    """Parse Clicks PDP promo description into bulk_deal and 3-for-2 flags."""
    if not promo_text:
        return None, False

    clean_text = re.sub(r'\s+', ' ', promo_text).strip()
    low = clean_text.lower()

    # Check bundle: "Buy 2 Clicks Purified Protein 1kg for R608, save R152..."
    m_bundle = re.search(r'\bbuy\s+(\d+)\b.*?\bfor\s+R\s*([0-9,]+(?:\.[0-9]{2})?)', clean_text, re.I)
    if m_bundle and price_zar and price_zar > 0:
        buy_qty = int(m_bundle.group(1))
        bundle_price = float(m_bundle.group(2).replace(',', ''))
        if buy_qty >= 2 and bundle_price > 0 and bundle_price < price_zar * buy_qty:
            unit_price = round(bundle_price / buy_qty, 2)
            savings = round((price_zar * buy_qty) - bundle_price, 2)
            savings_pct = round((savings / (price_zar * buy_qty)) * 100, 1)
            bp_label = f"{bundle_price:.0f}" if bundle_price == int(bundle_price) else f"{bundle_price:.2f}"
            return {
                'eligible': True,
                'type': 'bundle',
                'label': f'{buy_qty} for R{bp_label}',
                'tag': f'Buy {buy_qty} for R{bp_label}',
                'buy_qty': buy_qty,
                'bundle_price_zar': round(bundle_price, 2),
                'unit_price_zar': unit_price,
                'savings_zar': savings,
                'savings_pct': savings_pct,
                'description': clean_text
            }, False

    # Check 3 for 2: "Buy any 3 GNC Products, cheapest 1 FREE..."
    is_3_for_2 = (
        '3 for 2' in low or '3for2' in low or
        'cheapest 1 free' in low or 'cheapest free' in low or
        ('buy any 3' in low and 'free' in low)
    )
    if is_3_for_2 and price_zar and price_zar > 0:
        return None, True

    return None, False


def _fetch_clicks_pdp(item_info):
    """Fetch a single Clicks PDP for exact live price, stock status, and promo text."""
    pid, url = item_info
    result = {
        'pid': pid,
        'ok': False,
        'price': None,
        'original_price': None,
        'in_stock': None,
        'promo_text': None,
        'bulk_deal': None,
        'is_3_for_2': False,
    }
    if not url:
        return result
    try:
        r = requests.get(url, headers=HEADERS, timeout=12)
        if r.status_code == 404:
            result['ok'] = True
            result['in_stock'] = False
            return result
        if r.status_code != 200:
            return result

        soup = BeautifulSoup(r.text, 'html.parser')
        result['ok'] = True

        # Price
        price_el = soup.select_one('.price.typo-h2, .pdp-price .price, .price')
        if price_el:
            result['price'] = _parse_rand_price(price_el.get_text(' ', strip=True))

        was_el = soup.select_one('.wasPrice, .was-price, .old-price, del')
        if was_el:
            wp = _parse_rand_price(was_el.get_text(' ', strip=True))
            if wp and result['price'] and wp > result['price']:
                result['original_price'] = wp

        # Stock status
        page_text = soup.get_text(' ', strip=True).lower()
        out_btn = soup.select_one('.out-of-stock, .outOfStock, [data-stock="outOfStock"]')
        if out_btn or ('out of stock' in page_text and 'add to basket' not in page_text):
            result['in_stock'] = False
        else:
            result['in_stock'] = True

        # Promo text
        promo_texts = []
        for a in soup.select('a.offerDesc.red, .promotionLabel a.offerDesc, .offerDesc.red'):
            txt = re.sub(r'\s+', ' ', a.get_text(' ', strip=True)).strip()
            if txt and txt.lower() not in ('on promo', 'view promo') and txt not in promo_texts:
                promo_texts.append(txt)
        if promo_texts:
            combined = ' | '.join(promo_texts)
            result['promo_text'] = combined
            bulk_deal, is_3_for_2 = _parse_clicks_promo_text(combined, result['price'])
            result['bulk_deal'] = bulk_deal
            result['is_3_for_2'] = is_3_for_2

        # Fallback: check 3for2 sticker image on PDP
        if not result['is_3_for_2']:
            for img in soup.select('.promotionsSticker img.promo, img.promo'):
                src = (img.get('src') or '').lower()
                if '3for2' in src:
                    result['is_3_for_2'] = True
                    break
    except Exception:
        pass
    return result


def update_clicks():
    print("[Clicks] Updating latest whey protein prices & specials...")
    queries = [
        'whey', 'whey protein', 'protein powder', 'usn whey', 'nutritech whey',
        'biogen whey', 'npl whey', 'gnc whey', 'purified protein', 'gloot whey',
        'plant protein', 'vegan protein', 'whey isolate'
    ]

    discovered = {}
    for q in queries:
        for page in (0, 1):
            url = f"https://clicks.co.za/search?text={q.replace(' ', '+')}" + (f"&page={page}" if page > 0 else "")
            try:
                r = requests.get(url, headers=HEADERS, timeout=12)
                if r.status_code != 200:
                    continue
                soup = BeautifulSoup(r.text, 'html.parser')
                cards = soup.select('div.productBlock')
                if not cards:
                    break
                new_in_page = 0
                for card in cards:
                    link = card.find('a', href=re.compile(r'/[^/]+/p/\d+'))
                    if not link:
                        continue
                    href = link['href']
                    full_url = f"https://clicks.co.za{href}" if not href.startswith('http') else href
                    pid = _extract_clicks_pid(full_url)
                    if not pid:
                        continue

                    title = link.get_text(strip=True)
                    if not title or len(title) < 5 or 'see more' in title.lower():
                        img = card.find('img', alt=True)
                        if img and len(img['alt'].strip()) > 5 and img['alt'].strip().lower() != 'clicks promo':
                            title = img['alt'].strip()
                        else:
                            for a2 in card.find_all('a', href=re.compile(r'/p/\d+')):
                                t2 = a2.get_text(strip=True)
                                if t2 and len(t2) > 5 and 'see more' not in t2.lower():
                                    title = t2
                                    break
                    if not title or len(title) < 5:
                        continue

                    price_el = card.select_one('.price')
                    price = _parse_rand_price(price_el.get_text(' ', strip=True)) if price_el else None

                    was_el = card.select_one('.wasPrice, .was-price, .old-price, del')
                    orig_price = _parse_rand_price(was_el.get_text(' ', strip=True)) if was_el else None
                    if orig_price and price and orig_price <= price:
                        orig_price = None

                    card_html = str(card).lower()
                    card_text = re.sub(r'\s+', ' ', card.get_text(' ', strip=True)).lower()
                    promo_imgs = [(img.get('src') or '').lower() for img in card.select('img.promo')]
                    is_3_for_2 = any('3for2' in s for s in promo_imgs) or '3for2' in card_html or '3 for 2' in card_text
                    has_promo = (
                        is_3_for_2 or bool(promo_imgs) or 'on promo' in card_text or
                        'bulk offer' in card_text or 'clubcard' in card_text
                    )

                    brand_extracted = None
                    if 'clicks.co.za/' in full_url and '_' in full_url:
                        slug_brand = full_url.split('clicks.co.za/')[1].split('_')[0].strip()
                        brand_extracted = clean_brand(slug_brand, title, full_url)

                    if any(w in title.lower() for w in ['whey', 'protein', 'isolate', 'casein']):
                        if pid not in discovered:
                            new_in_page += 1
                            discovered[pid] = {
                                'product_id': pid,
                                'title': title,
                                'brand': brand_extracted,
                                'price': price,
                                'original_price': orig_price,
                                'url': full_url,
                                'retailer': 'Clicks',
                                'clicks_3_for_2_eligible': is_3_for_2,
                                'has_promo': has_promo,
                            }
                        else:
                            if price and not discovered[pid].get('price'):
                                discovered[pid]['price'] = price
                            if orig_price and not discovered[pid].get('original_price'):
                                discovered[pid]['original_price'] = orig_price
                            if is_3_for_2:
                                discovered[pid]['clicks_3_for_2_eligible'] = True
                            if has_promo:
                                discovered[pid]['has_promo'] = True
                if new_in_page == 0 and page > 0:
                    break
            except Exception as e:
                print(f"  [Clicks] Error querying '{q}' (page {page}): {e}")

    # Load existing clicks_verified.json (preserve top-level structure)
    cv_path = get_raw_data_path("clicks_verified.json")
    cv_root = None
    cv_items = []
    if os.path.exists(cv_path):
        with open(cv_path, "r", encoding="utf-8") as f:
            cv_root = json.load(f)
            cv_items = cv_root.get('products', []) if isinstance(cv_root, dict) else list(cv_root)

    by_pid = {}
    for item in cv_items:
        pid = _extract_clicks_pid(item.get('product_id')) or _extract_clicks_pid(item.get('url'))
        if pid:
            by_pid[pid] = item

    # Determine which items need a PDP fetch
    pdp_targets = {}
    for pid, disc in discovered.items():
        if pid in by_pid:
            item = by_pid[pid]
            if disc.get('price') is not None:
                item['price_zar'] = round(float(disc['price']), 2)
                item['discounted_price_zar'] = round(float(disc['price']) * 0.87, 2)
                item['price_verified_at'] = _today_iso()
            if disc.get('original_price') is not None:
                item['original_price_zar'] = round(float(disc['original_price']), 2)
            elif disc.get('price') is not None:
                item['original_price_zar'] = round(float(disc['price']), 2)
            had_promo = bool(item.get('bulk_deal') or item.get('clicks_3_for_2_eligible') or item.get('promo_text'))
            item['clicks_3_for_2_eligible'] = bool(disc.get('clicks_3_for_2_eligible'))
            if disc.get('has_promo') or had_promo:
                pdp_targets[pid] = item.get('url') or disc.get('url')
            else:
                item.pop('bulk_deal', None)
                item.pop('promo_text', None)
        else:
            if not is_valid_protein_powder(disc['title'], disc.get('url')):
                continue
            price_val = disc.get('price')
            if not price_val or price_val < 50:
                continue
            slug = disc['url'].split('/')[-3] if '/p/' in disc['url'] else re.sub(r'[^a-z0-9]+', '-', disc['title'].lower())[:30]
            new_item = {
                'id': f"clicks_{slug}",
                'product_id': pid,
                'retailer': 'Clicks',
                'brand': disc.get('brand') or clean_brand(None, disc['title'], disc['url']),
                'raw_brand': disc.get('brand'),
                'title': disc['title'],
                'container_size_g': parse_weight_g(disc['title']),
                'price_zar': round(float(price_val), 2),
                'original_price_zar': round(float(disc.get('original_price') or price_val), 2),
                'clicks_staff_discount_eligible': True,
                'clicks_3_for_2_eligible': bool(disc.get('clicks_3_for_2_eligible')),
                'discounted_price_zar': round(float(price_val) * 0.87, 2),
                'url': disc['url'],
                'slug': slug,
                'in_stock': True,
                'price_verified_at': _today_iso(),
            }
            by_pid[pid] = new_item
            cv_items.append(new_item)
            if disc.get('has_promo'):
                pdp_targets[pid] = disc['url']

    # Existing verified items not returned by search: fetch their PDPs so prices/stock don't go stale
    for pid, item in by_pid.items():
        if pid not in discovered and item.get('url'):
            pdp_targets[pid] = item['url']

    pdp_checked = 0
    if pdp_targets:
        print(f"  [Clicks] Fetching {len(pdp_targets)} PDPs for live prices, stock & promo details...")
        with ThreadPoolExecutor(max_workers=6) as ex:
            futures = {ex.submit(_fetch_clicks_pdp, (pid, url)): pid for pid, url in pdp_targets.items()}
            for fut in as_completed(futures):
                res = fut.result()
                if not res.get('ok'):
                    continue
                pdp_checked += 1
                item = by_pid[res['pid']]
                if res.get('price') is not None:
                    item['price_zar'] = round(float(res['price']), 2)
                    item['discounted_price_zar'] = round(float(res['price']) * 0.87, 2)
                if res.get('original_price') is not None:
                    item['original_price_zar'] = round(float(res['original_price']), 2)
                elif res.get('price') is not None:
                    item['original_price_zar'] = round(float(res['price']), 2)
                if res.get('in_stock') is not None:
                    item['in_stock'] = bool(res['in_stock'])
                item['price_verified_at'] = _today_iso()

                # Update or clear promo fields based on live PDP
                if res.get('promo_text'):
                    item['promo_text'] = res['promo_text']
                else:
                    item.pop('promo_text', None)

                if res.get('bulk_deal'):
                    item['bulk_deal'] = res['bulk_deal']
                else:
                    item.pop('bulk_deal', None)

                item['clicks_3_for_2_eligible'] = bool(res.get('is_3_for_2'))

    # Save clicks_verified.json preserving top-level structure
    if cv_root is not None:
        if isinstance(cv_root, dict):
            cv_root['products'] = cv_items
            cv_root['total_protein_products'] = len(cv_items)
            save_obj = cv_root
        else:
            save_obj = cv_items
        with open(cv_path, "w", encoding="utf-8") as f:
            json.dump(save_obj, f, indent=2)

    # Save clicks_all_whey.json as well
    all_whey_out = []
    for pid, disc in discovered.items():
        merged = dict(disc)
        merged.pop('has_promo', None)
        if pid in by_pid:
            it = by_pid[pid]
            merged['price'] = it.get('price_zar', merged.get('price'))
            merged['original_price'] = it.get('original_price_zar', merged.get('original_price'))
            merged['clicks_3_for_2_eligible'] = bool(it.get('clicks_3_for_2_eligible'))
            merged['in_stock'] = it.get('in_stock', True)
            if it.get('promo_text'):
                merged['promo_text'] = it['promo_text']
            if it.get('bulk_deal'):
                merged['bulk_deal'] = it['bulk_deal']
        all_whey_out.append(merged)

    if all_whey_out:
        with open(get_raw_data_path("clicks_all_whey.json"), "w", encoding="utf-8") as f:
            json.dump(all_whey_out, f, indent=2)

    print(f"  [Clicks] Discovered {len(discovered)} search items, checked {pdp_checked} PDPs, saved {len(cv_items)} verified items.")
    return len(cv_items)


def update_dischem():
    print("[Dis-Chem] Updating latest catalog via Klevu Search API...")
    url = "https://eucs7.ksearchnet.com/cs/v2/search"
    queries = ["whey protein", "plant protein", "vegan protein", "casein protein", "collagen protein", "bone broth"]
    limit = 60
    by_key = {}

    for term in queries:
        offset = 0
        while True:
            payload = {
                "context": {"apiKeys": ["klevu-15264750100467933"]},
                "recordQueries": [{
                    "id": "searchQueryResult",
                    "typeOfRequest": "SEARCH",
                    "settings": {
                        "query": {"term": term},
                        "limit": limit,
                        "offset": offset
                    }
                }]
            }
            try:
                r = None
                for attempt in range(3):
                    try:
                        r = requests.post(url, json=payload, headers=HEADERS, timeout=15)
                        break
                    except requests.RequestException:
                        if attempt == 2:
                            raise
                        time.sleep(1.0 * (attempt + 1))
                if r.status_code != 200:
                    print(f"  [Dis-Chem] HTTP {r.status_code} for '{term}' (offset {offset})")
                    break
                data = r.json()
                records = data["queryResults"][0].get("records", [])
                if not records:
                    break
                for rec in records:
                    price = float(rec.get('salePrice') or rec.get('price') or 0)
                    orig_price = float(rec.get('price') or price or 0)
                    if orig_price < price:
                        orig_price = price
                    sku = rec.get('sku') or rec.get('url') or rec.get('name')
                    if not sku:
                        continue
                    by_key[sku] = {
                        'name': rec.get('name'),
                        'brand': rec.get('product_brand') or rec.get('brand'),
                        'price': price,
                        'original_price': orig_price,
                        'better_rewards_promo': orig_price > price + 0.01,
                        'url': rec.get('url'),
                        'sku': rec.get('sku'),
                        'image': rec.get('imageUrl') or rec.get('image'),
                        'weight': rec.get('weight'),
                        'in_stock': rec.get('inStock') == 'yes',
                        'price_verified_at': _today_iso()
                    }
                offset += limit
                if offset >= 240:
                    break
            except Exception as e:
                print(f"  [Dis-Chem] Error querying '{term}': {e}")
                break

    all_dischem = list(by_key.values())
    br_count = sum(1 for x in all_dischem if x.get('better_rewards_promo'))
    print(f"  [Dis-Chem] Found {len(all_dischem)} unique active products ({br_count} with Better Rewards pricing).")
    if all_dischem:
        with open(get_raw_data_path("dischem_all_whey.json"), "w", encoding="utf-8") as f:
            json.dump(all_dischem, f, indent=2)
    return len(all_dischem)


def _fetch_takealot_item(item):
    plid = item.get('product_id')
    if not plid:
        return False
    try:
        url = f"https://api.takealot.com/rest/v-1-11-0/product-details/PLID{plid}?platform=desktop"
        r = None
        for attempt in range(3):
            try:
                r = requests.get(
                    url,
                    headers={'Referer': 'https://www.takealot.com/', 'User-Agent': HEADERS['User-Agent']},
                    timeout=12
                )
                if r.status_code == 200:
                    break
                if r.status_code in (429, 502, 503, 504) and attempt < 2:
                    time.sleep(1.0 * (attempt + 1))
                    continue
                break
            except requests.RequestException:
                if attempt == 2:
                    raise
                time.sleep(1.0 * (attempt + 1))
        if not r or r.status_code != 200:
            return False
        data = r.json()
        bb_items = data.get('buybox', {}).get('items', [])
        if not bb_items:
            item['in_stock'] = False
            item.pop('subscriber_price_zar', None)
            item.pop('promo_text', None)
            return True

        bb = bb_items[0]
        price = bb.get('price')
        if price is not None:
            price_f = float(price)
            item['price_zar'] = price_f
            listing_price = bb.get('listing_price')
            if listing_price is not None and float(listing_price) > price_f:
                item['original_price_zar'] = float(listing_price)
            else:
                item['original_price_zar'] = price_f

        stock_status = str((bb.get('stock_availability') or {}).get('status') or '').lower()
        is_cart = bb.get('is_add_to_cart_available', True)
        item['in_stock'] = bool(is_cart) and ('out of stock' not in stock_status) and ('unavailable' not in stock_status)

        # Parse subscriber / TakealotMORE promotions
        sub_price = None
        promo_summary = None
        for group in (data.get('promotions') or {}).get('items', []):
            for offer in group.get('offers', []):
                price_obj = offer.get('price') or {}
                saving_obj = offer.get('saving') or {}
                price_vals = price_obj.get('values') or []
                saving_vals = saving_obj.get('values') or []
                brand_vals = (offer.get('branding') or {}).get('values') or []
                brand_label = 'TakealotMORE'
                for bv in brand_vals:
                    if bv.get('alt_text'):
                        brand_label = bv['alt_text']
                        break
                p_str = price_vals[0].get('value', '') if price_vals else ''
                s_str = saving_vals[0].get('value', '') if saving_vals else ''
                parsed_sub = _parse_rand_price(p_str)
                if parsed_sub:
                    sub_price = parsed_sub
                    promo_summary = f"{brand_label}: R{parsed_sub:.0f}" + (f" ({s_str})" if s_str else "")
                    break
            if sub_price is not None:
                break

        if sub_price is not None:
            item['subscriber_price_zar'] = sub_price
            item['promo_text'] = promo_summary
        else:
            item.pop('subscriber_price_zar', None)
            item.pop('promo_text', None)
        item['price_verified_at'] = _today_iso()
        return True
    except Exception:
        return False


def update_takealot_prices():
    print("[Takealot] Checking all known PLID prices, stock & promotions...")
    t_file = get_raw_data_path("takealot_all_whey.json")
    if not os.path.exists(t_file):
        return 0
    with open(t_file, "r", encoding="utf-8") as f:
        items = json.load(f)

    updated = 0
    with ThreadPoolExecutor(max_workers=3) as ex:
        futures = [ex.submit(_fetch_takealot_item, item) for item in items]
        for fut in as_completed(futures):
            if fut.result():
                updated += 1

    with open(t_file, "w", encoding="utf-8") as f:
        json.dump(items, f, indent=2)
    promo_count = sum(1 for x in items if x.get('subscriber_price_zar'))
    sale_count = sum(1 for x in items if (x.get('original_price_zar') or 0) > (x.get('price_zar') or 0))
    print(f"  [Takealot] Checked {updated}/{len(items)} PLIDs ({sale_count} on sale, {promo_count} with TakealotMORE).")
    return updated


def update_amazon():
    print("[Amazon ZA] Checking latest verified listings & coupons...")
    print("  [Amazon ZA] Note: Using verified snapshot (amazon_verified.json) due to Amazon bot protection.")
    a_file = get_raw_data_path("amazon_verified.json")
    if os.path.exists(a_file):
        with open(a_file, "r", encoding="utf-8") as f:
            items = json.load(f)
        print(f"  [Amazon ZA] Loaded {len(items)} verified products with multi-size pricing and promo code tracking.")
        return len(items)
    return 0


def _norm_url(url):
    return (url or '').strip().lower().rstrip('/')


def _scrape_nutritech_catalog(seed_urls=None):
    if seed_urls is None:
        seed_urls = [
            "https://www.nutritechfit.com/product-category/supplements/proteins/",
            "https://www.nutritechfit.com/product-category/supplements/proteins/whey-protein/",
            "https://www.nutritechfit.com/product-category/supplements/proteins/vegan-protein/",
        ]
    visited = set()
    to_visit = list(seed_urls)
    scraped = {}

    while to_visit:
        cat_url = to_visit.pop(0)
        norm_cat = _norm_url(cat_url)
        if norm_cat in visited:
            continue
        visited.add(norm_cat)
        try:
            r = requests.get(cat_url, headers=HEADERS, timeout=15)
            if r.status_code != 200:
                print(f"  [Nutritech Direct] HTTP {r.status_code} for {cat_url}")
                continue
            soup = BeautifulSoup(r.text, 'html.parser')
            items = soup.select('ul.products li.product')
            for item in items:
                link = item.find('a', href=re.compile(r'/shop/'))
                if not link:
                    continue
                href_norm = _norm_url(link['href'])
                price_el = item.select_one('.price')
                if not price_el:
                    continue
                ins_el = price_el.find('ins')
                del_el = price_el.find('del')
                if ins_el and del_el:
                    cur_price = _parse_rand_price(ins_el.get_text(' ', strip=True))
                    reg_price = _parse_rand_price(del_el.get_text(' ', strip=True)) or cur_price
                else:
                    cur_price = _parse_rand_price(price_el.get_text(' ', strip=True))
                    reg_price = cur_price
                if cur_price:
                    scraped[href_norm] = (cur_price, reg_price if reg_price and reg_price >= cur_price else cur_price)

            for next_a in soup.select('a.next.page-numbers, nav.woocommerce-pagination a.next'):
                next_href = next_a.get('href')
                if next_href and _norm_url(next_href) not in visited:
                    to_visit.append(next_href)
        except Exception as e:
            print(f"  [Nutritech Direct] Error fetching {cat_url}: {e}")

    return scraped


def _fetch_nutritech_pdp_price(url):
    try:
        r = requests.get(url, headers=HEADERS, timeout=15)
        if r.status_code != 200:
            return None
        soup = BeautifulSoup(r.text, 'html.parser')
        price_el = soup.select_one('.summary .price, p.price, .price')
        if not price_el:
            return None
        ins_el = price_el.find('ins')
        del_el = price_el.find('del')
        if ins_el and del_el:
            cur_price = _parse_rand_price(ins_el.get_text(' ', strip=True))
            reg_price = _parse_rand_price(del_el.get_text(' ', strip=True)) or cur_price
        else:
            cur_price = _parse_rand_price(price_el.get_text(' ', strip=True))
            reg_price = cur_price
        if cur_price:
            return (cur_price, reg_price if reg_price and reg_price >= cur_price else cur_price)
    except Exception:
        pass
    return None


def update_nutritech():
    print("[Nutritech Direct] Checking live direct-to-consumer prices on nutritechfit.com...")
    nt_file = get_raw_data_path("nutritech_products.json")
    if not os.path.exists(nt_file):
        print("  [Nutritech Direct] nutritech_products.json not found.")
        return 0, {}

    with open(nt_file, "r", encoding="utf-8") as f:
        nt_list = json.load(f)
    existing = {_norm_url(p.get('url')): p for p in nt_list}

    scraped = _scrape_nutritech_catalog()
    today = _today_iso()

    updated_count = 0
    for norm_url, (cur_price, reg_price) in scraped.items():
        if norm_url in existing:
            existing[norm_url]['price_zar'] = round(cur_price, 2)
            existing[norm_url]['original_price_zar'] = round(reg_price, 2)
            existing[norm_url]['price_verified_at'] = today
            updated_count += 1

    with open(nt_file, "w", encoding="utf-8") as f:
        json.dump(nt_list, f, indent=2, ensure_ascii=False)
    print(f"  [Nutritech Direct] Scraped {len(scraped)} catalog items; updated {updated_count}/{len(nt_list)} products.")
    return updated_count, scraped


def update_mywellness():
    print("[My Wellness] Checking live Shopify JSON prices on my-wellness.co.za...")
    mw_file = get_raw_data_path("mywellness_products.json")
    if not os.path.exists(mw_file):
        print("  [My Wellness] mywellness_products.json not found.")
        return 0

    primary_url = "https://www.my-wellness.co.za/collections/protein/products.json?limit=250"
    promo_url = "https://www.my-wellness.co.za/collections/current-promos/products.json?limit=250"
    live_variants = {}
    promo_variant_ids = set()

    try:
        r = requests.get(primary_url, headers=HEADERS, timeout=12)
        if r.status_code == 429:
            retry_after = r.headers.get('Retry-After', '').strip()
            if retry_after.isdigit() and int(retry_after) <= 5:
                time.sleep(int(retry_after))
                r = requests.get(primary_url, headers=HEADERS, timeout=12)
            if r.status_code == 429:
                print(f"  [My Wellness] HTTP 429 rate-limited by Shopify (Retry-After={retry_after or 'n/a'}); keeping existing snapshot.")
                return 0
        if r.status_code != 200:
            print(f"  [My Wellness] Warning: HTTP {r.status_code} on {primary_url}. Keeping existing snapshot.")
            return 0

        for p in r.json().get('products', []):
            for v in p.get('variants', []):
                vid = v.get('id')
                if vid is not None:
                    live_variants[str(vid)] = v

        # Optional promo collection check (only after primary succeeded, with polite delay)
        time.sleep(2.5)
        try:
            rp = requests.get(promo_url, headers=HEADERS, timeout=12)
            if rp.status_code == 200:
                for p in rp.json().get('products', []):
                    for v in p.get('variants', []):
                        vid = v.get('id')
                        if vid is not None:
                            promo_variant_ids.add(str(vid))
        except Exception:
            pass
    except Exception as e:
        print(f"  [My Wellness] Warning: Error fetching {primary_url}: {e}")
        return 0

    if not live_variants:
        print("  [My Wellness] No live Shopify data fetched; existing mywellness_products.json preserved.")
        return 0

    with open(mw_file, "r", encoding="utf-8") as f:
        mw_data = json.load(f)

    today = _today_iso()
    products = mw_data.get('products', []) if isinstance(mw_data, dict) else mw_data
    updated_variants = 0
    for prod in products:
        for v in prod.get('variants', []):
            vid = str(v.get('variant_id'))
            if vid in live_variants:
                lv = live_variants[vid]
                if lv.get('price') is not None:
                    v['price_zar'] = float(lv['price'])
                cap = lv.get('compare_at_price')
                if cap is not None and str(cap).strip() != '' and float(cap) > float(v['price_zar']):
                    v['compare_at_price_zar'] = float(cap)
                else:
                    v['compare_at_price_zar'] = None
                if 'available' in lv:
                    v['available'] = bool(lv['available'])
                v['on_promo'] = vid in promo_variant_ids
                v['price_verified_at'] = today
                updated_variants += 1

    with open(mw_file, "w", encoding="utf-8") as f:
        json.dump(mw_data, f, indent=2, ensure_ascii=False)
    print(f"  [My Wellness] Updated {updated_variants} variants from {len(live_variants)} live Shopify variants ({len(promo_variant_ids)} on promo).")
    return updated_variants


def _klevu_search_dischem(term, limit=20):
    url = "https://eucs7.ksearchnet.com/cs/v2/search"
    payload = {
        "context": {"apiKeys": ["klevu-15264750100467933"]},
        "recordQueries": [{
            "id": "searchQueryResult",
            "typeOfRequest": "SEARCH",
            "settings": {"query": {"term": term}, "limit": limit, "offset": 0}
        }]
    }
    try:
        for attempt in range(2):
            try:
                r = requests.post(url, json=payload, headers=HEADERS, timeout=15)
                if r.status_code == 200:
                    return r.json()["queryResults"][0].get("records", [])
                break
            except requests.RequestException:
                if attempt == 1:
                    raise
                time.sleep(0.8)
    except Exception:
        pass
    return []


def update_alternatives(nutritech_scraped=None):
    print("[Alternatives] Refreshing live prices in other_proteins_scraped.json...")
    alt_file = get_raw_data_path("other_proteins_scraped.json")
    if not os.path.exists(alt_file):
        print("  [Alternatives] other_proteins_scraped.json not found.")
        return 0

    with open(alt_file, "r", encoding="utf-8") as f:
        alt_items = json.load(f)

    # Build Dis-Chem normalized URL lookup from fresh Klevu cache
    dischem_lookup = {}
    d_file = get_raw_data_path("dischem_all_whey.json")
    if os.path.exists(d_file):
        with open(d_file, "r", encoding="utf-8") as f:
            for rec in json.load(f):
                u = _norm_url(rec.get('url'))
                if u:
                    dischem_lookup[u] = rec

    # Reuse Nutritech catalog scrape or fetch fresh if needed
    has_nt = any('nutritechfit.com' in (x.get('url') or '').lower() for x in alt_items)
    nt_lookup = dict(nutritech_scraped) if nutritech_scraped else (_scrape_nutritech_catalog() if has_nt else {})

    today = _today_iso()
    counts = {'dischem': 0, 'takealot': 0, 'clicks': 0, 'nutritech': 0, 'snapshot': 0}

    for item in alt_items:
        url = item.get('url') or ''
        url_low = url.lower()
        norm_u = _norm_url(url)

        if 'dischem.co.za' in url_low:
            rec = dischem_lookup.get(norm_u)
            if not rec:
                # Single targeted Klevu search fallback matching exact URL
                name_q = re.sub(r'\([^)]*\)', '', item.get('name') or item.get('title') or '').strip()
                for cand in _klevu_search_dischem(name_q, limit=15):
                    if _norm_url(cand.get('url')) == norm_u:
                        p_val = float(cand.get('salePrice') or cand.get('price') or 0)
                        o_val = float(cand.get('price') or p_val or 0)
                        rec = {
                            'price': p_val,
                            'original_price': max(o_val, p_val),
                            'better_rewards_promo': o_val > p_val + 0.01,
                            'in_stock': cand.get('inStock') == 'yes',
                        }
                        break
            if rec and rec.get('price'):
                price_f = float(rec['price'])
                orig_f = max(float(rec.get('original_price') or price_f), price_f)
                item['price_zar'] = round(price_f, 2)
                item['original_price_zar'] = round(orig_f, 2)
                item['better_rewards_promo'] = bool(rec.get('better_rewards_promo', orig_f > price_f + 0.01))
                item['in_stock'] = bool(rec.get('in_stock', True))
                item['price_verified_at'] = today
                counts['dischem'] += 1
            else:
                item.setdefault('price_verified_at', '2026-11-08')
                counts['snapshot'] += 1

        elif 'takealot.com' in url_low:
            m_plid = re.search(r'PLID(\d+)', url, re.I)
            if m_plid:
                tmp = {'product_id': m_plid.group(1)}
                if _fetch_takealot_item(tmp) and tmp.get('price_zar'):
                    item['price_zar'] = round(float(tmp['price_zar']), 2)
                    item['original_price_zar'] = round(float(tmp.get('original_price_zar') or tmp['price_zar']), 2)
                    item['in_stock'] = bool(tmp.get('in_stock', True))
                    if tmp.get('subscriber_price_zar') is not None:
                        item['subscriber_price_zar'] = tmp['subscriber_price_zar']
                        item['promo_text'] = tmp.get('promo_text')
                    else:
                        item.pop('subscriber_price_zar', None)
                        item.pop('promo_text', None)
                    item['price_verified_at'] = today
                    counts['takealot'] += 1
                    continue
            item.setdefault('price_verified_at', '2026-11-08')
            counts['snapshot'] += 1

        elif 'clicks.co.za' in url_low:
            pid = _extract_clicks_pid(url)
            if pid:
                res = _fetch_clicks_pdp((pid, url))
                if res.get('ok'):
                    if res.get('price') is not None:
                        item['price_zar'] = round(float(res['price']), 2)
                    if res.get('original_price') is not None:
                        item['original_price_zar'] = round(float(res['original_price']), 2)
                    elif res.get('price') is not None:
                        item['original_price_zar'] = round(float(res['price']), 2)
                    if res.get('in_stock') is not None:
                        item['in_stock'] = bool(res['in_stock'])
                    if res.get('promo_text'):
                        item['promo_text'] = res['promo_text']
                    else:
                        item.pop('promo_text', None)
                    if res.get('bulk_deal'):
                        item['bulk_deal'] = res['bulk_deal']
                    else:
                        item.pop('bulk_deal', None)
                    item['clicks_3_for_2_eligible'] = bool(res.get('is_3_for_2'))
                    item['price_verified_at'] = today
                    counts['clicks'] += 1
                    continue
            item.setdefault('price_verified_at', '2026-11-08')
            counts['snapshot'] += 1

        elif 'nutritechfit.com' in url_low:
            hit = nt_lookup.get(norm_u)
            if not hit:
                hit = _fetch_nutritech_pdp_price(url)
            if hit:
                cur_price, reg_price = hit
                item['price_zar'] = round(cur_price, 2)
                item['original_price_zar'] = round(reg_price, 2)
                item['price_verified_at'] = today
                counts['nutritech'] += 1
            else:
                item.setdefault('price_verified_at', '2026-11-08')
                counts['snapshot'] += 1

        else:
            item.setdefault('price_verified_at', '2026-11-08')
            counts['snapshot'] += 1

    with open(alt_file, "w", encoding="utf-8") as f:
        json.dump(alt_items, f, indent=2, ensure_ascii=False)
    print(f"  [Alternatives] Updated: Dis-Chem={counts['dischem']}, Takealot={counts['takealot']}, Clicks={counts['clicks']}, Nutritech={counts['nutritech']} | Kept snapshot={counts['snapshot']}.")
    return sum(v for k, v in counts.items() if k != 'snapshot')


def main():
    parser = argparse.ArgumentParser(description="Update Whey Protein Database Prices & Products")
    parser.add_argument(
        "--retailer",
        choices=['all', 'clicks', 'dischem', 'takealot', 'amazon', 'nutritech', 'mywellness', 'alternatives'],
        default='all',
        help="Specific retailer to update"
    )
    parser.add_argument("--find-new", action='store_true', help="Search for newly listed products")
    args = parser.parse_args()

    print(f"=== Starting Whey Protein Database Update ({datetime.now().strftime('%Y-%m-%d %H:%M:%S')}) ===")

    nt_scraped = None
    if args.retailer in ['all', 'clicks']:
        update_clicks()
    if args.retailer in ['all', 'dischem']:
        update_dischem()
    if args.retailer in ['all', 'takealot']:
        update_takealot_prices()
    if args.retailer in ['all', 'amazon']:
        update_amazon()
    if args.retailer in ['all', 'nutritech']:
        _, nt_scraped = update_nutritech()
    if args.retailer in ['all', 'mywellness']:
        update_mywellness()
    if args.retailer in ['all', 'alternatives']:
        update_alternatives(nutritech_scraped=nt_scraped)

    print("[Consolidation] Rebuilding database with updated prices & derived metrics...")
    run_consolidation()
    print("=== Update Complete! ===")


if __name__ == '__main__':
    main()
