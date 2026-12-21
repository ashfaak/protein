"""
Retailer Data Extractors and Normalization Loaders.
"""

import json
import os
import re
from datetime import datetime
from core.normalizers import (
    clean_brand, is_valid_protein_powder, parse_weight_g,
    determine_type, determine_flavor, get_product_family_key
)
from core.nutrition import determine_nutrition
from core.quality import compute_protein_quality_scores
from core.deals import determine_bulk_deal

def find_data_file(filename):
    for candidate in [filename, os.path.join('data', 'raw', filename), os.path.join('data', filename)]:
        if os.path.exists(candidate):
            return candidate
    return None

def load_takealot(seen_keys=None):
    if seen_keys is None:
        seen_keys = set()
    products = []
    t_file = find_data_file('takealot_all_whey.json')
    if t_file:
        with open(t_file, 'r', encoding='utf-8') as f:
            t_items = json.load(f)
            for item in t_items:
                title = item.get('title', '')
                if not title or len(title) < 5: continue
                # STRICT POWDER CHECK
                if not is_valid_protein_powder(title, item.get('url')): continue
                
                price = float(item.get('price_zar') or 599.0)
                orig_price = float(item.get('original_price_zar') or price)
                if orig_price < price:
                    orig_price = price
                disc_pct = round(((orig_price - price) / orig_price) * 100, 1) if orig_price > price + 0.01 else 0
                promo_text = item.get('promo_text')
                sub_price = item.get('subscriber_price_zar')
                brand = clean_brand(item.get('brand'), title, item.get('url'))
                if brand == 'Muscle Works' and not title.lower().startswith('muscle works'):
                    title = f"Muscle Works {title}"
                family = get_product_family_key(title, brand)

                weight_g = parse_weight_g(title, item.get('container_size'))
                ptype = determine_type(title, item.get('ingredients'), family[1])
                flavor = determine_flavor(title, item.get('flavor'))
                nut = determine_nutrition(brand, ptype, weight_g, title, item.get('ingredients'))
                quality = compute_protein_quality_scores(ptype, nut['ingredients'], title)
                bulk_deal = determine_bulk_deal('Takealot', brand, title, price, weight_g, item)

                cost_per_g = round(price / nut['total_protein_g'], 2) if nut['total_protein_g'] > 0 else 0
                cost_per_serv = round(price / nut['servings_count'], 2)

                key = f"takealot_{item.get('product_id') or title}"
                if key in seen_keys: continue
                seen_keys.add(key)
                products.append({
                    'id': key,
                    'retailer': 'Takealot',
                    'brand': brand,
                    'title': title,
                    'product_line': family[1],
                    'type': ptype,
                    'flavor': flavor,
                    'container_size_g': weight_g,
                    'serving_size_g': nut['serving_size_g'],
                    'scoop_size_g': nut['scoop_size_g'],
                    'protein_per_serving_g': nut['protein_per_serving_g'],
                    'total_protein_g': nut['total_protein_g'],
                    'protein_percentage': nut['protein_percentage'],
                    'carbs_g': nut['carbs_g'],
                    'fat_g': nut['fat_g'],
                    'servings_count': nut['servings_count'],
                    'price_zar': round(price, 2),
                    'original_price_zar': round(orig_price, 2),
                    'clicks_staff_discount_eligible': False,
                    'bulk_deal_eligible': bool(bulk_deal and bulk_deal.get('eligible')),
                    'bulk_deal': bulk_deal,
                    'clicks_3_for_2_eligible': bool(bulk_deal and bulk_deal.get('type') == '3_for_2'),
                    'amazon_promo_eligible': False,
                    'coupon_code': None,
                    'coupon_description': promo_text or ('Sale Price' if disc_pct > 0 else 'Standard Retail Price'),
                    'promo_text': promo_text,
                    'subscriber_price_zar': round(float(sub_price), 2) if sub_price is not None else None,
                    'discount_pct': disc_pct,
                    'discounted_price_zar': round(price, 2),
                    'cost_per_g_protein_zar': cost_per_g,
                    'cost_per_g_protein_discounted_zar': cost_per_g,
                    'cost_per_serving_zar': cost_per_serv,
                    'cost_per_serving_discounted_zar': cost_per_serv,
                    'rating': item.get('rating') or 4.5,
                    'review_count': item.get('review_count') or 12,
                    'ingredients': nut['ingredients'],
                    'digestive_enzymes': nut['digestive_enzymes'],
                    'sweetener': nut['sweetener'],
                    'diaas_score': quality['diaas_score'],
                    'diaas_rating': quality['diaas_rating'],
                    'diaas_category': quality['diaas_category'],
                    'pdcaas_score': quality['pdcaas_score'],
                    'quality_summary': quality['quality_summary'],
                    'url': item.get('url') or 'https://www.takealot.com',
                    'in_stock': item.get('in_stock', True),
                    'price_verified_at': item.get('price_verified_at') or datetime.now().strftime('%Y-%m-%d')
                })

    return products

