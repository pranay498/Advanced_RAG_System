import logging
import math
import re
from collections import Counter
from typing import Any
from nltk.tokenize import sent_tokenize, PunktSentenceTokenizer


logger = logging.getLogger(__name__)


# Tokenize words
def tokenize(text: str) -> list[str]:
    return re.findall(r"\b\w+\b", text.lower())


# TF-IDF
def tf_idf(tokenized_docs: list[list[str]]):

    if not tokenized_docs:
        return []

    df = Counter()

    for doc in tokenized_docs:
        df.update(set(doc))

    vocab = sorted(df.keys())
    N = len(tokenized_docs)

    tfidf_scores = []

    for doc in tokenized_docs:

        term_counts = Counter(doc)
        total_terms = len(doc)

        doc_tfidf = {}

        for word in vocab:

            if total_terms == 0:
                doc_tfidf[word] = 0.0
                continue

            tf = term_counts[word] / total_terms
            idf = math.log((1 + N) / (1 + df[word])) + 1

            doc_tfidf[word] = tf * idf

        tfidf_scores.append(doc_tfidf)

    return tfidf_scores


# Cosine Similarity
def cosine_similarity(vec1: dict, vec2: dict):

    dot_product = sum(
        value * vec2.get(word, 0.0)
        for word, value in vec1.items()
    )

    magnitude1 = math.sqrt(
        sum(value ** 2 for value in vec1.values())
    )

    magnitude2 = math.sqrt(
        sum(value ** 2 for value in vec2.values())
    )

    if magnitude1 == 0 or magnitude2 == 0:
        return 0.0

    return dot_product / (magnitude1 * magnitude2)


# Contextual Compression
def compress(query: str, hits: list[dict[str, Any]],threshold: float = 0.3):

    if not hits:
        return []

    if not query or not query.strip():
        logger.warning("Empty query passed to compression")
        return []

    query_tokens = tokenize(query)

    if not query_tokens:
        return []

    # Store sentences belonging to each original hit
    chunk_records = []
    all_sentence_tokens = []

    for hit in hits:

        metadata = hit.get("metadata")

        if not isinstance(metadata, dict):
            continue

        text = metadata.get("text") or metadata.get("content")

        if not isinstance(text, str) or not text.strip():
            continue

        try:
            sentences = sent_tokenize(text)
        except LookupError:
            logger.warning("NLTK punkt data unavailable; using offline sentence tokenizer")
            sentences = PunktSentenceTokenizer().tokenize(text)

        tokenized_sentences = [
            tokenize(sentence)
            for sentence in sentences
        ]

        chunk_records.append({
            "hit": hit,
            "metadata": metadata,
            "sentences": sentences,
            "tokenized_sentences": tokenized_sentences
        })

        all_sentence_tokens.extend(tokenized_sentences)

    if not all_sentence_tokens:
        return []

    # Query and all sentences share the same TF-IDF vocabulary
    all_docs = [query_tokens] + all_sentence_tokens

    tfidf_vectors = tf_idf(all_docs)

    query_vector = tfidf_vectors[0]

    compressed_hits = []


    vector_index = 1

    for record in chunk_records:

        kept_sentences = []

        for sentence in record["sentences"]:

            sentence_vector = tfidf_vectors[vector_index]
            vector_index += 1

            score = cosine_similarity(
                query_vector,
                sentence_vector
            )

            if score >= threshold:
                kept_sentences.append(sentence)
  
        if not kept_sentences:
            continue

        compressed_hit = dict(record["hit"])
        compressed_metadata = dict(record["metadata"])

        compressed_text = " ".join(kept_sentences)

        compressed_metadata["text"] = compressed_text
        if record["metadata"].get("text"):
            compressed_metadata["text"] = compressed_text
        else:
            compressed_metadata["content"] = compressed_text

        compressed_hit["metadata"] = compressed_metadata

        compressed_hits.append(compressed_hit)

    return compressed_hits
