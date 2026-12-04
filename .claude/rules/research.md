---
paths:
  - "research/**"
  - "strategies/**"
  - "strategies_engine.py"
  - "forward/**"
---
# Research standards (added Dec 1 2026)

Evidence, strongest first:
1. Blind forward test (forward/): rules frozen before the data arrived.
2. Permutation test that repeats the same choice of settings on shuffled history (template: research/ratio/permutation.py).
3. Perturbation or plateau test: nudge every setting, add noise (template: research/ratio/perturb.py).
4. A plain backtest or history replay. Never enough on its own.

Before calling a rule "works":
- Plateau: nearby settings must work too. If only one exact value works, treat it as luck. Use a value from the middle
  of the plateau, not the peak.
- Permutation: shuffle the series' moves (same start, end and moves; order destroyed), score each shuffled path, and
  report p = (1 + shuffled paths at least as good) / (1 + shuffles). If the settings were picked after seeing the chart,
  pick the best settings on every shuffled path too.
- Beating "do nothing" is not evidence by itself. Check what shuffled history scores: the ratio bands ended above
  1 oz of gold on 93% of shuffled 2012-2026 weekly histories (research/ratio/permutation_results.json).
- A pass means "not pure noise", not "profitable after costs". Use the same costs in real and shuffled runs
  (ETF 0.25% per conversion, physical bars about 7%).
- Count the tries. List every variant tested in the results JSON. With N variants on the same data, expect about
  N x 5% to pass a 5% test by luck. Overlapping windows are not independent evidence.
- Say how many trades or independent episodes a result rests on. Under about 20, a pass is weak and a fail is
  informative.
- Never use the forward-test period to choose between rules. New rule versions get a new start date.
- Judge paper and forward results by number of trades, not calendar time.

Conventions:
- One script per question; results JSON beside it with the same stem; fixed random seed; data range in the docstring.
- Every number quoted in chat or in the playbook names the script and results file it came from.
- Claude does the judgement; code does the arithmetic.