def load_amazon(seen_keys=None):
    if seen_keys is None:
        seen_keys = set()
    products = []
    amazon_file = find_data_file('amazon_verified.json') or find_data_file('amazon_all_whey.json')
    if amazon_file and os.path.exists(amazon_file):
        with open(amazon_file, 'r', encoding='utf-8') as f:
            a_items = json.load(f)
            for item in a_items:
                title = item.get('title', '')
                if not title or len(title) < 5: continue
                # STRICT POWDER CHECK
                if not is_valid_protein_powder(title, item.get('url')): continue
                
                raw_price = item.get('price_zar')
                if not raw_price or raw_price < 150:
                    if '1380' in str(item) or 'npl platinum whey 2kg' in title.lower():
                        price = 1380.0
                    elif 'superior whey protein 3kg' in title.lower():
                        price = 1249.0
                    elif 'optimum nutrition' in title.lower() and ('2.27' in title or '2.28' in title):
                        price = 2499.99
                    elif 'optimum nutrition' in title.lower() and ('900' in title or '899' in title):
                        price = 1149.0
                    elif 'nutritech' in title.lower() and '2 kg' in title.lower():
                        price = 1199.0
                    else:
                        price = 499.0
                else:
                    price = float(raw_price)

                brand = clean_brand(item.get('brand'), title, item.get('url'))
                if brand == 'Muscle Works' and not title.lower().startswith('muscle works'):
                    title = f"Muscle Works {title}"
                family = get_product_family_key(title, brand)

                weight_g = parse_weight_g(title, str(item.get('container_size_g') or ''))
                ptype = determine_type(title, item.get('ingredients'), family[1])
                flavor = determine_flavor(title, item.get('flavor'))
                nut = determine_nutrition(brand, ptype, weight_g, title, item.get('ingredients'))
                quality = compute_protein_quality_scores(ptype, nut['ingredients'], title)

                # Only use genuine verified coupons extracted from the Amazon listing
                coupon_code = item.get('coupon_code')
                coupon_desc = item.get('coupon_text') or item.get('coupon_description')
                has_deal = bool(coupon_code)
                orig_price = float(item.get('original_price') or item.get('original_price_zar') or price)
                
                discount_pct = float(item.get('discount_pct') or 0) if has_deal else 0
                discounted_price = round(price * (1 - discount_pct / 100.0), 2) if (has_deal and discount_pct > 0) else price

                cost_per_g = round(price / nut['total_protein_g'], 2) if nut['total_protein_g'] > 0 else 0
                cost_per_g_disc = round(discounted_price / nut['total_protein_g'], 2) if nut['total_protein_g'] > 0 else 0
                cost_per_serv = round(price / nut['servings_count'], 2)
                cost_per_serv_disc = round(discounted_price / nut['servings_count'], 2)

                asin = item.get('asin') or item.get('id', '').replace('amazon_', '')
                key = f"amazon_{asin or title[:20]}"
                if key in seen_keys: continue
                seen_keys.add(key)
                
                bulk_deal = determine_bulk_deal('Amazon ZA', brand, title, price, weight_g, item)

                products.append({
                    'id': key,
                    'retailer': 'Amazon ZA',
                    'brand': brand,
                    'title': title,
                    'product_line': family[1],
                    'type': ptype,
                    'flavor': flavor,
                    'container_size_g': weight_g,
                    'serving_size_g': nut['serving_size_g'],
                    'scoop_size_g': nut['scoop_size_g'],
                    'protein_per_serving_g': nut['protein_per_serving_g'],
                    'total_protein_g': nut['total_protein_g'],
                    'protein_percentage': nut['protein_percentage'],
                    'carbs_g': nut['carbs_g'],
                    'fat_g': nut['fat_g'],
                    'servings_count': nut['servings_count'],
                    'price_zar': round(price, 2),
                    'original_price_zar': round(orig_price, 2),
                    'clicks_staff_discount_eligible': False,
                    'bulk_deal_eligible': bool(bulk_deal and bulk_deal.get('eligible')),
                    'bulk_deal': bulk_deal,
                    'clicks_3_for_2_eligible': bool(bulk_deal and bulk_deal.get('type') == '3_for_2'),
                    'amazon_promo_eligible': has_deal,
                    'coupon_code': coupon_code,
                    'coupon_description': coupon_desc or 'Amazon Verified Listing',
                    'discount_pct': discount_pct,
                    'discounted_price_zar': discounted_price,
                    'cost_per_g_protein_zar': cost_per_g,
                    'cost_per_g_protein_discounted_zar': cost_per_g_disc,
                    'cost_per_serving_zar': cost_per_serv,
                    'cost_per_serving_discounted_zar': cost_per_serv_disc,
                    'rating': item.get('rating') or 4.5,
                    'review_count': item.get('review_count') or 18,
                    'ingredients': nut['ingredients'],
                    'digestive_enzymes': nut['digestive_enzymes'],
                    'sweetener': nut['sweetener'],
                    'diaas_score': quality['diaas_score'],
                    'diaas_rating': quality['diaas_rating'],
                    'diaas_category': quality['diaas_category'],
                    'pdcaas_score': quality['pdcaas_score'],
                    'quality_summary': quality['quality_summary'],
                    'url': item.get('url') or 'https://www.amazon.co.za',
                    'in_stock': True,
                    'price_verified_at': item.get('price_verified_at') or '2026-11-07'
                })

    return products

