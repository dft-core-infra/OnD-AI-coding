import unittest

import benchmark
import gufo_serve


def report(samples, drafted=20, accepted=10):
    return {"results": {"c1": {
        "samples": samples,
        "stage": {
            "prefill_tokens_per_second": {"median": 100.0},
            "decode_tokens_per_second": {"median": 20.0},
        },
        "speculative": {"draftedTokens": drafted, "acceptedTokens": accepted},
    }}}


class BenchmarkTests(unittest.TestCase):
    def test_summary_uses_aggregate_draft_counts(self):
        samples = [{"cached_prompt_tokens": 0, "prefill_tokens": 100,
                    "completion_tokens": 50}]
        summary = benchmark.summarize(report(samples, 20, 7), 1)
        self.assertEqual(summary["draft_acceptance"], 0.35)
        self.assertEqual(summary["prefill_tokens_per_second_median"], 100)

    def test_rejects_cached_or_missing_draft_measurements(self):
        sample = {"cached_prompt_tokens": 1, "prefill_tokens": 100,
                  "completion_tokens": 50}
        with self.assertRaises(gufo_serve.GufoError):
            benchmark.summarize(report([sample]), 1)
        sample["cached_prompt_tokens"] = 0
        with self.assertRaises(gufo_serve.GufoError):
            benchmark.summarize(report([sample], 0, 0), 1)

    def test_workload_is_repeatable(self):
        self.assertEqual(benchmark.workload(), benchmark.workload())


if __name__ == "__main__":
    unittest.main()
