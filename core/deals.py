import re


def determine_bulk_deal(retailer, brand, title, price_zar, weight_g, item_raw=None):
    """
    Evaluates multi-buy and bulk promotions across retailers dynamically.
    Priority:
      1. Explicit valid bulk_deal dict already present on item_raw.
      2. Dynamic regex parsing of promo_text for "Buy X ... for R Y".
      3. Explicit 3-for-2 detection (clicks_3_for_2_eligible or promo_text).
    """
    # 1. Explicit bulk deal object already present on item_raw
    if item_raw and isinstance(item_raw, dict) and item_raw.get('bulk_deal'):
        bd = item_raw['bulk_deal']
        if isinstance(bd, dict) and bd.get('eligible', True):
            return bd

    promo_text = ''
    if item_raw and isinstance(item_raw, dict):
        promo_text = str(item_raw.get('promo_text') or '')
    promo_low = promo_text.lower()

    # 2. Dynamic regex parsing of promo_text for "Buy X ... for R Y"
    if promo_text and price_zar and price_zar > 0:
        m_bundle = re.search(r'\bbuy\s+(\d+)\b.*?\bfor\s+R\s*([0-9,]+(?:\.[0-9]{2})?)', promo_text, re.I)
        if m_bundle:
            buy_qty = int(m_bundle.group(1))
            bundle_price = float(m_bundle.group(2).replace(',', ''))
            if buy_qty >= 2 and bundle_price > 0 and bundle_price < price_zar * buy_qty:
                unit_price = round(bundle_price / buy_qty, 2)
                savings = round((price_zar * buy_qty) - bundle_price, 2)
                savings_pct = round((savings / (price_zar * buy_qty)) * 100, 1)
                bp_label = f"{bundle_price:.0f}" if bundle_price == int(bundle_price) else f"{bundle_price:.2f}"
                clean_desc = re.sub(r'\s+', ' ', promo_text).strip()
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
                    'description': clean_desc
                }

    # 3. Explicit 3 for 2 specials (flag or promo text)
    is_3for2 = (
        '3for2' in promo_low or '3 for 2' in promo_low or
        'cheapest 1 free' in promo_low or 'cheapest free' in promo_low or
        (item_raw and isinstance(item_raw, dict) and bool(item_raw.get('clicks_3_for_2_eligible')))
    )
    if is_3for2 and price_zar and price_zar > 0:
        buy_qty = 3
        pay_qty = 2
        bundle_price = round(price_zar * pay_qty, 2)
        unit_price = round(bundle_price / buy_qty, 2)
        savings = round(price_zar, 2)
        savings_pct = 33.3
        desc = re.sub(r'\s+', ' ', promo_text).strip() if promo_text else 'Buy any 3 qualifying products and get the cheapest free (effective 33.3% savings per tub).'
        return {
            'eligible': True,
            'type': '3_for_2',
            'label': '3 for 2',
            'tag': '3 for 2',
            'buy_qty': buy_qty,
            'pay_qty': pay_qty,
            'bundle_price_zar': bundle_price,
            'unit_price_zar': unit_price,
            'savings_zar': savings,
            'savings_pct': savings_pct,
            'description': desc
        }

    return None