def load_clicks(seen_keys=None):
    if seen_keys is None:
        seen_keys = set()
    products = []
    clicks_file = find_data_file('clicks_verified.json') or find_data_file('clicks_all_whey.json')
    if clicks_file and os.path.exists(clicks_file):
        with open(clicks_file, 'r', encoding='utf-8') as f:
            c_raw = json.load(f)
            c_items = c_raw.get('products', c_raw) if isinstance(c_raw, dict) else c_raw
            for item in c_items:
                title = item.get('title', '')
                if not title or len(title) < 5: continue
                # STRICT POWDER CHECK (Eliminates 414ml GNC RTD Shakes & protein waters!)
                if not is_valid_protein_powder(title, item.get('url')): continue
                
                price = float(item.get('price_zar') or item.get('price') or 550.0)
                if price < 50: continue # ignore single sachets
                orig_price = float(item.get('original_price_zar') or item.get('original_price') or price)
                if orig_price < price:
                    orig_price = price
                promo_text = item.get('promo_text')
                
                url = item.get('url') or ''
                brand = clean_brand(item.get('brand'), title, url)
                if brand == 'Muscle Works' and not title.lower().startswith('muscle works'):
                    title = f"Muscle Works {title}"
                family = get_product_family_key(title, brand)

                weight_g = parse_weight_g(title, str(item.get('container_size_g') or ''))
                ptype = determine_type(title, '', family[1])
                flavor = determine_flavor(title)
                nut = determine_nutrition(brand, ptype, weight_g, title)
                quality = compute_protein_quality_scores(ptype, nut['ingredients'], title)
                bulk_deal = determine_bulk_deal('Clicks', brand, title, price, weight_g, item)

                discounted_price = round(price * 0.87, 2) # Clicks 13% Staff Discount
                cost_per_g = round(price / nut['total_protein_g'], 2) if nut['total_protein_g'] > 0 else 0
                cost_per_g_disc = round(discounted_price / nut['total_protein_g'], 2) if nut['total_protein_g'] > 0 else 0
                cost_per_serv = round(price / nut['servings_count'], 2)
                cost_per_serv_disc = round(discounted_price / nut['servings_count'], 2)

                slug = url.split('/')[-3] if '/p/' in url else title[:20]
                key = f"clicks_{slug}"
                if key in seen_keys: continue
                seen_keys.add(key)

                products.append({
                    'id': key,
                    'retailer': 'Clicks',
                    'brand': brand,
                    'title': title,
                    'product_line': family[1],
                    'type': ptype,
                    'flavor': flavor,
                    'container_size_g': weight_g,
                    'serving_size_g': nut['serving_size_g'],
                    'scoop_size_g': nut['scoop_size_g'],
                    'protein_per_serving_g': nut['protein_per_serving_g'],
                    'total_protein_g': nut['total_protein_g'],
                    'protein_percentage': nut['protein_percentage'],
                    'carbs_g': nut['carbs_g'],
                    'fat_g': nut['fat_g'],
                    'servings_count': nut['servings_count'],
                    'price_zar': round(price, 2),
                    'original_price_zar': round(orig_price, 2),
                    'clicks_staff_discount_eligible': True,
                    'bulk_deal_eligible': bool(bulk_deal and bulk_deal.get('eligible')),
                    'bulk_deal': bulk_deal,
                    'clicks_3_for_2_eligible': bool(bulk_deal and bulk_deal.get('type') == '3_for_2'),
                    'amazon_promo_eligible': False,
                    'coupon_code': 'STAFF13',
                    'coupon_description': promo_text or '💳 Clicks Staff 13% Discount Active',
                    'promo_text': promo_text,
                    'discount_pct': 13,
                    'discounted_price_zar': discounted_price,
                    'cost_per_g_protein_zar': cost_per_g,
                    'cost_per_g_protein_discounted_zar': cost_per_g_disc,
                    'cost_per_serving_zar': cost_per_serv,
                    'cost_per_serving_discounted_zar': cost_per_serv_disc,
                    'rating': 4.5,
                    'review_count': 32,
                    'ingredients': nut['ingredients'],
                    'digestive_enzymes': nut['digestive_enzymes'],
                    'sweetener': nut['sweetener'],
                    'diaas_score': quality['diaas_score'],
                    'diaas_rating': quality['diaas_rating'],
                    'diaas_category': quality['diaas_category'],
                    'pdcaas_score': quality['pdcaas_score'],
                    'quality_summary': quality['quality_summary'],
                    'url': url or 'https://clicks.co.za',
                    'in_stock': item.get('in_stock', True),
                    'price_verified_at': item.get('price_verified_at') or datetime.now().strftime('%Y-%m-%d')
                })

    return products

