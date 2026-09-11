import unittest
from datetime import datetime, timedelta
from types import SimpleNamespace
from diagnostics.score_components import COMPONENTS, analyze, bands, finite, stats


def row(token='a', minute=0, **overrides):
    data = dict(token_address=token, pair_address='pair', detected_at=datetime(2026, 1, 1) + timedelta(minutes=minute),
                entry_price_usd=1., entry_quality='CLEAN', data_confidence='HIGH')
    data.update({c: 50. for c in COMPONENTS})
    for h in ('15m', '1h', '6h', '24h'):
        data.update({'status_'+h: 'COMPLETED', 'price_'+h: 1., 'return_'+h+'_percent': 0.})
    data.update(overrides)
    return SimpleNamespace(**data)


class DiagnosticsTests(unittest.TestCase):
    def test_first_is_not_first_completed_or_first_clean(self):
        rows = [row(entry_quality='POOR', status_1h='MISSED', price_1h=None, return_1h_percent=None), row(minute=31)]
        result = analyze(rows, datetime(2026, 1, 3))['cohorts']
        self.assertEqual(result['A_all']['overall']['n'], 1)
        self.assertEqual(result['C_first']['overall']['n'], 0)
        self.assertEqual(result['D_first_clean_high']['eligible'], 0)

    def test_cooldown_last_retained_and_exact_boundary(self):
        result = analyze([row(minute=m) for m in (0, 20, 30, 45, 60)], datetime(2026, 1, 3))
        self.assertEqual((result['deduplicated'], result['duplicates']), (3, 2))

    def test_ties_and_missing_outcomes(self):
        rows = [row(str(i), safety_score=0 if i < 8 else 100) for i in range(10)]
        rows[-1].status_1h = 'MISSED'
        groups = bands(rows, 'safety_score')
        self.assertEqual([(g['eligible'], g['n']) for g in groups], [(8, 8), (2, 1)])

    def test_thresholds(self):
        result = stats([row(str(i), return_1h_percent=v) for i, v in enumerate([-50, 0, 50, 100])])
        self.assertEqual((result['win'], result['loss50'], result['gain50']), (50, 25, 50))
        self.assertFalse(finite(float('nan')))
        self.assertFalse(finite(float('inf')))

    def test_invalid_first_not_replaced(self):
        result = analyze([row(pair_address=None), row(minute=31)], datetime(2026, 1, 3))
        self.assertEqual(result['cohorts']['C_first']['eligible'], 0)
        self.assertEqual(result['invalid_entries'], 1)

    def test_inconsistent_completed_excluded(self):
        result = analyze([row(return_1h_percent=50)], datetime(2026, 1, 3))
        self.assertEqual(result['cohorts']['A_all']['overall']['n'], 0)
        self.assertEqual(result['audit']['1h']['bad_completed_price_or_return'], 1)

if __name__ == '__main__':
    unittest.main()
