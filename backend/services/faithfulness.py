"""
Check a generated answer against the excerpts it was given.

For a memory system a hallucinated answer is a false memory, so every sentence
of the answer is matched to the excerpt that supports it best. A sentence is
supported when its embedding is close enough to some excerpt sentence; the
result tells the UI which statements to flag and which excerpt backs each one.

Two checks per sentence:
1. Meaning: its embedding must be close to an excerpt (or, if it cites
   excerpts, to those excerpts together with the question).
2. Facts: every number and name in it must appear in the excerpts or the
   question. Similarity alone passed "the project is worth 60 percent [1]"
   against a syllabus that says 45.

Sentences that add nothing beyond the question ("You read about transformers
yesterday!") or talk about the answer itself ("This excerpt provides...") are
not claims and aren't checked.

ponytail: embeddings plus fact tokens, not entailment; a negation ("is not due")
still slips through. An NLI cross-encoder baked into the image is the upgrade.
"""
import os
import re
from typing import List

import numpy as np

# Low on purpose: the meaning check only catches off-topic sentences (a made-up
# "cooking video" scores ~0.15); background the model adds about the same topic
# scores ~0.5 and isn't worth a warning. Wrong numbers and names are caught by
# the fact check instead.
SUPPORT_THRESHOLD = float(os.environ.get("SUPPORT_THRESHOLD", "0.4"))
MIN_WORDS = 4  # "Sure!" or "Here is what I found:" carries no claim to check
REFUSAL = "could not find that in your documents"

_CITATION = re.compile(r"\[(\d+)\]")
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9\"'(\[])|\n+")


def split_sentences(text: str) -> List[str]:
    return [s.strip(" -*•\t") for s in _SENTENCE_END.split(text) if s and s.strip(" -*•\t")]


# Words an answer uses to talk about itself or the sources, not about the user's life.
FILLER = set("""excerpt excerpts provide provides provided information document documents according based
mentioned mention mentions appears appear seems seem learned learn know tell find found said says say
specifically also just like great sure here answer question""".split())
_WORD = re.compile(r"[A-Za-z0-9][A-Za-z0-9'&-]*")


def _lower_words(text: str) -> set:
    return {w.lower().strip("'") for w in _WORD.findall(text)}


def fact_tokens(sentence: str) -> set:
    """Numbers and capitalized names, lowercased; the sentence's first word is skipped."""
    words = _WORD.findall(_CITATION.sub("", sentence))
    return {w.lower() for i, w in enumerate(words)
            if any(ch.isdigit() for ch in w) or (i > 0 and w[0].isupper() and w.lower() not in ("i", "you"))}


def claims(answer: str, question: str = "") -> List[str]:
    """Sentences that state something checkable about the user's documents."""
    from services.query import content_terms  # same topic-word rule as retrieval

    asked = content_terms(question) | _lower_words(question)
    out = []
    for s in split_sentences(answer):
        text = _CITATION.sub("", s)
        if len(text.split()) < MIN_WORDS or REFUSAL in s.lower():
            continue
        if not (fact_tokens(s) - asked) and not (content_terms(text) - asked - FILLER):
            continue  # restates the question or talks about the answer
        out.append(s)
    return out


def _unit(vectors) -> np.ndarray:
    m = np.asarray(vectors, dtype=float)
    return m / np.clip(np.linalg.norm(m, axis=1, keepdims=True), 1e-12, None)


def verify(answer: str, excerpts: List[str], embedder, threshold: float = SUPPORT_THRESHOLD,
           question: str = "") -> dict:
    """Return {"supported": n, "total": n, "sentences": [{text, supported, excerpt, score}]}.

    `excerpt` is the 1-based number of the best-matching excerpt (the numbering
    the prompt used), or None if nothing supports the sentence.

    A sentence that cites excerpts ("... rate limiter [1] and consistent hashing [2]")
    is also checked against those excerpts together with the question: a summary
    spanning two sources matches neither alone, and restating the question
    ("after the call with the recruiter") is not a made-up claim.
    """
    found = claims(answer, question)
    known = _lower_words("\n".join(excerpts + [question]))
    pieces = [(i + 1, s) for i, ex in enumerate(excerpts) for s in split_sentences(ex)]
    if not found or not pieces:
        return {"supported": 0, "total": len(found), "sentences": [
            {"text": c, "supported": False, "excerpt": None, "score": 0.0} for c in found]}

    claim_vecs = _unit(embedder.embed_batch([_CITATION.sub("", c).strip() for c in found]))
    piece_vecs = _unit(embedder.embed_batch([p for _, p in pieces]))
    sims = claim_vecs @ piece_vecs.T

    cited = [sorted({int(n) for n in _CITATION.findall(c) if 1 <= int(n) <= len(excerpts)}) for c in found]
    combined = {i: "\n".join([question] + [excerpts[n - 1] for n in nums])
                for i, nums in enumerate(cited) if nums}
    combined_vecs = dict(zip(combined, _unit(embedder.embed_batch(list(combined.values()))))) if combined else {}

    sentences = []
    for i, (c, row) in enumerate(zip(found, sims)):
        best = int(row.argmax())
        score, excerpt = float(row[best]), pieces[best][0]
        if i in combined_vecs:
            together = float(claim_vecs[i] @ combined_vecs[i])
            if together > score:
                score, excerpt = together, cited[i][0]
        missing = sorted(fact_tokens(c) - known)
        ok = score >= threshold and not missing
        sentences.append({"text": c, "supported": ok, "excerpt": excerpt if ok else None,
                          "score": round(score, 3), "missing": missing})
    return {"supported": sum(s["supported"] for s in sentences), "total": len(sentences), "sentences": sentences}