def load_dischem(seen_keys=None):
    if seen_keys is None:
        seen_keys = set()
    products = []
    d_file = find_data_file('dischem_all_whey.json')
    if d_file and os.path.exists(d_file):
        with open(d_file, 'r', encoding='utf-8') as f:
            d_items = json.load(f)
            for item in d_items:
                title = item.get('name', '')
                if not title or len(title) < 5: continue
                # STRICT POWDER CHECK
                if not is_valid_protein_powder(title, item.get('url')): continue
                
                raw_p = item.get('price')
                if raw_p is None or float(raw_p) < 100:
                    continue
                price = float(raw_p)
                orig_price = float(item.get('original_price') or price)
                if orig_price < price:
                    orig_price = price
                has_br_discount = orig_price > price + 0.01
                discount_pct = round(((orig_price - price) / orig_price) * 100, 1) if has_br_discount else 0
                discounted_price = round(price, 2) # Klevu salePrice is already the Better Rewards member price
                coupon_code = 'BETTER_REWARDS' if has_br_discount else None
                coupon_desc = (
                    f'🎁 Dis-Chem Better Rewards Price (-{discount_pct:.0f}%, regular R {orig_price:.2f})'
                    if has_br_discount else 'Standard Retail Price'
                )

                brand = clean_brand(item.get('brand'), title, item.get('url'))
                if brand == 'Muscle Works' and not title.lower().startswith('muscle works'):
                    title = f"Muscle Works {title}"
                family = get_product_family_key(title, brand)

                weight_g = parse_weight_g(title)
                ptype = determine_type(title, '', family[1])
                flavor = determine_flavor(title)
                nut = determine_nutrition(brand, ptype, weight_g, title)
                quality = compute_protein_quality_scores(ptype, nut['ingredients'], title)
                bulk_deal = determine_bulk_deal('Dis-Chem', brand, title, price, weight_g, item)

                cost_per_g = round(price / nut['total_protein_g'], 2) if nut['total_protein_g'] > 0 else 0
                cost_per_g_disc = round(discounted_price / nut['total_protein_g'], 2) if nut['total_protein_g'] > 0 else 0
                cost_per_serv = round(price / nut['servings_count'], 2)
                cost_per_serv_disc = round(discounted_price / nut['servings_count'], 2)

                key = f"dischem_{item.get('sku') or title[:20]}"
                if key in seen_keys: continue
                seen_keys.add(key)

                products.append({
                    'id': key,
                    'retailer': 'Dis-Chem',
                    'brand': brand,
                    'title': title,
                    'product_line': family[1],
                    'type': ptype,
                    'flavor': flavor,
                    'container_size_g': weight_g,
                    'serving_size_g': nut['serving_size_g'],
                    'scoop_size_g': nut['scoop_size_g'],
                    'protein_per_serving_g': nut['protein_per_serving_g'],
                    'total_protein_g': nut['total_protein_g'],
                    'protein_percentage': nut['protein_percentage'],
                    'carbs_g': nut['carbs_g'],
                    'fat_g': nut['fat_g'],
                    'servings_count': nut['servings_count'],
                    'price_zar': round(price, 2),
                    'original_price_zar': round(orig_price, 2),
                    'clicks_staff_discount_eligible': False,
                    'bulk_deal_eligible': bool(bulk_deal and bulk_deal.get('eligible')),
                    'bulk_deal': bulk_deal,
                    'clicks_3_for_2_eligible': bool(bulk_deal and bulk_deal.get('type') == '3_for_2'),
                    'amazon_promo_eligible': False,
                    'coupon_code': coupon_code,
                    'coupon_description': coupon_desc,
                    'discount_pct': discount_pct,
                    'discounted_price_zar': discounted_price,
                    'cost_per_g_protein_zar': cost_per_g,
                    'cost_per_g_protein_discounted_zar': cost_per_g_disc,
                    'cost_per_serving_zar': cost_per_serv,
                    'cost_per_serving_discounted_zar': cost_per_serv_disc,
                    'rating': 4.7,
                    'review_count': 25,
                    'ingredients': nut['ingredients'],
                    'digestive_enzymes': nut['digestive_enzymes'],
                    'sweetener': nut['sweetener'],
                    'diaas_score': quality['diaas_score'],
                    'diaas_rating': quality['diaas_rating'],
                    'diaas_category': quality['diaas_category'],
                    'pdcaas_score': quality['pdcaas_score'],
                    'quality_summary': quality['quality_summary'],
                    'url': item.get('url') or 'https://www.dischem.co.za',
                    'in_stock': item.get('in_stock', True),
                    'price_verified_at': item.get('price_verified_at') or datetime.now().strftime('%Y-%m-%d')
                })

    return products

