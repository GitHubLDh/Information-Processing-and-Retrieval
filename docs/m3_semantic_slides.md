# Slide outline: semantic retrieval, chunking, pooling, hybrid merging

Each heading is one slide. Bullets are what goes on the slide; the line
under each is what you say, not what you write on it.

---

## 1. Motivation

- Keyword search matches words. Our plots don't always use the user's words.
- Example: Interstellar's plot never says "stranded," "astronaut," or
  "survive." Keyword search cannot find it. Semantic search ranks it 4th.
- Say: "We want to find the films our keyword system structurally cannot
  reach."

## 2. Three design questions

- Chunk the text, or feed in the whole thing?
- A film has many matching passages. Combine them how?
- Mix keyword and semantic results how?
- Say: "Each of these has an obviously wrong answer if you don't test it,
  which is what the next three slides show."

## 3. Chunking: truncation is worse than blurring

- The model reads ~200 words. Our plots average ~600.
- The Martian: model sees only 6% of its text, and it still misses the top
  10 without chunking.
- Three representations compared: whole-document, averaged passages,
  best-passage. Whole vs averaged agree on 4/20 results; averaged vs
  best-passage agree on 12/20.
- Say: "Truncation changes more results than blurring does, so chunking
  fixes the bigger problem."

## 4. Pooling: max wins, and we can prove it twice

- Sum pooling: top results are blockbusters (Avengers, Star Wars). It's
  rewarding review count, not relevance.
- Average pooling: top results are obscure one-review films. It's
  punishing films with a lot of (mostly irrelevant) text.
- Max pooling gives the sensible list.
- Same ordering (max > sum > avg) was independently found on the lexical
  side of this project (AP 0.497 vs 0.429 vs 0.365).
- Say: "Two independent systems agree, which is stronger evidence than
  either alone."

## 5. Merging: raw score fusion doesn't work

- BM25 scores (~12) are 15x bigger than cosine scores (0-1).
- Adding them raw: top 9 results are identical to keyword search alone.
  17/20 results traceable to keyword, 3/20 to semantic.
- RRF (rank-based): balanced, 11/20 each.
- Say: "A hybrid system that doesn't rescale its scores isn't really a
  hybrid."

## 6. The hybrid is a trade-off, not a free win

- RRF demotes a false-positive keyword match (children's film, rank 1 to
  38) but also demotes a strong semantic find (Interstellar, rank 4 to 16).
- Whether merging helps depends on the information need.
- Say: "This is why we report results per query, not just averaged."

## 7. State of the evaluation (be upfront here)

- 226 of ~376 candidate pairs are judged so far.
- Unjudged results count as "not relevant," so current numbers
  systematically underrate semantic and hybrid.
- Example: 7 of semantic's top 10 results for Q3, including Interstellar,
  are currently unjudged.
- Say: "We're showing you the pipeline works end to end. The comparison
  numbers are provisional until judging finishes."

## 8. Limitations

- Only 5 information needs: no significance testing, per-need reporting
  instead.
- Judging still in progress at time of writing.
- 0.13% of passages exceed the model's token limit (mostly recovered via
  overlap).

## 9. Next steps

- Finish judging the remaining pool.
- Re-run the metrics once judging is complete.
- Decide a final weighting for the hybrid based on completed per-need
  results.
