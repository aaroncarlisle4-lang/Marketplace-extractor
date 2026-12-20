"""Opt-in UK jacket searches. Prices are buying limits in pounds."""
import re

PATAGONIA = {
    'h2no': 50, 'ski jacket': 50, 'jacket': 50, 'torrentshell': 50,
    'nano puff': 50, 'micro puff': 50, 'nanopuff': 45, 'micropuff': 50,
    'retro x': 50, 'retro pile': 40, 'synchilla': 35, 'triolet': 50,
    'gore tex': 50, 'goretex': 50, 'waterproof': 35,
}
BARBOUR = {
    'spey': 50, 'transport': 50, 'bedale': 45, 'beaufort': 45,
    'ashby': 40, 'domus': 45, 'harrington': 40, 'border': 40,
    'northumbria': 40, 'durham': 35, 'international': 35,
    'wax': 35, 'waxed': 35, 'cropped': 45,
}
BARBOUR_BROAD_QUERIES = {f'barbour {term}' for term in ('wax', 'waxed', 'cropped')}
BARBOUR_MODELS = tuple(term for term in BARBOUR if f'barbour {term}' not in BARBOUR_BROAD_QUERIES)
BARBOUR_OUTERWEAR = re.compile(r'\b(?:jackets?|coats?|parkas?|outerwear)\b')
BARBOUR_ACCESSORIES = re.compile(
    r'\b(?:hats?|beanies?|caps?|scarfs?|scarves|gloves?|mittens?|snoods?|'
    r'bags?|backpacks?|wallets?|belts?|hoods?|liners?|linings?|gilets?|vests?|'
    r'boots?|shoes?|shirts?|jumpers?|knitwear|trousers|shorts|dogs?|kids?|'
    r'children|boys|girls|junior)\b'
)
BARBOUR_DEFECT = (
    r'holes?|tears?|rips?|stains?|staining|mould|mold|damage[d]?|faulty|broken|'
    r'delamination|torn|ripped|fraying|frayed|repairs?|patched|'
    r'needs? (?:a )?rewax(?:ing)?|missing (?:zip|zipper|buttons?|studs?)'
)
BRANDS = {'patagonia': PATAGONIA, 'barbour': BARBOUR}
PRIORITY = {'h2no', 'spey', 'transport', 'bedale', 'beaufort', 'retro x',
            'nano puff', 'triolet', 'torrentshell', 'ski jacket', 'micro puff'}


def preset():
    return [{'query': f'{brand} {term}', 'max_price_minor': limit * 100, 'jackets': True}
            for brand, terms in BRANDS.items() for term, limit in terms.items()]


def normalize(text):
    words = ' '.join(re.findall(r'[a-z0-9]+', text.lower()))
    for pattern, replacement in [
        ('patigonia|patagona|patogonia', 'patagonia'), ('barbor|babour', 'barbour'),
        ('h ?2 ?n[o0]', 'h2no'), ('goretex', 'gore tex'), ('retrox', 'retro x'),
        ('nanopuff', 'nano puff'), ('micropuff', 'micro puff'),
        ('torrent shell', 'torrentshell'), ('waxed', 'wax'),
    ]:
        words = re.sub(r'\b(?:' + pattern + r')\b', replacement, words)
    return words


def barbour_model(listing):
    title = normalize(listing.get('title') or '')
    category = normalize(listing.get('category') or '')
    brand = normalize(listing.get('brand') or '')
    if 'barbour' not in f'{title} {brand}'.split():
        return None
    # A jacket may include its detachable hood or liner.
    item_title = re.sub(r'\b(?:with|including) (?:a )?(?:detachable )?(?:hood|liner)\b', '', title)
    if BARBOUR_ACCESSORIES.search(item_title) or BARBOUR_ACCESSORIES.search(category):
        return None
    if not BARBOUR_OUTERWEAR.search(f'{title} {category}'):
        return None
    description = normalize(listing.get('description') or '')
    if re.search(r'\b(?:vintage|vntg|80s|90s|1980s|1990s)\b', f'{title} {description}'):
        return None
    # Keep punctuation so "no holes, minor staining" only negates holes.
    details = f"{listing.get('title') or ''}. {listing.get('description') or ''}".casefold()
    details = re.sub(rf'\b(?:no|without|free of) (?:{BARBOUR_DEFECT})(?: (?:or|and) (?:{BARBOUR_DEFECT}))*\b',
                     '', details)
    if re.search(rf'\b(?:{BARBOUR_DEFECT})\b', details):
        return None
    for model in BARBOUR_MODELS:
        if model in title.split():
            if model in {'international', 'harrington'} and 'wax' not in title.split():
                continue
            return model
    return None


