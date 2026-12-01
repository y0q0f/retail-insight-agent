import logging
import math
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from .documents import Document
from .indexer import load_index, open_chroma

LOGGER = logging.getLogger(__name__)
TOKEN_PATTERN = re.compile(r"[a-z0-9_]+|[\u3400-\u9fff]+")


def _tokens(text: str):
    for token in TOKEN_PATTERN.findall(unicodedata.normalize("NFKC", text).casefold()):
        if token[0].isascii():
            yield token
            if "_" in token:
                yield from filter(None, token.split("_"))
        else:
            yield from token
            yield from (token[i : i + 2] for i in range(len(token) - 1))


@dataclass(frozen=True)
class SearchHit:
    document: Document
    rank: int
    keyword_rank: int | None
    vector_rank: int | None
    score: float


class Retriever:
    def __init__(self, index_dir: Path, embedder=None):
        documents, vector = load_index(index_dir)
        self.documents = {document.doc_id: document for document in documents}
        self.terms = {
            doc_id: Counter(_tokens(f"{document.title} {document.searchable_text}"))
            for doc_id, document in self.documents.items()
        }
        self.lengths = {doc_id: terms.total() for doc_id, terms in self.terms.items()}
        self.average_length = max(
            sum(self.lengths.values()) / max(1, len(self.terms)), 1
        )
        self.frequency = Counter(
            term for terms in self.terms.values() for term in terms
        )
        self.vector = vector
        self.index_dir = index_dir
        self.embedder = embedder

    def _keyword_ids(self, question: str, candidates: list[str]) -> list[str]:
        query = set(_tokens(question))
        scores = {}
        for doc_id in candidates:
            length_ratio = self.lengths[doc_id] / self.average_length
            score = 0.0
            for term in sorted(query & self.terms[doc_id].keys()):
                df = self.frequency[term]
                idf = math.log1p((len(self.terms) - df + 0.5) / (df + 0.5))
                tf = self.terms[doc_id][term]
                score += idf * tf * 2.2 / (tf + 1.2 * (0.25 + 0.75 * length_ratio))
            if score > 0:
                scores[doc_id] = score
        return sorted(scores, key=lambda doc_id: (-scores[doc_id], doc_id))

    def _vector_ids(
        self, question: str, candidates: list[str], limit: int
    ) -> list[str]:
        if self.embedder is None or self.vector is None:
            return []
        if self.vector["model_id"] != self.embedder.model_id:
            LOGGER.warning("Embedding snapshot differs from the index; using BM25")
            return []
        try:
            collection = open_chroma(self.index_dir).get_collection(
                name=self.vector["collection"], embedding_function=None
            )
            result = collection.query(
                query_embeddings=self.embedder.encode([question]),
                ids=candidates,
                n_results=min(limit, len(candidates)),
                include=[],
            )
            return result["ids"][0]
        except Exception as error:  # noqa: BLE001 - optional local backend boundary
            LOGGER.warning("Chroma query unavailable; using BM25 (%s)", error)
            return []

    def search(
        self,
        question: str,
        *,
        top_k: int = 5,
        kind: str | None = None,
        metric_id: str | None = None,
        table: str | None = None,
    ) -> list[SearchHit]:
        if top_k < 1:
            raise ValueError("top_k must be positive")
        candidates = [
            doc_id
            for doc_id, document in self.documents.items()
            if (kind is None or kind == document.kind)
            and (metric_id is None or metric_id in document.metric_ids)
            and (table is None or table in document.tables)
        ]
        if not candidates:
            return []

        if not question.strip():
            if all(value is None for value in (kind, metric_id, table)):
                return []
            return [
                SearchHit(self.documents[doc_id], rank, None, None, 0.0)
                for rank, doc_id in enumerate(candidates[:top_k], start=1)
            ]
        keyword = self._keyword_ids(question, candidates)
        vector = self._vector_ids(question, candidates, max(5, top_k * 2))
        keyword_ranks = {doc_id: rank for rank, doc_id in enumerate(keyword, start=1)}
        vector_ranks = {doc_id: rank for rank, doc_id in enumerate(vector, start=1)}
        scores = {}
        for ranks in (keyword_ranks, vector_ranks):
            for doc_id, rank in ranks.items():
                scores[doc_id] = scores.get(doc_id, 0) + 1 / (60 + rank)
        ordered = sorted(scores, key=lambda doc_id: (-scores[doc_id], doc_id))
        return [
            SearchHit(
                self.documents[doc_id],
                rank,
                keyword_ranks.get(doc_id),
                vector_ranks.get(doc_id),
                scores[doc_id],
            )
            for rank, doc_id in enumerate(ordered[:top_k], start=1)
        ]
