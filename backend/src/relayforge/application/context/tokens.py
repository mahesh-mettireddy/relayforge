"""Token estimation (CONTEXT_ENGINE section 14, SPK-07).

The estimate is local, deterministic and documented. It is a conservative upper bound, not a provider count:
`RF_UTF8_BYTES_DIV3_V1` charges one token per 3 UTF-8 bytes (rounded up). English prose averages about 4 bytes
per token, so the estimate over-counts on purpose and the safety margin absorbs the rest. The estimator error
against provider-reported counts is measured from the ledger once a real provider reports usage. Until then no
actual figure exists and none is invented.
"""

from __future__ import annotations

from collections.abc import Callable

STRATEGY_BYTES_DIV3 = "RF_UTF8_BYTES_DIV3_V1"
_BYTES_PER_TOKEN = 3


class UnsupportedTokenizer(ValueError):
    """The model profile names an estimation strategy this build does not implement."""


def estimate_bytes_div3(text: str) -> int:
    return -(-len(text.encode("utf-8")) // _BYTES_PER_TOKEN)


_STRATEGIES: dict[str, Callable[[str], int]] = {STRATEGY_BYTES_DIV3: estimate_bytes_div3}


def estimator_for(strategy: str) -> Callable[[str], int]:
    try:
        return _STRATEGIES[strategy]
    except KeyError:
        raise UnsupportedTokenizer(f"tokenizer strategy {strategy!r} is not implemented") from None
