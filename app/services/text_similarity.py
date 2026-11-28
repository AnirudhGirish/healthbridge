"""Character n-gram TF-IDF similarity in pure Python.

A faithful port of scikit-learn's TfidfVectorizer(analyzer="char_wb", ngram_range=(2, 4))
followed by cosine similarity - the only thing the symptom engine used scikit-learn for.
Removing scikit-learn (and SciPy) keeps the deployment bundle small enough for serverless
hosting. Same tokenisation (words padded with spaces), smooth IDF (ln((1+n)/(1+df)) + 1),
raw term counts and L2 normalisation, so scores match the original implementation.
"""
import math
import re
from collections import Counter

_WS = re.compile(r"\s\s+")


def char_wb_ngrams(text, lo=2, hi=4):
    text = _WS.sub(" ", text.lower())
    grams = []
    for word in text.split():
        w = f" {word} "
        length = len(w)
        for n in range(lo, hi + 1):
            offset = 0
            grams.append(w[offset:offset + n])
            while offset + n < length:
                offset += 1
                grams.append(w[offset:offset + n])
            if offset == 0:  # count a short word only once (sklearn behaviour)
                break
    return grams


class CharTfidf:
    def __init__(self, documents, lo=2, hi=4):
        self.lo, self.hi = lo, hi
        counts = [Counter(char_wb_ngrams(d, lo, hi)) for d in documents]
        df = Counter(g for c in counts for g in c)
        n = len(documents)
        self.idf = {g: math.log((1 + n) / (1 + d)) + 1 for g, d in df.items()}
        self.vectors = [self._normalise({g: tf * self.idf[g] for g, tf in c.items()}) for c in counts]

    @staticmethod
    def _normalise(vec):
        norm = math.sqrt(sum(v * v for v in vec.values()))
        return {g: v / norm for g, v in vec.items()} if norm else {}

    def transform(self, text):
        counts = Counter(char_wb_ngrams(text, self.lo, self.hi))
        return self._normalise({g: tf * self.idf[g] for g, tf in counts.items() if g in self.idf})

    def similarities(self, text):
        q = self.transform(text)
        return [sum(w * doc.get(g, 0.0) for g, w in q.items()) for doc in self.vectors]

    def best(self, text):
        sims = self.similarities(text)
        i = max(range(len(sims)), key=sims.__getitem__)
        return i, sims[i]
