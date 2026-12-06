"""
Check a generated answer against the excerpts it was given.

For a memory system a hallucinated answer is a false memory, so every sentence
of the answer is matched to the excerpt that supports it best. A sentence is
supported when its embedding is close enough to some excerpt sentence; the
result tells the UI which statements to flag and which excerpt backs each one.

ponytail: embedding similarity, not entailment. It catches answers drifting
away from the sources, not a negated or swapped fact; an NLI cross-encoder
(e.g. a small DeBERTa NLI model, baked into the image) is the upgrade.
"""
import os
import re
from typing import List

import numpy as np

SUPPORT_THRESHOLD = float(os.environ.get("SUPPORT_THRESHOLD", "0.6"))
MIN_WORDS = 4  # "Sure!" or "Here is what I found:" carries no claim to check
REFUSAL = "could not find that in your documents"

_CITATION = re.compile(r"\[(\d+)\]")
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9\"'(\[])|\n+")


def split_sentences(text: str) -> List[str]:
    return [s.strip(" -*•\t") for s in _SENTENCE_END.split(text) if s and s.strip(" -*•\t")]


def claims(answer: str) -> List[str]:
    return [s for s in split_sentences(answer)
            if len(_CITATION.sub("", s).split()) >= MIN_WORDS and REFUSAL not in s.lower()]


def _unit(vectors) -> np.ndarray:
    m = np.asarray(vectors, dtype=float)
    return m / np.clip(np.linalg.norm(m, axis=1, keepdims=True), 1e-12, None)


def verify(answer: str, excerpts: List[str], embedder, threshold: float = SUPPORT_THRESHOLD) -> dict:
    """Return {"supported": n, "total": n, "sentences": [{text, supported, excerpt, score}]}.

    `excerpt` is the 1-based number of the best-matching excerpt (the numbering
    the prompt used), or None if nothing supports the sentence.
    """
    found = claims(answer)
    pieces = [(i + 1, s) for i, ex in enumerate(excerpts) for s in split_sentences(ex)]
    if not found or not pieces:
        return {"supported": 0, "total": len(found), "sentences": [
            {"text": c, "supported": False, "excerpt": None, "score": 0.0} for c in found]}

    claim_vecs = _unit(embedder.embed_batch([_CITATION.sub("", c).strip() for c in found]))
    piece_vecs = _unit(embedder.embed_batch([p for _, p in pieces]))
    sims = claim_vecs @ piece_vecs.T

    sentences = []
    for c, row in zip(found, sims):
        best = int(row.argmax())
        score = float(row[best])
        ok = score >= threshold
        sentences.append({"text": c, "supported": ok, "excerpt": pieces[best][0] if ok else None,
                          "score": round(score, 3)})
    return {"supported": sum(s["supported"] for s in sentences), "total": len(sentences), "sentences": sentences}
