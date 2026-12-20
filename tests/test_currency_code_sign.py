"""Currency signs in code tokens are spelled literally."""

import pytest

from punt_vox.daemon.speech._currency_code_sign import CodeCurrencySign


@pytest.mark.parametrize(
    ("token", "spoken"),
    [
        ("$5", "dollar sign 5"),
        ("-$5", "minus dollar sign 5"),
        ("x$5", "x dollar sign 5"),
        ("value", "value"),
    ],
)
def test_code_signs_are_spelled(token: str, spoken: str) -> None:
    assert CodeCurrencySign(token).spoken() == spoken
