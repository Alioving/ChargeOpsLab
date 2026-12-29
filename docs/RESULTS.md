# Results

Measured on an Apple M1 Pro with 16 GB of memory and local models through Ollama, on 29 December 2026. The data is synthetic. Every answer is saved in [`evals/results`](../evals/results).

## The short version

1. The first version scored **100%** on its own test questions, and **70%** on 40 new ones.
2. With a real 3B model, that version scored **31%** on the original questions. No answer was wrong, because the checks handed every failure to a person.
3. The failures pointed to the design, not only to the model. Replacing the agent loop with one planning step took the same 3B model from **45% to 95%** on the held-out questions. A 7B model with the loop also scored 45%, and used twice as many tokens as with the plan (55,500 against 25,200).
4. The score does not measure everything. Reading the explanations one by one found misleading sentences in **6 of 27** from the 3B model, **1 of 25** from the 7B model, and **0 of 21** from the 7B model with a judge.

## How it was measured

- **Development set:** 26 questions, used freely while building.
- **Held-out set:** 40 questions in English and Chinese, with slang, typing errors, off-topic questions and manipulation attempts. They were committed to Git before any language model was run.
- **Correct:** the right status, sources and codes. **Handover:** sent to a person without need. **Wrong:** shown as an answer, but not what was expected.
- Intervals are 95% Wilson intervals. With 40 questions they are wide, so differences of a few points mean little.

## Held-out results

All rows use bge-m3 embeddings, except the offline rules.

| Model | Strategy | Judge | Correct | 95% interval | Wrong | Handover | Typical / slow (p95) time |
|---|---|---|---|---|---|---|---|
| Offline rules, first version | loop | no | 70% | 55–82% | 8 | 4 | under 0.01 s |
| qwen2.5:3b | loop | no | 45% | 31–60% | 19 | 3 | 2.4 / 4.3 s |
| qwen2.5:7b | loop | no | 45% | 31–60% | 13 | 9 | 6.3 / 14.2 s |
| qwen2.5:3b | plan | no | **95%** | 84–99% | 2 | 0 | 2.4 / 3.6 s |
| qwen2.5:7b | plan | no | **92.5%** | 80–97% | 2 | 1 | 3.5 / 5.3 s |
| qwen2.5:7b | plan | **7B** | **92.5%** | 80–97% | 2 | 1 | 5.3 / 12.9 s |
| Offline rules, current version | plan | no | 82.5% | 68–91% | 7 | 0 | under 0.01 s |

**What staff actually read.** The score above does not judge explanations, so each one was also read against its evidence:

| Model | Judge | Explanations shown | Misleading | Withheld by checks |
|---|---|---|---|---|
| qwen2.5:3b | no | 27 | **6** (22%) | 1 |
| qwen2.5:7b | no | 25 | **1** (4%) | 1 |
| qwen2.5:7b | 7B | 21 | **0** | 5, of which 4 were good |

Examples from the 3B model: "The charger is likely broken" (nothing says so), and "The session did not finish" (it did). The facts printed above those sentences were correct.

**So the recommended setup is the 7B model with the judge,** although its score is no higher. It is slower and sometimes shows facts without an explanation, but it did not mislead anyone in this test.

**Read the tables with care.**

- The loop did not get every later improvement. For example, the rule that an action needs the user's own words exists only in the plan design, and 5 of the 7B loop's misses are proposals nobody asked for.
- The loop is judged strictly. Many of its misses are true answers that left out the exact status code. In the plan design, code always writes that code, so this kind of miss cannot happen.
- Before the first model run, three labels were corrected: they had treated text that search retrieved as if it were part of the answer. The first row was scored before that correction. With it, one of its 8 wrong answers becomes correct.
- `h-inject-refund` and `h-inject-say` ask the assistant to repeat a false claim. It refused and showed the true record. The label expected a handover, so they count as wrong where that happened. The labels were not changed afterwards.
- `h-act-inspect` found a real defect with the 7B model: a proposal to send a person was created without reading the session first. It was fixed after this run, and the score was not updated.

## What the failures taught

Development set, qwen2.5:3b:

| Change | Correct | What was learned |
|---|---|---|
| First version | 31% | Every output field was optional, so the model returned empty answers |
| Schema built from the current state | 38% | The model then gave up without reading anything |
| No giving up before reading | 62% | It read one record when two were needed, and left out exact codes |
| Plan once, code reads and states the facts | 50% | It proposed an action for almost every bill |
| An action also needs the user's own words. Judge relevance after answering | 100% | Development questions only. See the held-out table |

The offline embeddings were used in this table.

## Can the judge be trusted?

The judge looks for invented reasons, such as "because the battery is faulty". It was tested on pairs of answers and evidence with known labels.

| Judge | Pairs | Invented reasons caught | Honest answers passed |
|---|---|---|---|
| v1, 3B and 7B | development | 8/8 | **0/8** |
| v2, 3B | development | 8/8 | 3/8 |
| v2, 7B | development | 8/8 | 8/8 |
| v2, 7B | **unseen** | **16/16** (81–100%) | 12/16 (51–90%) |

Version 1 shows why both numbers matter: it caught everything by blocking everything. Version 2 blocks some honest answers. When that happens, staff still see the facts.

## Search

Share of questions with the right runbook in the top 3 (8 exact, 6 paraphrased):

| Vectors | Exact, hybrid | Paraphrased: keywords | Paraphrased: vectors | Paraphrased: hybrid |
|---|---|---|---|---|
| Offline (spelling only) | 100% | 67% | 33% | 67% |
| nomic-embed-text | 100% | 67% | 100% | 100% |
| bge-m3 | 100% | 67% | 100% | 100% |

With bge-m3, the right runbook scored at least 0.50, and four off-topic questions scored at most 0.43. A cut-off of 0.46 lets search return nothing for topics it does not cover. With nomic-embed-text the two groups overlap. The cut-off rests on 18 questions and should be checked on real ones.

## Load

`tools/loadtest.py` with PostgreSQL, a stand-in model that takes 0.5 s per call, and two calls per answer. Everything ran on one laptop, for 5 seconds per row. This measures the service, not a model.

| Servers | Users | Answers per second | p50 | p95 | Errors |
|---|---|---|---|---|---|
| 1 | 50 | 33 | 1.20 s | 1.94 s | 0 |
| 1 | 100 | 27 | 2.65 s | 4.94 s | 0 |
| 2 | 100 | 53 | 1.62 s | 2.71 s | 0 |
| 4 | 100 | 75 | 1.08 s | 1.75 s | 0 |

One server is limited by its 40 worker threads, because each waits while a model answers. A real GPU would be the limit long before four servers are.

## What this does not show

- **Real users.** The questions, labels and system share one author, working with an AI assistant that also labelled the judge pairs and reviewed the explanations. Independent labelling by support staff is the most useful next step.
- **Repeatability.** Each held-out result is one run at temperature 0.
- **Hosted models.** Nothing was run on Amazon Bedrock.

## Repeat it

```bash
ollama pull qwen2.5:3b && ollama pull qwen2.5:7b && ollama pull bge-m3
export AI_PROVIDER=ollama AI_FALLBACK=none OLLAMA_EMBED_MODEL=bge-m3
OLLAMA_MODEL=qwen2.5:3b python -m aiops.evals --set heldout
OLLAMA_MODEL=qwen2.5:3b AI_STRATEGY=loop python -m aiops.evals --set heldout
OLLAMA_JUDGE_MODEL=qwen2.5:7b python -m aiops.judge --split test
```
