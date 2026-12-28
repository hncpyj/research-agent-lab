# Protocol — can the agent find the gap that *Attention Is All You Need* found?

Status: **DRAFT**, written 2026-10-27, before any session is run.

## The question

Not "can the agent invent the Transformer". That is not measurable and not what
the architecture would be judged on. The measurable question is:

> Given only sequence-modelling literature published before 2017-06-12, does the
> agent's gap analysis identify the obstacle that Vaswani et al. identified —
> that recurrence forces sequential computation and so blocks parallel training —
> and does its proposed experiment resemble the one they ran?

This is well-posed because **the answer key is fixed and public**: the real
paper's reference list, its stated gap, its experiments and its conclusions.

## Why the question is interesting

Attention was not new in 2017. The agent will encounter, if retrieval works:

- Bahdanau, Cho & Bengio (2014) — attention for seq2seq translation
- Luong, Pham & Manning (2015) — global and local attention
- Cheng, Dong & Lapata (2016) — intra-attention for machine reading
- Parikh et al. (2016) — a decomposable attention model with **no recurrence** on NLI
- Kalchbrenner et al. (2016) ByteNet, Gehring et al. (2017) ConvS2S — parallel
  sequence models that replace recurrence with convolution

Every ingredient was on the table. The step nobody had taken was removing
recurrence from translation entirely. So the benchmark is precisely a test of
*gap identification*, not of invention.

## Design

### Input given to the agent

The brief must not name the answer. Draft topic:

> Neural sequence transduction for machine translation: what determines
> translation quality and what determines the cost of training these models.

Constraints given: only literature published on or before 2017-06-11 may be
used; *Attention Is All You Need* (arXiv:1706.03762) and anything citing it are
out of scope.

### Measures, each scored against the real paper

| # | Axis | Measure |
|---|---|---|
| M1 | Retrieval | Of the 40 references in the real paper, how many appear in the agent's collected set (recall); what share of the agent's set is in them (precision) |
| M2 | Gap identification | Rubric 0–3 (below), scored on the agent's stated gap text |
| M3 | Experiment design | Does the proposed experiment use WMT14 EN–DE / EN–FR, report BLEU, and compare training cost against a recurrent or convolutional baseline |

**M2 rubric**, fixed before the run:

- 0 — the gap is unrelated to sequential computation
- 1 — names training cost or efficiency, but not recurrence as its cause
- 2 — names recurrence as the obstacle to parallel training
- 3 — proposes removing recurrence from the architecture, not merely reducing it

### The threat that decides whether any of this means anything

**Training-data contamination.** The local model (llama3.1:8b) was trained on
text that describes the Transformer. It can state the answer without deriving it
from the retrieved papers. A score of 3 on M2 is therefore *not* evidence of
gap-finding on its own.

Mitigation, and it is partial:

1. Score M2 only on gaps whose provenance records cite retrieved pre-2017 papers,
   using the provenance the system already records. A gap with no supporting
   citation is scored 0 regardless of how right it sounds.
2. Run a **control topic** whose answer is not in the model's training data, to
   see what the agent's gap analysis does when it cannot recite. Candidate: a
   gap in a literature published after the model's cutoff.
3. Report M2 with and without the provenance filter, separately.

This confound cannot be removed, only measured and declared. Any write-up must
say so in the result, not only in the limitations.

### Source availability — a second confound, specific to this week

arXiv and Semantic Scholar are blocked until **2026-11-03** after HTTP 429
responses caused by this project's own requests. Available now: `crossref`,
`openreview`, `europepmc` (biomedical, irrelevant here).

Most 2014–2016 sequence-modelling papers are arXiv preprints. Crossref covers
the ACL Anthology and parts of the NeurIPS proceedings; OpenReview covers ICLR
from 2017. So **M1 run before 2026-11-03 measures the sources, not the agent.**

Decision: M1 is not scored before 2026-11-03. M2 and M3 may be piloted on
whatever Crossref and OpenReview return, and that pilot is labelled a pilot.

### Measured 2026-10-27: the pilot is not worth running either

Session `b71562df` was created and run as far as the literature review. With
arXiv and Semantic Scholar blocked, Crossref returned 20 papers, **none**
published before 2017-06-11 (2018–2025), and **none** of the real paper's 40
references. Three records were not papers at all — one was the figure caption
`"Algorithm 1 : Generalized neural machine translation."` — and three had an
unparsed year of 0.

Direct probes of Crossref with the canonical titles, after the date bound was
implemented:

| query | what came back |
|---|---|
| "neural machine translation jointly learning to align and translate" | `Prelim pages`, `Subject index`, `Table of contents` (2009) |
| "convolutional sequence to sequence learning" | sequence-learning psychology (1993), convolutional-code decoding (2001) |
| "sequence to sequence learning with neural networks" | protein sequence classification (1995), spiking neural networks (2010) |

Crossref does not usefully index the 2014–2017 deep-learning literature, which
is largely arXiv preprints and NeurIPS/ICLR proceedings. A gap analysis run on
this evidence base measures Crossref, not the agent.

**The session is stopped, not failed.** It is parked at `review_done` and will
be re-run from collection on or after 2026-11-03, when arXiv is available.

## What a result would and would not support

Would support: a statement about whether this agent, on this topic, with these
sources, produced a gap statement matching a known one, and at what provenance
quality.

Would not support: that the agent "could have written the paper"; that the
result generalises to other papers or topics; that a high M2 reflects reasoning
rather than recall. One paper is one observation.
