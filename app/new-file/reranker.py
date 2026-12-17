import logging
from typing import Any
from app.config import settings
from app.observability import trace

log = logging.getLogger(__name__)

try:
    import cohere
except ImportError:
    cohere = None


def get_cohere_client(api_key: str | None = None) -> Any:
    """
    Initializes and returns the official Cohere API client safely using configured credentials.
    Supports both Cohere ClientV2 and classic Client.
    """
    if cohere is None:
        raise RuntimeError( "Cohere Python SDK is not installed. Please install it using: pip install cohere")

    key = api_key or settings().cohere_api_key
    if not key or not str(key).strip():
        raise ValueError(
            "COHERE_API_KEY is missing from environment/configuration. Set COHERE_API_KEY in .env"
            )

    clean_key = str(key).strip()

    if hasattr(cohere, "ClientV2"):
        return cohere.ClientV2(api_key=clean_key)
    return cohere.Client(api_key=clean_key)


@trace("rerank")
def rerank( query: str,hits: list[dict[str, Any]],top_n: int | None = None, model: str | None = None,client: Any | None = None) -> list[dict[str, Any]]:
    """
    Reranks candidate retrieved chunks using Cohere's Cross-Encoder Rerank API.

    Args:
        query: Search query string (typically the rewritten standalone query).
        hits: List of candidate chunk dictionaries containing 'id', 'score', and 'metadata'.
        top_n: Number of top reranked chunks to return. Defaults to settings().rerank_top_n (5).
        model: Cohere rerank model name. Defaults to settings().cohere_rerank_model ('rerank-v4.0-pro').
        client: Optional pre-initialized Cohere client (useful for dependency injection / testing).

    Returns:
        List of top_n chunks sorted in descending order of Cohere relevance score,
        with original metadata, chunk IDs, document IDs, and initial retrieval scores preserved.
        Each chunk has 'rerank_score' attached.
    """
    # 1. Handle empty candidate list
    if not hits:
        return []

    # 2. Handle empty or whitespace query
    if not query or not str(query).strip():
        log.warning("Empty query passed to rerank(); returning original candidate chunks up to top_n.")
        limit = top_n if top_n is not None else (settings().rerank_top_n or 5)
        return hits[:limit]

    # 3. Extract text safely and maintain position mapping to original chunks
    valid_candidates: list[dict[str, Any]] = []
    documents_for_cohere: list[str] = []

    for hit in hits:
        if not isinstance(hit, dict):
            continue

        metadata = hit.get("metadata")
        if not isinstance(metadata, dict):
            continue
        
        text = metadata.get("text") or metadata.get("content")
        if text and isinstance(text, str) and text.strip():
            valid_candidates.append(hit)
            documents_for_cohere.append(text.strip())

    # If no candidates contain valid non-empty text, return empty list safely
    if not documents_for_cohere:
        log.warning("None of the candidate chunks contained valid text for reranking.")
        return []

    # 4. Determine parameters
    limit = top_n if top_n is not None else (settings().rerank_top_n or 5)
    effective_top_n = max(1, min(limit, len(documents_for_cohere)))
    target_model = model or settings().cohere_rerank_model or "rerank-v4.0-pro"

    # 5. Initialize or use provided Cohere client
    cohere_client = client or get_cohere_client()

    # 6. Execute Cohere Cross-Encoder Reranking
    try:
        response = cohere_client.rerank(
            model=target_model,
            query=str(query).strip(),
            documents=documents_for_cohere,
            top_n=effective_top_n
        )
    except Exception as exc:
        log.error("Cohere Rerank API call failed (%s): %s", type(exc).__name__, exc)
        raise

    # 7. Extract results from response
    raw_results = getattr(response, "results", None)
    if raw_results is None and isinstance(response, dict):
        raw_results = response.get("results", [])

    if not raw_results:
        log.warning("Cohere Rerank returned empty results.")
        return []

    # 8. Map Cohere result indices back to original candidate chunks
    reranked_chunks: list[dict[str, Any]] = []

    for res in raw_results:
        # Extract index and relevance_score safely across object and dict structures
        idx = getattr(res, "index", None)
        relevance_score = getattr(res, "relevance_score", None)

        if idx is None and isinstance(res, dict):
            idx = res.get("index")
            relevance_score = res.get("relevance_score")

        if idx is None or not isinstance(idx, int) or idx < 0 or idx >= len(valid_candidates):
            log.warning("Invalid document index received from Cohere response: %s", idx)
            continue

        # Recover corresponding original chunk using Cohere's document position index
        orig_chunk = valid_candidates[idx]

        # Preserve chunk ID, original retrieval score, and full metadata
        reranked_chunk: dict[str, Any] = {
            "id": orig_chunk["id"],
            "score": orig_chunk.get("score", 0.0),  # Original retrieval/RRF score preserved
            "rerank_score": float(relevance_score) if relevance_score is not None else 0.0,
            "metadata": dict(orig_chunk.get("metadata") or {})
        }

        reranked_chunks.append(reranked_chunk)

    return reranked_chunks
