from django.test import SimpleTestCase

from billing.pricing import price_tiers

TIERS = [
    {"upto": 10_000, "rate_micros": 0},
    {"upto": 100_000, "rate_micros": 100_000},  # $0.001/unit
    {"upto": None, "rate_micros": 50_000},  # $0.0005/unit
]


class PriceTiersTests(SimpleTestCase):
    def test_usage_entirely_within_free_tier_produces_one_zero_cost_line_item(self):
        items = price_tiers(5_000, TIERS)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].amount_cents, 0)
        self.assertEqual(items[0].units, 5_000)

    def test_usage_spanning_all_three_tiers(self):
        # 10,000 free + 90,000 @ $0.001 + 50,000 @ $0.0005 = $0 + $90 + $25 = $115.00
        items = price_tiers(150_000, TIERS)
        self.assertEqual(len(items), 3)
        total = sum(i.amount_cents for i in items)
        self.assertEqual(total, 11_500)

    def test_usage_exactly_at_a_tier_boundary(self):
        items = price_tiers(10_000, TIERS)
        self.assertEqual(len(items), 1)  # exactly fills the free tier, no spillover
        self.assertEqual(items[0].amount_cents, 0)

    def test_zero_usage_produces_no_line_items(self):
        self.assertEqual(price_tiers(0, TIERS), [])

    def test_single_flat_rate_tier(self):
        flat = [{"upto": None, "rate_micros": 100_000}]  # $0.001/unit, no free tier
        items = price_tiers(1_000, flat)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].amount_cents, 100)  # 1000 units * $0.001 = $1.00

    def test_amount_rounds_to_nearest_cent_rather_than_drifting(self):
        # 3 units at 50,000 micro-cents/unit = 150,000 micro-cents = 1.5 cents,
        # which must round, not truncate or silently drop the remainder.
        odd_tiers = [{"upto": None, "rate_micros": 50_000}]
        items = price_tiers(3, odd_tiers)
        self.assertEqual(items[0].amount_cents, round(3 * 50_000 / 1_000_000))
