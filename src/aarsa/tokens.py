"""Explicit provider-aware input estimation. A tokenizer is not a billing oracle."""
from functools import lru_cache

@lru_cache(maxsize=16)
def _encoding(name):
    try:
        import tiktoken
    except ImportError as exc:
        raise ValueError("install aarsa[tokenizers] to use tiktoken encodings") from exc
    return tiktoken.get_encoding(name)

def estimator(config,ratio=None):
    overhead = config.request_overhead_tokens
    if config.tokenizer == "calibrated" and ratio is not None:
        import math
        return lambda text: math.ceil(len(text.encode("utf-8"))*ratio)+overhead
    if config.tokenizer in ("bytes","calibrated"):
        return lambda text: len(text.encode("utf-8")) + overhead
    enc = _encoding(config.tokenizer.split(":", 1)[1])
    return lambda text: len(enc.encode_ordinary(text)) + overhead

def context_limits(config, provider):
    maximum = config.context.max_tokens
    if provider.context_window is not None:
        maximum = min(maximum, provider.context_window - config.budget.output_tokens)
    return min(config.context.initial_tokens, maximum), maximum
