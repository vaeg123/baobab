import pytest

from baobab.billing import EURO_COUNTRY_CODES, currency_for_country, price_for_plan


@pytest.mark.parametrize("country", ["FR", "BE", "DE", "ES", "IT", "PT", "BG", "MC", "XK", "RE"])
def test_euro_countries_are_billed_in_eur(country):
    assert country in EURO_COUNTRY_CODES
    assert currency_for_country(country) == "EUR"


@pytest.mark.parametrize("country", ["CI", "SN", "BF", "BJ", "TG"])
def test_xof_markets_are_billed_in_xof(country):
    assert currency_for_country(country) == "XOF"


@pytest.mark.parametrize("country", ["CM", "GA", "CG", "TD", "CF", "GQ"])
def test_cemac_markets_are_billed_in_xaf(country):
    assert currency_for_country(country) == "XAF"


@pytest.mark.parametrize("country", ["US", "GB", "CH", "MA", "NG", "ZA"])
def test_other_international_markets_use_usd_fallback(country):
    assert currency_for_country(country) == "USD"


def test_eur_stripe_amount_is_expressed_in_cents():
    assert price_for_plan("basic", "FR") == {
        "amount": 39,
        "amount_minor": 3900,
        "currency": "EUR",
        "country_code": "FR",
    }
    assert price_for_plan("premium", "DE")["amount_minor"] == 9900


def test_xof_stripe_amount_is_zero_decimal():
    assert price_for_plan("basic", "CI")["amount_minor"] == 5000
    assert price_for_plan("premium", "SN")["amount_minor"] == 10000


def test_xaf_is_zero_decimal_and_usd_uses_cents():
    assert price_for_plan("basic", "CM")["amount_minor"] == 5000
    assert price_for_plan("basic", "US")["amount_minor"] == 4500


def test_legacy_unlimited_plan_is_priced_as_premium():
    # Espaces anciens enregistrés avec plan="unlimited" (accès offert).
    assert price_for_plan("unlimited", "FR")["amount"] == price_for_plan("premium", "FR")["amount"]
    assert price_for_plan("unlimited", "CI")["currency"] == "XOF"


def test_cfa_prices_are_displayed_in_fcfa_for_both_zones():
    from baobab.billing import format_price, price_for_plan

    assert price_for_plan("premium", "CM")["currency"] == "XAF"
    assert price_for_plan("premium", "SN")["currency"] == "XOF"
    assert format_price(10_000, "XAF") == "10 000 FCFA"
    assert format_price(5_000, "XOF") == "5 000 FCFA"
