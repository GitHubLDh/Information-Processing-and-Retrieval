# Semantic retrieval: chunking, pooling, hybrid merging

*Draft report section. Quantitative results are provisional pending full
judging (see "State of the evaluation" below). Qualitative findings are
based on direct inspection of retrieved results and hold regardless of
judging progress.*

## Motivation

We want to find the films our keyword system can't reach: the ones whose
plots never use the words someone would actually type. Getting that right
depends on how we handle our documents. The embedding model we use reads
about 200 words before it stops, and our plots run to around 600 words on
average, so the way we cut the text up decides what the system can see at
all.

## Objectives

Three design questions, tested rather than assumed:

1. Is it better to cut plots into shorter pieces than to use the whole thing?
2. When a film matches in several passages, how should those scores become
   one?
3. What's the best way to mix the keyword results with the semantic ones?

## Design

We use `all-MiniLM-L6-v2`, a small sentence embedding model (384 numbers per
piece of text). Every film's plot and every review is cut into passages of
about 150 words, with 30 words of overlap so a sentence sitting on a
boundary still appears whole in one passage. Each passage is indexed
separately in its own Solr core (`movies_vec`), tagged with the id of the
film it came from.

A query is encoded with the same model and matched against the passages
with Solr's k-nearest-neighbour search. Because a query returns passages and
not films, a film's final score is taken from its best-matching passage
(see Objective 2 below for why).

One difference from the lexical system: semantic search looks at plot and
review passages together for every need, rather than being told which field
to search. This removes a real limitation of the lexical design: 42% of our
films have no reviews at all, so any system restricted to review text for
some needs has a hard ceiling on what it can ever find for those needs.

The lexical and semantic rankings are then combined into one list (the
hybrid system). We tested two merging strategies: reciprocal rank fusion
(RRF), which uses only each film's rank position in each list, and weighted
score fusion, which adds the two systems' raw scores after rescaling them
onto a shared range.

A genuinely different field is used for Q5's filter (cast member, not
genre), which the vector core cannot filter on directly. We resolve the
needed film ids against the keyword index first, then restrict the vector
search to those ids, so both systems retrieve under the same constraint.

## Finding 1: chunking beats a whole-document vector, and truncation is the
larger of the two problems

We compared three representations of a film: the whole plot and reviews
encoded as a single vector (letting the model silently drop anything past
its length limit), the average of all of a film's passage vectors (nothing
dropped, but the film's distinct scenes blurred into one point), and our
actual design (many passage vectors, scored by the best match).

Measured directly: the model reads only 6% of The Martian's combined
plot-and-review text before its length limit cuts it off, and that film
still falls out of the whole-document top 10 for Q3 despite the visible 6%
being on-topic. Comparing the three representations' top 20 results for Q3:
whole-document agrees with the averaged representation on only 4 of 20
films, but the averaged representation agrees with our passage design on 12
of 20. Fixing truncation changes more results than fixing the blurring
problem, so truncation is the bigger of the two failure modes, and chunking
fixes both.

## Finding 2: best-passage pooling beats summing or averaging passage scores

We tested three ways to turn a film's several passage scores into one:
taking the best (max), averaging all of them, or adding them up (sum).

Sum turns into a popularity measure: its Q3 top 10 is dominated by
blockbusters (Avengers: Endgame, two Star Wars films, Superman) with no
connection to the query, because a film with fifty review passages
accumulates a high score even if most of them are irrelevant. The median
film in sum's top 20 has 16 reviews, against 7 for max.

Average turns into an obscurity measure: its top 10 is dominated by
little-known films with exactly one review, because a single on-topic
passage is not dragged down by any others. The median film in average's top
20 has only 1 review.

Max gives the sensible result: a film is relevant if any part of its text
matches, which is what max pooling encodes directly. This is corroborated
independently on the lexical side of this project: in testing review-join
scoring for Q1/Q2, max scoring (AP 0.497) outperformed both average (AP
0.365) and sum/total (AP 0.429) pooling of review scores, the same ordering
we find here on the semantic side.

## Finding 3: unscaled score fusion collapses to the lexical system; the
hybrid can also bury good semantic finds

BM25 scores in our lexical runs are roughly 15 times larger in magnitude
than cosine similarity scores from the semantic system. Fusing the two
systems' raw scores without rescaling produces a ranking whose top 9
results for Q3 are identical, in the same order, to the lexical system
alone: 17 of its top 20 results come from the lexical run and only 3 from
semantic. This confirms that naive score fusion is not a working hybrid at
all, it is the lexical system with a negligible adjustment.

Reciprocal rank fusion, which ignores scores and uses only rank position,
gives a more balanced result (11 of 20 top results traceable to each
system). Min-max rescaled weighted fusion leans further toward semantic (16
of 20 from semantic). All three real merging strategies improve on raw,
unscaled fusion.