def evaluate(listing, watch):
    brand, term = normalize(watch['query']).split(' ', 1)
    fields = ('title', 'brand', 'description', 'condition', 'category', 'size')
    raw = ' '.join(str(listing.get(k) or '') for k in fields).lower()
    text = normalize(raw)
    text = re.sub(r'\b(?:no|not|without) (?:damage[d]?|broken|rips|tears|holes|delamination)\b', '', text)
    words = set(text.split())
    if brand == 'barbour':
        model = barbour_model(listing)
        if not model or term != model:
            return None
        price = listing.get('priceMinor')
        if isinstance(price, (int, float)) and price > BARBOUR[model] * 100:
            return None
        preferred_colour = bool(words & {'sage', 'olive', 'black', 'navy', 'cream'})
        score = 60 + (25 if model in PRIORITY else 10) + 5 * preferred_colour
        return model, score
    if brand not in words or not set(term.split()).issubset(words):
        return None
    title = normalize(listing.get('title') or '')
    if re.search(r'\b(?:liner|hood|belt|zip pull)$', title) and not re.search(
            r'\b(?:with|including|jacket|coat)\b', title):
        return None
    if words & set('kids kid children child junior baby toddler boys girls gilet vest sleeveless '
                   'bag backpack hat scarf gloves trousers pants shorts dogs dog liners '
                   'damage damaged faulty broken torn ripped holes delamination delaminating mould'.split()):
        return None
    if re.search(r'\b(?:hood only|hoods|spares|needs repair|for repair|zip pull only)\b', text):
        return None
    vintage = bool(words & {'vintage', 'vntg', '80s', '90s', '1980s', '1990s'})
    if brand == 'patagonia':
        if 'better sweater' in text or (vintage and words & {'fleece', 'synchilla', 'pile', 'retro'}):
            return None
        if 'nano puff' not in text and 'micro puff' not in text:
            if re.search(r'\b(?:puff\w*|down (?:sweater|jacket|coat|parka|filled)|duvet|padded|das parka)\b', text):
                return None

    # Prefer identified models over generic searches, even on a broad result page.
    models = [t for t in BRANDS[brand] if t not in {'jacket', 'wax', 'waxed', 'waterproof'}
              and f' {t} ' in f' {text} ']
    model = next((t for t in models if t in PRIORITY), models[0] if models else term)
    cap = BRANDS[brand][model]
    if model == 'nano puff' and re.search(r'\bnanopuff\b', raw):
        cap = PATAGONIA['nanopuff']
    price = listing.get('priceMinor')
    if isinstance(price, (int, float)) and price > cap * 100:
        return None
    colour = bool(words & {'sage', 'olive', 'black', 'navy', 'cream'})
    score = 60 + (25 if model in PRIORITY else 10) + 5 * colour
    if vintage and 'shell' in words:
        score += 5
    return model, score


def estimate(model, price_minor):
    # Illustrative resale scenarios based on buying tiers, not sold-listing data.
    resale = 100 if model in PRIORITY else 80
    profit = resale - price_minor / 100 - 10
    label = {'h2no': 'H2NO', 'gore tex': 'GORE-TEX'}.get(model, model.title())
    return (f'{label} | Est. profit £{profit:.2f} if sold for £{resale} '
            '(£10 assumed costs)')


def typo_search(watches):
    """Try one extra brand spelling each cycle without using saved slots."""
    from secrets import choice
    patagonia = [w for w in watches if w['query'].split()[0] == 'patagonia']
    if patagonia:
        return {'query': choice(['patigonia', 'patagona']), 'jackets': True,
                'max_price_minor': max(w['max_price_minor'] for w in patagonia)}
