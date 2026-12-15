from datetime import datetime, timedelta
import unittest

from iaces.ml.benchmark_weee import longest_window, read_samples


class WEEESampleChecks(unittest.TestCase):
    def test_stage_window_uses_absolute_time_and_keeps_gaps(self):
        start = datetime(2021, 12, 1, 11, 0)
        rows = [
            {'Time': (start + timedelta(seconds=offset)).isoformat(), 'Time[s]': '1',
             'VO2[mL/min]': oxygen, 'HR[bpm]': '100'}
            for offset, oxygen in [(-1, '600'), (0, '1000'), (1, 'nan'), (2, '1100'), (3, '1200'), (4, '1300')]
        ]
        samples = read_samples(rows)
        self.assertEqual(longest_window(samples, start, start + timedelta(seconds=4)), [(1100., 100.), (1200., 100.)])
