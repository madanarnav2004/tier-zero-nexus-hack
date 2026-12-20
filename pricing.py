"""Value returned token counts at published list rates. Never infer a model."""
from decimal import Decimal
import json
from pathlib import Path

TABLE = json.loads(Path(__file__).with_name('pricing.json').read_text(), parse_float=Decimal)


def tokens(usage):
    if type(usage) is not dict:
        return None
    pairs = [('input_tokens', 'output_tokens'), ('prompt_tokens', 'completion_tokens')]
    values, cache = [], []
    for incoming, outgoing in pairs:
        if incoming in usage or outgoing in usage:
            values.append((usage.get(incoming),usage.get(outgoing)))
        details = usage.get(incoming+'_details') or {}
        if type(details) is not dict:
            return None
        if 'cached_tokens' in details:
            cache.append(details['cached_tokens'])
    for key in ('cached_tokens','cached_input_tokens','prompt_cache_hit_tokens'):
        if key in usage:
            cache.append(usage[key])
    if not values or any(type(n) is not int or not 0 <= n <= 10**9
                         for n in cache + [v for pair in values for v in pair]):
        return None
    first, out = values[0]
    total = usage.get('total_tokens',first+out)
    if (len(set(values)) != 1 or len(set(cache)) > 1 or type(total) is not int
            or total != first+out or first == 0 or out == 0 or cache and cache[0] > first):
        return None
    return first, cache[0] if cache else None, out


def picodollars(model, usage):
    """Integer arithmetic at 1e-12 USD. No guessing for missing cache data or aliases."""
    counts = tokens(usage)
    if not counts or counts[1] is None or type(model) is not str:
        return None
    for prefix in ('accounts/fireworks/models/', 'accounts/fireworks/routers/'):
        if model.startswith(prefix):
            model = model[len(prefix):]
            break
    rates = TABLE['rates'].get(model)
    if not rates:
        return None
    incoming,cached,out = counts
    return sum(int(rate*10**6)*count for rate,count in zip(rates,(incoming-cached,cached,out)))


def nanodollars(model, usage):
    cost = picodollars(model, usage)
    return None if cost is None else Decimal(cost) / 1000