The hybrid's effect is a genuine trade-off rather than a pure improvement.
On Q3, RRF demotes some of the lexical system's weaker results (e.g. a
children's film that matched purely on repeated use of the word
"astronaut", which drops from the lexical system's rank 1 to rank 38 in the
hybrid) but also demotes some of semantic's strongest unique finds (e.g.
Interstellar moves from semantic rank 4 to hybrid rank 16, because the
lexical system had it much further down). Whether the net effect helps or
hurts depends on the information need; this motivates reporting results per
need rather than only as an average (see Results below).

A methodological note worth recording: an early version of this comparison
fused a 20-deep lexical run against a 100-deep semantic run. This produces a
meaningless comparison, because being first in a short list scores more
highly under RRF than being fourth in a long one, regardless of actual
relevance. We regenerated the lexical system at matching depth (100)
specifically for this comparison. Anyone comparing or fusing runs should
check that both inputs are pooled to the same depth.

## Case studies

Two concrete examples illustrate where each system's mechanism succeeds or
fails, independent of the numerical scores:

**Interstellar (Q3).** The film's plot, as stored in our collection, never
contains the words "stranded," "astronaut," or "survive," despite the film
being centrally about exactly that. The lexical system cannot find it
through word matching. Semantic search ranks it 4th, because the embedding
captures the situation described rather than the specific words used.

**Ghostbusters II (Q1).** Q1 asks for comedies whose reviewers praise
clever, witty writing. The matched review text for this film reads,
verbatim, "predictably slap-stick and dull." Semantic search retrieved it
because the review discusses the same concepts the query asks about
(wit, cleverness), but it cannot distinguish a review that praises these
qualities from one that says the film fails to have them. This is a
structural limitation of embedding similarity for needs phrased as a
judgement or opinion, rather than a topic: it will systematically perform
worse on Q1 and Q2 (both opinion-based, searching review text) than on
Q3-Q5 (topic-based, searching plot text).

## State of the evaluation

As of this draft, 226 of the roughly 376 query-film pairs surfaced by all
systems have a relevance grade in `eval/data/qrels.csv`; the remainder
default to "not relevant" under the project's standing convention for
unjudged candidates. This is not a minor gap: for example, 7 of the
semantic system's top 10 results for Q3, including Interstellar, are
currently unjudged and are therefore scored as failures in the table below.

The table is included to show the computation is wired up correctly end to
end, not as a result to draw conclusions from. **The semantic and hybrid
rows in particular will change substantially as judging continues**, and
should not be quoted or compared against the lexical baseline until judging
is complete.

| System | P@5 | P@10 | AP | nDCG@10 | Recall@20 |
|---|---:|---:|---:|---:|---:|
| M2-A | 0.800 | 0.740 | 0.458 | 0.688 | 0.580 |
| M2-B | 0.880 | 0.780 | 0.490 | 0.737 | 0.580 |
| M3-lexical | 0.880 | 0.780 | 0.575 | 0.737 | 0.580 |
| Semantic | 0.160 | 0.220 | 0.163 | 0.193 | 0.322 |
| Hybrid (RRF) | 0.640 | 0.520 | 0.475 | 0.534 | 0.501 |
| Weighted (no rescaling) | 0.920 | 0.820 | 0.586 | 0.752 | 0.581 |
| Weighted (min-max) | 0.800 | 0.660 | 0.506 | 0.632 | 0.481 |

Note the "weighted, no rescaling" row scoring best is itself evidence of the
judging gap, not of that method's quality: it collapses to the lexical
system (Finding 3), so it mechanically inherits the lexical system's much
higher judged coverage. This is a clear illustration of why these numbers
cannot yet be compared.

Computed with `scripts/quick_metrics.py`, a plain-Python reimplementation of
the project's standard measures (P@5, P@10, AP, nDCG@10, Recall@20), used
because `trec_eval` was not available in this environment when this draft
was produced. The conventions (binary relevance at rel >= 1, unjudged counts
as grade 0) match `eval/metrics.py` and `docs/p1_handoff.md`.

## Limitations

- Five information needs is too few for any claim of statistical
  significance; results are reported per need rather than tested for
  significance.
- Judging is incomplete at the time of this draft (226 of ~376 pairs); the
  quantitative table above must be re-run once judging finishes.
- 73 of 55,838 passages (0.13%) exceed the model's 256-token limit and are
  truncated; of those, 58 have their truncated tail covered by the
  following overlapping passage, so only 15 passages (0.03% of the total)
  actually lose content.
- Judging for this approach has so far been done predominantly by one
  person, which keeps grades internally consistent but means they cannot be
  cross-checked against a second judge's agreement.

## Conclusion (to finish once judging is complete)

The qualitative evidence (Interstellar, Ghostbusters II, the pooling and
chunking ablations) supports the motivating claim: naive semantic search is
easy to build wrong, and the specific design choices made here (chunking
over whole-document embedding, max over average/sum pooling, rescaled
fusion over raw score fusion) are each individually justified by a direct
comparison rather than assumed. The quantitative comparison against the
lexical baseline needs the remaining judging to be meaningful and will be
completed before submission.
