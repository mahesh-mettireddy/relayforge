"""Token estimation (CONTEXT_ENGINE section 14, SPK-07).

The estimate is local, deterministic and documented. It is a heuristic, not a provider count, and it is
not a guaranteed upper bound: `RF_UTF8_BYTES_DIV3_V1` charges one token per 3 UTF-8 bytes (rounded up).
English prose averages about 4 bytes per token, so it usually over-counts. Text a tokenizer splits finely
(digits, symbols, dense JSON, some scripts) and the provider's own message framing can need more tokens
than the estimate. The safety margin of the allocation covers part of that, and a call is settled from
provider-reported usage, or at the reserved amount when usage is unknown. The error against provider counts
is measured by `scripts/eval/token_calibration` in the trusted ci-eval job
(docs/evidence/token-calibration.md). Until a real provider reports usage no actual figure exists and none
is invented.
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