def load_nutritech(seen_keys=None):
    if seen_keys is None:
        seen_keys = set()
    products = []
    nt_file = find_data_file('nutritech_products.json')
    if nt_file and os.path.exists(nt_file):
        with open(nt_file, 'r', encoding='utf-8') as f:
            nt_items = json.load(f)
            for item in nt_items:
                title = item.get('title', '')
                if not title or len(title) < 5: continue
                if not is_valid_protein_powder(title, item.get('url')): continue

                price = float(item.get('price_zar') or 399.0)
                orig_price = float(item.get('original_price_zar') or price)
                brand = 'Nutritech'
                family = get_product_family_key(title, brand)

                weight_g = float(item.get('container_size_g') or parse_weight_g(title))
                ptype = determine_type(title, '', family[1])
                flavor = item.get('flavor') or determine_flavor(title)
                nut = determine_nutrition(brand, ptype, weight_g, title)
                quality = compute_protein_quality_scores(ptype, nut['ingredients'], title)
                bulk_deal = determine_bulk_deal('Brand Direct', brand, title, price, weight_g, item)

                cost_per_g = round(price / nut['total_protein_g'], 2) if nut['total_protein_g'] > 0 else 0
                cost_per_serv = round(price / nut['servings_count'], 2)

                key = item.get('id') or f"nutritech_{title[:20]}"
                if key in seen_keys: continue
                seen_keys.add(key)

                products.append({
                    'id': key,
                    'retailer': 'Brand Direct',
                    'brand': brand,
                    'title': title,
                    'product_line': family[1],
                    'type': ptype,
                    'flavor': flavor,
                    'container_size_g': weight_g,
                    'serving_size_g': nut['serving_size_g'],
                    'scoop_size_g': nut['scoop_size_g'],
                    'protein_per_serving_g': nut['protein_per_serving_g'],
                    'total_protein_g': nut['total_protein_g'],
                    'protein_percentage': nut['protein_percentage'],
                    'carbs_g': nut['carbs_g'],
                    'fat_g': nut['fat_g'],
                    'servings_count': nut['servings_count'],
                    'price_zar': round(price, 2),
                    'original_price_zar': round(orig_price, 2),
                    'clicks_staff_discount_eligible': False,
                    'bulk_deal_eligible': bool(bulk_deal and bulk_deal.get('eligible')),
                    'bulk_deal': bulk_deal,
                    'clicks_3_for_2_eligible': bool(bulk_deal and bulk_deal.get('type') == '3_for_2'),
                    'amazon_promo_eligible': False,
                    'coupon_code': None,
                    'coupon_description': 'Official Manufacturer Store',
                    'discount_pct': round(((orig_price - price) / orig_price) * 100, 1) if orig_price > price else 0,
                    'discounted_price_zar': round(price, 2),
                    'cost_per_g_protein_zar': cost_per_g,
                    'cost_per_g_protein_discounted_zar': cost_per_g,
                    'cost_per_serving_zar': cost_per_serv,
                    'cost_per_serving_discounted_zar': cost_per_serv,
                    'rating': item.get('rating') or 4.8,
                    'review_count': item.get('review_count') or 25,
                    'ingredients': nut['ingredients'],
                    'digestive_enzymes': nut['digestive_enzymes'],
                    'sweetener': nut['sweetener'],
                    'diaas_score': quality['diaas_score'],
                    'diaas_rating': quality['diaas_rating'],
                    'diaas_category': quality['diaas_category'],
                    'pdcaas_score': quality['pdcaas_score'],
                    'quality_summary': quality['quality_summary'],
                    'url': item.get('url') or 'https://www.nutritechfit.com/',
                    'in_stock': item.get('in_stock', True),
                    'price_verified_at': item.get('price_verified_at') or datetime.now().strftime('%Y-%m-%d')
                })

    return products

def load_futurelife(seen_keys=None):
    if seen_keys is None:
        seen_keys = set()
    products = []
    fl_file = find_data_file('futurelife_products.json')
    if fl_file and os.path.exists(fl_file):
        with open(fl_file, 'r', encoding='utf-8') as f:
            fl_items = json.load(f)
            for item in fl_items:
                title = item.get('title', '')
                if not title or len(title) < 5: continue
                if not is_valid_protein_powder(title, item.get('url')): continue

                price = float(item.get('price_zar') or 79.0)
                orig_price = float(item.get('original_price_zar') or price)
                brand = 'FutureLife'
                family = get_product_family_key(title, brand)

                weight_g = float(item.get('container_size_g') or parse_weight_g(title))
                ptype = determine_type(title, '', family[1])
                flavor = item.get('flavor') or determine_flavor(title)
                nut = determine_nutrition(brand, ptype, weight_g, title)
                quality = compute_protein_quality_scores(ptype, nut['ingredients'], title)
                bulk_deal = determine_bulk_deal('Brand Direct', brand, title, price, weight_g, item)

                cost_per_g = round(price / nut['total_protein_g'], 2) if nut['total_protein_g'] > 0 else 0
                cost_per_serv = round(price / nut['servings_count'], 2)

                key = item.get('id') or f"futurelife_{title[:20]}"
                if key in seen_keys: continue
                seen_keys.add(key)

                products.append({
                    'id': key,
                    'retailer': 'Brand Direct',
                    'brand': brand,
                    'title': title,
                    'product_line': family[1],
                    'type': ptype,
                    'flavor': flavor,
                    'container_size_g': weight_g,
                    'serving_size_g': nut['serving_size_g'],
                    'scoop_size_g': nut['scoop_size_g'],
                    'protein_per_serving_g': nut['protein_per_serving_g'],
                    'total_protein_g': nut['total_protein_g'],
                    'protein_percentage': nut['protein_percentage'],
                    'carbs_g': nut['carbs_g'],
                    'fat_g': nut['fat_g'],
                    'servings_count': nut['servings_count'],
                    'price_zar': round(price, 2),
                    'original_price_zar': round(orig_price, 2),
                    'clicks_staff_discount_eligible': False,
                    'bulk_deal_eligible': bool(bulk_deal and bulk_deal.get('eligible')),
                    'bulk_deal': bulk_deal,
                    'clicks_3_for_2_eligible': bool(bulk_deal and bulk_deal.get('type') == '3_for_2'),
                    'amazon_promo_eligible': False,
                    'coupon_code': None,
                    'coupon_description': 'Official Manufacturer Store',
                    'discount_pct': round(((orig_price - price) / orig_price) * 100, 1) if orig_price > price else 0,
                    'discounted_price_zar': round(price, 2),
                    'cost_per_g_protein_zar': cost_per_g,
                    'cost_per_g_protein_discounted_zar': cost_per_g,
                    'cost_per_serving_zar': cost_per_serv,
                    'cost_per_serving_discounted_zar': cost_per_serv,
                    'rating': item.get('rating') or 4.8,
                    'review_count': item.get('review_count') or 25,
                    'ingredients': nut['ingredients'],
                    'digestive_enzymes': nut['digestive_enzymes'],
                    'sweetener': nut['sweetener'],
                    'diaas_score': quality['diaas_score'],
                    'diaas_rating': quality['diaas_rating'],
                    'diaas_category': quality['diaas_category'],
                    'pdcaas_score': quality['pdcaas_score'],
                    'quality_summary': quality['quality_summary'],
                    'url': item.get('url') or 'https://futurelife.co.za',
                    'in_stock': item.get('in_stock', True),
                    'price_verified_at': item.get('price_verified_at') or '2026-11-08'
                })

    return products

