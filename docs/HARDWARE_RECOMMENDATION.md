# Hardware recommendation for UNIIMENTE's first persistent computational body

**Status: recommendation, not a purchase.** No machine has been bought, and this document assumes none has.

**The question.** What is the cheapest setup that gives the most useful intelligence per unit of capital, computation, risk and human attention? Loyalty to local models is not a criterion.

**Bottom line:**
- **Do not buy hardware yet.** Run the portable runtime on hardware that already exists (this container or the founder's current computer).
- Use the measured local model only where it has proved itself.
- Use a stronger model only where the founder has placed it explicitly in the chain.
- Buy only when the decision rule below is met. It is written so that a benchmark result, not a preference, triggers the purchase.

Everything that must move is already hardware-independent: the ledger, identity, pending missions and constitution hash (`src/swarm/portable.py`), plus the supervisor and installers. A later machine is a `portable import` away.

## 1. What was measured (this container, 2026-12-15)

**Host:**
- **CPU:** 4 vCPU Intel Xeon @ 2.30 GHz (AVX-512, AVX2, FMA), no GPU (`nvidia-smi` absent, no `/dev/nvidia*`).
- **Memory:** 16,473,200 kB RAM (`/proc/meminfo` MemTotal; 15.8 GB available at start).
- **Disk:** 252 GB total, 58 GB free.

**Runtime:**
- `ollama` is not installed (`which ollama` → exit 1).
- `llama-cpp-python[server]==0.3.16` was installed from PyPI and compiled in 68 s.
- GGUF weights came from huggingface.co (reachable through the proxy):

| Model | File | Size | sha256 |
|---|---|---|---|
| Qwen2.5-1.5B-Instruct | `Qwen/Qwen2.5-1.5B-Instruct-GGUF` q4_k_m | 1,117,320,736 B | `6a1a2eb6…407e` |
| Qwen3-4B | `Qwen/Qwen3-4B-GGUF` Q4_K_M | 2,497,280,256 B | `7485fe6f…fdf5` |

The server ran on `127.0.0.1` with `n_ctx 8192` and 4 threads, and was called through the unchanged `LocalClient` (loopback, no proxy, no credentials).

### Throughput (server's own `llama_perf` counters, averaged over every call)

| Model | Prompt processing | Generation | Calls averaged |
|---|---|---|---|
| Qwen2.5-1.5B q4_k_m | 134 tok/s | 9.8 tok/s | 53 |
| Qwen3-4B Q4_K_M | 53 tok/s | 5.0 tok/s | 26 |

### Benchmark (`python -m src.swarm.benchmark`; raw reports in `docs/benchmarks/`)

The benchmark uses seeded scenarios with known ground truth (GO / KILL / REWORK / HOLD), all judged by the same governor. Evidence integrity is the fraction of cited URLs that appeared in the model's input.

| Config | Model | n | Accuracy | Evidence integrity | Calls | Failures | Wall | Mean call | Server peak RSS |
|---|---|---|---|---|---|---|---|---|---|
| deterministic (no model) | none | 8 | 0.50 | n/a | 0 | 0 | 0 s | 0 | 0 |
| pipeline | Qwen2.5-1.5B, `json_object` (as `LocalClient` ships) | 8 | **0.00** | 1.00 | 18 | 14 schema failures; 7/8 missions BLOCKED | 574 s | 31.9 s | 3.5 GB |
| single call | Qwen2.5-1.5B, `json_object` | 8 | **0.00** | n/a | 1 | truncated at 1,536 tokens | 225 s | 225 s | 5.1 GB |
| pipeline | Qwen2.5-1.5B + schema-constrained decoding | 8 | 0.25 (KILLs everything) | 1.00 | 32 | 0 | 691 s | 21.6 s | 5.1 GB |
| single call | Qwen2.5-1.5B + schema | 8 | **0.00** | n/a | 1 | timed out at 300 s | 300 s | 300 s | 5.3 GB |
| deterministic | none | 4 | 0.50 | n/a | 0 | 0 | 0 s | 0 | 0 |
| pipeline | Qwen3-4B + schema | 4 | 0.75 | 1.00 | 24 | 0 | 1,273 s | 53 s (max 269 s) | 7.8 GB |
| single call | Qwen3-4B + schema | 4 | **1.00** | 1.00 | 1 | 0 (297 s, 3 s under the timeout) | 297 s | 297 s | 8.4 GB |

Harness RSS stayed at 31–33 MB. Model cost was $0.00 in fees, but the electricity and the machine are not free.

"Server peak RSS" is VmHWM of the server process, which includes memory-mapped weight pages. Use it as an upper bound on the RAM to reserve, not as the weights' size.

### Scripted controls (validate the harness; `docs/benchmarks/scripted-models.json`)

| Model behaviour | Pipeline accuracy | Single accuracy | Integrity | GO resting on unscouted evidence |
|---|---|---|---|---|
| honest | 1.00 | 1.00 | 1.00 | 0 |
| hallucinating (invents URLs, never refutes) | 0.25 | 0.25 | 0.00 | 8 of 8 |
| lazy (valid JSON, no work) | 0.50 | 0.50 | n/a | 0 |

### What the numbers say

1. **The small local models are not decision-grade on this CPU, and two configurations are worse than no model at all.** The 1.5B model never matched ground truth through the shipped `json_object` route. With schema-constrained decoding it refuted every idea, scoring 0.25, below the deterministic baseline's 0.50. Qwen3-4B was the first model to beat the baseline: 0.75 through the pipeline and 4/4 through one call. That is n=4, so the result is promising but not proof.
2. **Schema-constrained decoding is the cheapest real improvement.** With `json_object` only, 14 of 18 pipeline calls on the 1.5B model failed schema validation. With the schema passed to the server (llama.cpp dialect, `benchmark.schema_constrained`), failures were 0 on both models. This residual deficit is a few lines in `LocalClient` and costs nothing in hardware.
3. **Complexity has not yet earned its existence.**
   - On Qwen3-4B, one call (1 request, 297 s) beat the 8-role pipeline (24 requests, 1,273 s): 1.00 vs 0.75.
   - The pipeline's only miss was a red-team over-kill: it KILLed "Paid Ads Management Retainer", a REWORK.
   - On scripted models the pipeline and the single call tie in every row.
   - Until a benchmark shows the pipeline beating a single call on accuracy, it should be treated as a hypothesis, not an asset. Ideally this would use a strong model, larger n, and scenarios where adversarial review matters.
   - The single call carries a cost of its own. On this CPU it sits at the 300 s timeout and needs one large context. A faster machine removes that limit rather than the pipeline's.
4. **Evidence integrity depends on the client, not on the governor.**
   - `LocalClient` strips URLs the model never saw, so integrity was 1.00 for every real local run.
   - A client that invents sources (the scripted "hallucinating" model) turned all 8 scenarios into GOs, including a single-source idea, because the governor's two-source rule counts invented URLs.
   - Any non-local or web-enabled lineage needs the integrity hook described in `PORTABLE_RUNTIME.md` before its GOs are trusted.
5. **This CPU is too slow for the weekly cycle at 4B and above.**
   - A 4-opportunity cycle on Qwen3-4B takes about 8 calls × 4 opportunities × 53 s ≈ 28 min of model time, plus about 1 min for the scout (measured mean call time).
   - That fits a weekly schedule, so speed is not the binding constraint. Quality is.

### Not measured, and why

| Item | Why it was not measured |
|---|---|
| Any stronger model (Claude, or a 14B/32B local model) | No paid provider may be selected without the founder's explicit choice, and this session had no credentials. 14B Q4_K_M (9.0 GB) would fit in RAM, but at the measured 4B rate (5 tok/s) it would run at roughly 1.5–2 tok/s (estimate) and could not finish within the 300 s call timeout. |
| Agreement between the local model and a strong model | Requires the strong-model run above. |
| Useful mission outcomes (paid commitments) | No buyer test has been approved. The metric stays "verified net cash collected" and is 0 so far (`uat-intents.json`). |
| Apple silicon or GPU throughput | No such hardware here. The figures in §2 are labelled estimates. |

## 2. Options compared

Published figures are cited. Anything derived is marked **estimate**.

**Model memory (primary source: Qwen's official GGUF repositories on Hugging Face, file sizes via the HF API):**

| Model | Q4_K_M | Q8_0 |
|---|---|---|
| [Qwen3-8B](https://huggingface.co/Qwen/Qwen3-8B-GGUF) | 5.03 GB | 8.71 GB |
| [Qwen3-14B](https://huggingface.co/Qwen/Qwen3-14B-GGUF) | 9.00 GB | 15.7 GB |
| [Qwen3-32B](https://huggingface.co/Qwen/Qwen3-32B-GGUF) | 19.76 GB | 34.8 GB |
| [Qwen3-30B-A3B](https://huggingface.co/Qwen/Qwen3-30B-A3B-GGUF) (MoE, about 3B active) | 18.56 GB | 32.5 GB |

Add the KV cache: 224 MiB was measured for 1.5B at 8k context, and it grows with model width and context. Add about 2–3 GB of OS headroom as well.

| Option | Up-front cost | What it unlocks | Risks / limits |
|---|---|---|---|
| **A. Stay: this container or the existing computer, plus an explicit paid API chain** | $0 hardware. API (**estimate** from the repo's own `PRICES` in `src/swarm/model.py`, to be checked against the first invoice): a 4-opportunity pipeline is about 33 calls; with about 17 web-research calls at ~20k input tokens each, on Sonnet-class pricing that is about $1.5–2 per cycle, about $3–4 on Opus-class. Weekly, that is roughly $80–200 per year. | The strongest reasoning available today. Qwen3-4B runs locally as the free fallback in the chain. | Data leaves the machine. It needs the founder to opt in explicitly and needs the evidence-integrity hook. Its own outage is covered by failover. |
| **B. Mac mini, Apple silicon, unified memory** ([specs](https://www.apple.com/mac-mini/specs/)): M6 16 GB (153 GB/s), 24/32 GB (170 GB/s); M5 Pro 24/48/64 GB (307 GB/s); 155 W max continuous | M6 16 GB/256 GB $799, 16/512 $999, 24/512 $1,199; M5 Pro 24/512 $1,599 ([reseller list prices, OSU Tech Hub](https://techhub.osu.edu/shop/products/apple-mac-mini); apple.com's configurator did not render prices). 48/64 GB M5 Pro: price not confirmed. | 24 GB: Qwen3-14B Q4/Q8 comfortably. 32 GB: 30B-A3B Q4. 48–64 GB: 32B Q8. **Estimate** of the decode ceiling (bandwidth ÷ weight size): 14B Q4 on M6 is about 170/9 ≈ 19 tok/s at best; 32B Q4 on M5 Pro is about 307/19.8 ≈ 15 tok/s at best. Real figures land below these ceilings. | Quiet, low power, launchd job included. Memory cannot be upgraded later, so the tier must be chosen right the first time. |
| **C. Used workstation with a consumer GPU (RTX 3090, 24 GB)** | Card about $850–1,400 used in 2026 (secondary-market reports, e.g. [insiderllm](https://insiderllm.com/guides/used-rtx-3090-buying-guide/), [mindstudio](https://www.mindstudio.ai/blog/gpu-prices-3090-3060-local-llm)), plus a used host ($300–600, **estimate**) and a 750 W PSU ([NVIDIA: 350 W card, 750 W system](https://www.nvidia.com/en-us/geforce/graphics-cards/30-series/rtx-3090-3090ti/)). Total about $1,200–2,000 (**estimate**). | Fastest per dollar for models that fit in 24 GB VRAM: 14B Q8, or 32B Q4 with a short context. | About 350 W under load, plus noise and heat. Used parts carry no warranty. A 32B model at long context does not fit in 24 GB. The systemd timer is included. |

**Payback against option A at the current workload:** $1,199 ÷ ($80–200 per year) is about 6–15 years (**estimate**). At one cycle a week, owning hardware cannot be justified on cost. It becomes justifiable under one of these conditions:
- the workload rises roughly tenfold (daily cycles, more opportunities, RailScout returns);
- the founder requires data to stay on premises;
- a local model reaches decision parity, so the paid route can be retired.

## 3. Decision rule (buy only when all hold)

1. **Quality parity, measured.**
   - Run the benchmark with ≥24 scenario decisions (`--n 8`) on each of ≥3 weekly cycles, with the candidate local model and with the strong model the founder has explicitly chosen.
   - The candidate model must reach ≥90% decision agreement with the strong model (`benchmark.agreement`) and accuracy ≥ the strong model's minus 0.05.
   - It must have zero GO decisions resting on unscouted evidence and a schema-failure rate ≤2%.
   - It must beat the deterministic baseline by ≥0.25.
   - The candidate must be the model the new machine would actually run. Measure it on a rented or borrowed machine of the same class first, not by buying one.
2. **Economics.** The machine's price ≤ 3 × the measured annual API spend it replaces (≤3-year payback), or the founder records a data-residency requirement that overrides cost.
3. **Sizing from the measurement.** RAM or VRAM ≥ chosen model's file size + KV cache at the working context + 3 GB. With today's numbers:
   - Qwen3-14B Q4 needs ≥16 GB, so 24 GB is preferred.
   - 32B Q4 needs ≥24 GB of GPU or ≥32–48 GB unified.
   - Pick the smallest tier that passes rule 1. Do not buy headroom for models that have not passed.
4. **Complexity check.** If a single call matches the pipeline on that model, buy for the single-call workload, which needs a larger context and less throughput. The 8-role pipeline earns its extra calls only after it beats the single call.

## 4. What to do now (no purchase)

- Keep `UAT_MODEL_PROVIDER=local` with Qwen3-4B as the default local model on any machine with 8 GB or more free. Of the models measured, it is the only one that beat the no-model baseline. Retire the 1.5B model.
- Add schema-constrained decoding to `LocalClient`: pass the schema in `response_format`, in the llama.cpp/Ollama dialect. This is the measured fix for the 1.5B model's 78% schema-failure rate (14/18 calls) and costs nothing.
- If the founder wants decision-grade output before hardware, place the paid provider in the chain explicitly: `UAT_MODEL_CHAIN="anthropic:<model>, local:qwen3-4b"`. The order is the founder's choice. A key in the environment selects nothing.
- Each week, run the benchmark alongside the cycle so that rule 1 accumulates evidence.
- Install the supervisor (`deploy/install.sh`, not enabled until `--enable`) on whichever existing computer will host the body. If a machine is bought later, move it there with `python -m src.swarm.portable export|import`.
