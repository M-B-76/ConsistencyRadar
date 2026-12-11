# Evaluation

Detection quality is measured on three labelled datasets. False positives
matter as much as misses: a reviewer who keeps dismissing noise stops trusting
the tool.

## Datasets

| Dataset | Cases | What it tests |
|---|---|---|
| `evaluation/datasets/contradictions.json` | 36 two-document cases | Direct numeric conflicts, paraphrases, units, versions, dates, documentation drift, requirement vs. implementation, compliance, and 14 false-positive traps |
| `evaluation/datasets/contradictions_holdout.json` | 16 cases | Written after the rules were designed and never used to tune them, to check that gains generalise |
| `evaluation/datasets/long_documents.json` | 5 multi-paragraph cases, 20 labelled conflicts | Two long single documents written for manual testing (an employee handbook and an annual report, each contradicting itself) and three realistic multi-document sets, with labelled conflicting sentence pairs, "acceptable" pairs, and unsupported claims |

## Running

```bash
python evaluation/scripts/run_benchmark.py                          # rules only, offline
python evaluation/scripts/run_benchmark.py --provider ollama        # rules + LLM
python evaluation/scripts/run_benchmark.py --dataset evaluation/datasets/contradictions_holdout.json
python evaluation/scripts/run_long_eval.py                          # full pipeline, needs the LLM host
python evaluation/scripts/run_scale_test.py --sizes 500 1500 3000   # pipeline cost at scale
```

CI runs the rule-based benchmarks with quality gates (`--min-f1 0.80
--max-fpr 0`): a change that adds a false positive or loses recall fails the
build. Recorded results are in `evaluation/benchmarks/`.

## Short-case results

| | Accuracy | Precision | Recall | False-positive rate |
|---|---|---|---|---|
| Rules only, main set | 83% | 100% | 73% | 0% |
| Rules only, held-out set | 88% | 100% | 78% | 0% |
| Rules + qwen2.5:7b, main set | 97% | 96% | 100% | 7% (1 of 14 traps) |
| Rules + qwen2.5:7b, held-out set | 100% | 100% | 100% | 0% |

The rules never raise a false alarm on these sets; the LLM adds paraphrases,
statements without numbers, and implementation drift. The remaining LLM false
positive is a pair of compatible temperature bounds ("shut down above 75°C"
vs. "maximum operating temperature 70°C").

How the LLM results were reached:

| Change | Effect |
|---|---|
| Rules + LLM, first version | 72% accuracy, 43% false-positive rate |
| Rules decide every pair they can evaluate; stricter prompt | false positives on unit/bound traps disappear |
| LLM claim extraction (sentences without numbers) | recall 82% → 100% |
| Sentence numbers instead of copied text for extraction | no lost claims, about 12 s per case instead of 14 s |
| Claims about different environments are not compared | false-positive rate 14% → 7% |

## Long documents

Scored per sentence pair: a finding is a **hit** when its two claims are a
labelled conflict, **acceptable** when it is a defensible but unlabelled pair
(ambiguous, or involving a summary sentence), and a **false alarm** otherwise.
Precision = hits / (hits + false alarms); recall = labelled conflicts found.

| | Conflicts found | Hits | Acceptable | False alarms | Precision | Time |
|---|---|---|---|---|---|---|
| Baseline prompt (`long-baseline.json`) | 19 / 20 | 19 | 25 | 21 | 47.5% | 37 min |
| Current (`long-prompt-v2.json`) | 18 / 20 | 18 | 12 | 18 | 50.0% | 40 min |

The current version uses a comparison prompt that treats different
environments, tiers, regions, and time periods, and consistent or restating
claims, as unrelated, and must name both sides of a conflict. It also skips
summary sentences ("This means that...", "In summary, ..."). Reviewers see 48
findings instead of 65. One more labelled conflict was missed in the annual
report; with a 7B model at temperature 0 a single pair can flip between runs,
so this is within run-to-run variation, but it is recorded as is.

Unsupported-claim detection found 3 of 4 labelled unsupported claims (for
example "supports 50,000 concurrent users" against a load test that stopped at
8,000), with 3 false flags across the five cases.

What the remaining false alarms look like:

- **Claims that complement each other** ("Economy class is required for
  flights shorter than six hours" vs. "Business class may be booked for
  flights of six hours or longer"): the model reads conditions as conflicts.
- **Different metrics about the same system** (a per-client rate limit vs.
  platform peak throughput; load-test error rates vs. monthly availability).
- **Real documents that restate themselves**: the annual report repeats the
  EU-only claim several ways, and the model pairs the repetitions.

These are the limits of a 7B model on a partly GPU-resident host. A larger
model, or a second "verify" pass on HIGH findings, are the next options; both
cost time on the current hardware (about 10 s per comparison).

## Speed

Long documents take 5–11 minutes per case on the development host (one GPU
holding part of qwen2.5:7b, about 10 tokens/s). Claim extraction is batched
for embeddings; comparisons are sequential. Runs can be cancelled, resumed
(cached decisions are reused), or executed by separate workers.