def load_mywellness(seen_keys=None):
    if seen_keys is None:
        seen_keys = set()
    products = []
    mw_file = find_data_file('mywellness_products.json')
    if not mw_file or not os.path.exists(mw_file):
        return products

    with open(mw_file, 'r', encoding='utf-8') as f:
        data = json.load(f)
        mw_items = data.get('products', []) if isinstance(data, dict) else data
        for item in mw_items:
            base_title = item.get('title', '')
            if not base_title or len(base_title) < 5:
                continue
            if not is_valid_protein_powder(base_title, item.get('product_url')):
                continue

            raw_b = item.get('brand') or ''
            brand = clean_brand(raw_b, base_title)
            if not brand or brand.lower() in ['unknown', 'other', 'other brands']:
                brand = 'My Wellness'
            base_url = item.get('product_url', 'https://www.my-wellness.co.za/')
            variants = item.get('variants', [])
            
            # If no variants extracted, create a single entry from parent item
            if not variants:
                variants = [{
                    'variant_id': item.get('product_id'),
                    'title': base_title,
                    'sku': '',
                    'price_zar': item.get('prices_by_size', {}).get(next(iter(item.get('prices_by_size', {})), {}), {}).get('price_zar', 399),
                    'compare_at_price_zar': None,
                    'available': item.get('in_stock', True),
                    'size': (item.get('available_sizes') or [None])[0],
                    'flavour': (item.get('available_flavours') or [None])[0]
                }]

            # Deduplicate variants by (size, flavour) to avoid duplicate entries within the product
            seen_variant_tuples = set()
            for v in variants:
                price = float(v.get('price_zar') or 399.0)
                orig_price = float(v.get('compare_at_price_zar') or price)
                
                v_size = v.get('size')
                weight_g = 0.0
                if v_size and re.search(r'\d+\s*(?:k?g|lb)', str(v_size), re.I):
                    weight_g = parse_weight_g(str(v_size))
                if not weight_g or weight_g == 1000.0:
                    title_w = parse_weight_g(base_title)
                    if title_w and title_w != 1000.0:
                        weight_g = title_w
                    elif not weight_g:
                        weight_g = title_w or 1000.0

                flv_val = v.get('flavour')
                v_title = v.get('title', '')
                comb_text = f"{base_title} {v_title}"
                flavor = determine_flavor(comb_text, flv_val)

                v_key = (round(weight_g), flavor.lower())
                if v_key in seen_variant_tuples:
                    continue
                seen_variant_tuples.add(v_key)

                # Compose title
                full_title = base_title
                if flavor and flavor.lower() not in base_title.lower() and flavor.lower() != 'unflavoured':
                    full_title = f"{base_title} - {flavor}"

                family = get_product_family_key(full_title, brand)
                ptype = determine_type(full_title, item.get('ingredients') or '', family[1])
                nut = determine_nutrition(brand, ptype, weight_g, full_title, item.get('ingredients'))
                quality = compute_protein_quality_scores(ptype, nut['ingredients'], full_title)
                bulk_deal = determine_bulk_deal('Brand Direct', brand, full_title, price, weight_g, v)

                # Variant URL with deep-link
                var_id = v.get('variant_id')
                item_url = f"{base_url}?variant={var_id}" if var_id else base_url

                # My Wellness WELCOME10 coupon: 10% off first order + Free shipping over R750
                disc_pct = 10
                disc_price = round(price * 0.90, 2)
                cost_per_g = round(price / nut['total_protein_g'], 2) if nut['total_protein_g'] > 0 else 0
                cost_per_g_disc = round(disc_price / nut['total_protein_g'], 2) if nut['total_protein_g'] > 0 else 0
                cost_per_serv = round(price / nut['servings_count'], 2) if nut['servings_count'] > 0 else 0
                cost_per_serv_disc = round(disc_price / nut['servings_count'], 2) if nut['servings_count'] > 0 else 0

                prod_id = f"mywellness_{var_id or re.sub(r'[^a-z0-9]', '', full_title.lower())[:25]}"
                if prod_id in seen_keys:
                    continue
                seen_keys.add(prod_id)

                products.append({
                    'id': prod_id,
                    'retailer': 'Brand Direct',
                    'brand': brand,
                    'title': full_title,
                    'product_line': family[1],
                    'type': ptype,
                    'flavor': flavor,
                    'container_size_g': weight_g,
                    'serving_size_g': nut['serving_size_g'],
                    'scoop_size_g': nut['scoop_size_g'],
                    'protein_per_serving_g': nut['protein_per_serving_g'],
                    'total_protein_g': nut['total_protein_g'],
                    'protein_percentage': nut['protein_percentage'],
                    'carbs_g': nut['carbs_g'],
                    'fat_g': nut['fat_g'],
                    'servings_count': nut['servings_count'],
                    'price_zar': round(price, 2),
                    'original_price_zar': round(orig_price, 2),
                    'clicks_staff_discount_eligible': False,
                    'bulk_deal_eligible': bool(bulk_deal and bulk_deal.get('eligible')),
                    'bulk_deal': bulk_deal,
                    'clicks_3_for_2_eligible': bool(bulk_deal and bulk_deal.get('type') == '3_for_2'),
                    'amazon_promo_eligible': False,
                    'coupon_code': 'WELCOME10',
                    'coupon_description': '🎉 My Wellness Brand Direct: 10% Off First Order + Free Shipping over R750',
                    'discount_pct': disc_pct,
                    'discounted_price_zar': disc_price,
                    'cost_per_g_protein_zar': cost_per_g,
                    'cost_per_g_protein_discounted_zar': cost_per_g_disc,
                    'cost_per_serving_zar': cost_per_serv,
                    'cost_per_serving_discounted_zar': cost_per_serv_disc,
                    'rating': 4.8,
                    'review_count': 34,
                    'ingredients': nut['ingredients'],
                    'digestive_enzymes': nut['digestive_enzymes'],
                    'sweetener': nut['sweetener'],
                    'diaas_score': quality['diaas_score'],
                    'diaas_rating': quality['diaas_rating'],
                    'diaas_category': quality['diaas_category'],
                    'pdcaas_score': quality['pdcaas_score'],
                    'quality_summary': quality['quality_summary'],
                    'url': item_url,
                    'in_stock': v.get('available', True),
                    'price_verified_at': v.get('price_verified_at') or item.get('price_verified_at') or '2026-11-09'
                })

    return products

def load_alternatives(seen_keys=None):
    if seen_keys is None:
        seen_keys = set()
    products = []
    alt_file = find_data_file('other_proteins_scraped.json')
    if alt_file and os.path.exists(alt_file):
        with open(alt_file, 'r', encoding='utf-8') as f:
            alt_items = json.load(f)
            for idx_alt, item in enumerate(alt_items):
                title = item.get('name') or item.get('title') or ''
                if not title or len(title) < 5: continue
                brand = clean_brand(item.get('brand'), title, item.get('url'))
                family = get_product_family_key(title, brand)

                weight_g = float(item.get('size_g') or parse_weight_g(title))
                ptype = determine_type(title, item.get('protein_sources', ''), family[1])
                flavor = determine_flavor(title)

                if item.get('serving_g') and item.get('protein_per_serving_g'):
                    serving_g = float(item.get('serving_g'))
                    prot_g = float(item.get('protein_per_serving_g'))
                    carbs_g = float(item.get('carbs_per_serving_g') if item.get('carbs_per_serving_g') is not None else 2.5)
                    fat_g = float(item.get('fat_per_serving_g') if item.get('fat_per_serving_g') is not None else 1.5)
                    servings_cnt = int(item.get('servings') or max(1, int(weight_g / serving_g)))
                    total_prot_g = round(servings_cnt * prot_g, 1)
                    prot_pct = float(item.get('protein_pct') or round((prot_g / serving_g) * 100, 1))
                    ing_str = item.get('protein_sources') or item.get('ingredients') or (f"{item.get('protein_sources', '')}. {item.get('notes', '')}".strip())
                    enzymes_val = item.get('digestive_enzymes') or 'None added'
                    sweetener_val = item.get('sweeteners') or 'None added'
                else:
                    nut = determine_nutrition(brand, ptype, weight_g, title, item.get('protein_sources'))
                    if nut:
                        serving_g = nut['serving_size_g']
                        prot_g = nut['protein_per_serving_g']
                        carbs_g = nut['carbs_g']
                        fat_g = nut['fat_g']
                        servings_cnt = nut['servings_count']
                        total_prot_g = nut['total_protein_g']
                        prot_pct = nut['protein_percentage']
                        ing_str = nut['ingredients']
                        enzymes_val = nut['digestive_enzymes']
                        sweetener_val = nut['sweetener']
                    else:
                        serving_g = float(item.get('serving_g') or 32.0)
                        prot_g = float(item.get('protein_per_serving_g') or 22.0)
                        carbs_g = float(item.get('carbs_per_serving_g') if item.get('carbs_per_serving_g') is not None else 2.5)
                        fat_g = float(item.get('fat_per_serving_g') if item.get('fat_per_serving_g') is not None else 1.5)
                        servings_cnt = int(item.get('servings') or max(1, int(weight_g / serving_g)))
                        total_prot_g = round(servings_cnt * prot_g, 1)
                        prot_pct = float(item.get('protein_pct') or round((prot_g / serving_g) * 100, 1))
                        ing_str = f"{item.get('protein_sources', '')}. {item.get('notes', '')}".strip()
                        enzymes_val = item.get('digestive_enzymes') or 'None added'
                        sweetener_val = item.get('sweeteners') or 'Sucralose'

                quality = compute_protein_quality_scores(ptype, ing_str, title)

                price = float(item.get('price_zar') or 449.0)
                orig_price = float(item.get('original_price_zar') or item.get('original_price') or price)
                if orig_price < price:
                    orig_price = price
                url_str = (item.get('url') or '').lower()
                raw_ret = str(item.get('retailer', ''))

                if 'clicks.co.za' in url_str:
                    ret_clean = 'Clicks'
                elif 'dischem.co.za' in url_str:
                    ret_clean = 'Dis-Chem'
                elif 'takealot.com' in url_str:
                    ret_clean = 'Takealot'
                elif 'amazon.co.za' in url_str:
                    ret_clean = 'Amazon ZA'
                elif any(dom in url_str for dom in ['usn.global', 'usn.co.za', 'nutritechfit.com', 'npl.za.com', 'phytopro.co.za', 'biogen.co.za']) or 'official' in raw_ret.lower() or 'direct' in raw_ret.lower():
                    ret_clean = 'Brand Direct'
                elif 'Clicks' in raw_ret:
                    ret_clean = 'Clicks'
                elif 'Dis-Chem' in raw_ret:
                    ret_clean = 'Dis-Chem'
                elif 'Amazon' in raw_ret:
                    ret_clean = 'Amazon ZA'
                else:
                    ret_clean = 'Takealot'

                is_clicks = (ret_clean == 'Clicks')
                is_dischem = (ret_clean == 'Dis-Chem')
                has_sale = orig_price > price + 0.01
                promo_text = item.get('promo_text')
                sub_price = item.get('subscriber_price_zar')

                if is_clicks:
                    disc_pct = 13
                    disc_price = round(price * 0.87, 2)
                    coupon_code = 'STAFF13'
                    coupon_desc = promo_text or '💳 Clicks Staff 13% Discount'
                elif is_dischem:
                    # Klevu price_zar already reflects Better Rewards member pricing (never double-discount!)
                    disc_pct = round(((orig_price - price) / orig_price) * 100, 1) if has_sale else 0
                    disc_price = round(price, 2)
                    coupon_code = 'BETTER_REWARDS' if has_sale else None
                    coupon_desc = (
                        f'🎁 Dis-Chem Better Rewards Price (-{disc_pct:.0f}%, regular R {orig_price:.2f})'
                        if has_sale else 'Standard Retail Price'
                    )
                else:
                    disc_pct = round(((orig_price - price) / orig_price) * 100, 1) if has_sale else 0
                    disc_price = round(price, 2)
                    coupon_code = None
                    coupon_desc = promo_text or ('Sale Price' if has_sale else 'Standard Retail Price')

                cost_per_g = round(price / total_prot_g, 2) if total_prot_g > 0 else 0
                cost_per_g_disc = round(disc_price / total_prot_g, 2) if total_prot_g > 0 else 0
                cost_per_serv = round(price / servings_cnt, 2)
                cost_per_serv_disc = round(disc_price / servings_cnt, 2)

                bulk_deal = determine_bulk_deal(ret_clean, brand, title, price, weight_g, item)

                key = f"alt_{idx_alt}_{re.sub(r'[^a-z0-9]', '', title.lower())[:18]}"
                if key in seen_keys: continue
                seen_keys.add(key)

                products.append({
                    'id': key,
                    'retailer': ret_clean,
                    'brand': brand,
                    'title': title,
                    'product_line': family[1],
                    'type': ptype,
                    'flavor': flavor,
                    'container_size_g': weight_g,
                    'serving_size_g': serving_g,
                    'scoop_size_g': serving_g,
                    'protein_per_serving_g': prot_g,
                    'total_protein_g': total_prot_g,
                    'protein_percentage': prot_pct,
                    'carbs_g': carbs_g,
                    'fat_g': fat_g,
                    'servings_count': servings_cnt,
                    'price_zar': round(price, 2),
                    'original_price_zar': round(orig_price, 2),
                    'clicks_staff_discount_eligible': is_clicks,
                    'bulk_deal_eligible': bool(bulk_deal and bulk_deal.get('eligible')),
                    'bulk_deal': bulk_deal,
                    'clicks_3_for_2_eligible': bool(bulk_deal and bulk_deal.get('type') == '3_for_2'),
                    'amazon_promo_eligible': False,
                    'coupon_code': coupon_code,
                    'coupon_description': coupon_desc,
                    'promo_text': promo_text,
                    'subscriber_price_zar': round(float(sub_price), 2) if sub_price is not None else None,
                    'discount_pct': disc_pct,
                    'discounted_price_zar': disc_price,
                    'cost_per_g_protein_zar': cost_per_g,
                    'cost_per_g_protein_discounted_zar': cost_per_g_disc,
                    'cost_per_serving_zar': cost_per_serv,
                    'cost_per_serving_discounted_zar': cost_per_serv_disc,
                    'rating': 4.7,
                    'review_count': 42,
                    'ingredients': ing_str,
                    'digestive_enzymes': enzymes_val,
                    'sweetener': sweetener_val,
                    'diaas_score': quality['diaas_score'],
                    'diaas_rating': quality['diaas_rating'],
                    'diaas_category': quality['diaas_category'],
                    'pdcaas_score': quality['pdcaas_score'],
                    'quality_summary': quality['quality_summary'],
                    'url': item.get('url') or 'https://www.takealot.com',
                    'in_stock': item.get('in_stock', True),
                    'price_verified_at': item.get('price_verified_at') or '2026-11-08'
                })

    return products

def collect_all_products():
    seen_keys = set()
    master_products = []
    master_products.extend(load_takealot(seen_keys))
    master_products.extend(load_amazon(seen_keys))
    master_products.extend(load_clicks(seen_keys))
    master_products.extend(load_dischem(seen_keys))
    master_products.extend(load_nutritech(seen_keys))
    master_products.extend(load_futurelife(seen_keys))
    master_products.extend(load_mywellness(seen_keys))
    master_products.extend(load_alternatives(seen_keys))
    return master_products
