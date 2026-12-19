from app.observability import trace
from typing import TypedDict, Any
from langgraph.graph import StateGraph, START, END
from app.aws import embed
from app.vector import search,reciprocal_rank_fusion
from app.config import settings
from app.guardrails import check_input, check_output
from app.llm import get_default_gateway
from app.rag.query_reWriting import rewrite_query, RewrittenQuery
from app.reranker import rerank
from app.compression import compress

MAX_RETRIES = 2



class State(TypedDict, total=False):
    question: str
    principal: Any
    passages: list
    answer: str
    evidence: str
    sources: list
    status: str
    history: list
    gateway: Any
    routing: dict
    validation: dict
    validation_routing: dict
    rewritten_query: RewrittenQuery
    output_safe: bool
    retry_count: int
    validation_feedback: str


@trace("guard")
def guard(s):
    return {
        'question': check_input(s['question'])
    }

@trace("query_rewriter")
def query_rewriter(s):
    question = s['question']
    history = s.get('history', [])

    new_query = rewrite_query(question, history, gateway=s.get('gateway'))

    return {
        "rewritten_query": new_query
    }


@trace("retrieve")
def retrieve(s):

    p = s['principal']

    # 1. Rewrite latest question using conversation history
    rewritten = s.get('rewritten_query')
    if not rewritten or not hasattr(rewritten, 'standalone_query'):
        rewritten = rewrite_query(
            question=s['question'],
            history=s.get('history', []),
            gateway=s.get('gateway')
        )

    # 2. Collect all generated queries
    queries = [
        rewritten.standalone_query,
        *rewritten.similar_queries
    ]

    # 3. Retrieve candidate documents for every query
    candidate_limit = settings().rerank_candidate_limit or 20
    all_results = []

    for query in queries:

        hits = search(
            p.tenant,
            query,
            embed(query),
            p.groups,
            p.subject,
            limit=candidate_limit
        )

        all_results.append(hits)

    # 4. Combine results using Multi-Query Reciprocal Rank Fusion (RRF)
    fused_candidates = reciprocal_rank_fusion(
        all_results,
        limit=candidate_limit
    )

    # 5. Cohere Cross-Encoder Reranking
    # We use rewritten.standalone_query as the reranking query because it resolves
    # conversational pronouns/references into a self-contained, semantically complete query.
    rerank_query = rewritten.standalone_query or s['question']
    top_n = settings().rerank_top_n or 5

    relevant_hits = rerank(
        query=rerank_query,
        hits=fused_candidates,
        top_n=top_n
    )

    compressed_hits = compress(
    query=rerank_query,
    hits=relevant_hits
)

    sources = []

    for i, hit in enumerate(compressed_hits):

        source = {
            'index': i + 1,
            'document_id': hit['metadata'].get('document_id', ''),
            'title': hit['metadata'].get('title', ''),
            'page': hit['metadata'].get('page', 1),
            'excerpt': hit['metadata'].get('text', '')[:320],
            'score': hit.get('score', 0.0),
            'rerank_score': hit.get('rerank_score')
        }

        sources.append(source)

    return {
        'passages': compressed_hits,
        'sources': sources
    }

def route(s):
    if s['passages']:
        return 'generate'

    return 'no_evidence'


@trace("no_evidence")
def no_evidence(s):
    return {
        'answer': (
            'I could not find supporting evidence in documents '
            'you are authorized to access.'
        ),
        'status': 'no_evidence'
    }


@trace("generate")
def generate(s):
    evidence_parts = []

    for i, hit in enumerate(s['passages']):
        title = hit['metadata'].get('title', 'Document')
        page = hit['metadata'].get('page', 1)
        text = hit['metadata'].get('text', '')

        evidence_part = (
            f'[{i + 1}] {title}, page {page}: {text}'
        )

        evidence_parts.append(evidence_part)

    evidence = '\n\n'.join(evidence_parts)

    gw = s.get('gateway') or get_default_gateway()

    generated_answer, decision = gw.generate_answer(
        question=s['question'],
        evidence=evidence,
        history=s.get('history', []),
        previous_answer=s.get('answer'),
        validation_feedback=s.get('validation_feedback')
    )

    return {
        'answer': generated_answer,
        'status': 'generated',
        'evidence': evidence,
        'routing': decision.model_dump()
    }


@trace("validate")
def validate(s):

    # 1. LLM-based answer validation
    gw = s.get("gateway") or get_default_gateway()

    validation_result, routing_decision = gw.validate_answer(
        question=s["question"],
        answer=s["answer"],
        evidence=s["evidence"]
    )

    # 2. Guardrails output validation
    checked_output = check_output(s["answer"])

    output_safe = checked_output == s["answer"]
    valid = validation_result["is_valid"] and output_safe

    # 3. Update graph state
    return {
        "answer": checked_output,
        "validation": validation_result,
        "status": "validated" if valid else ("validation_pending" if output_safe else "guardrail_blocked"),
        "output_safe": output_safe,
        "sources": s.get("sources", []) if output_safe else [],
        "validation_routing": routing_decision.model_dump()
    }


def route_validation(s):
    if not s.get("output_safe", False):
        return "blocked"

    if s["validation"]["is_valid"]:
        return "success"

    if s.get("retry_count", 0) >= MAX_RETRIES:
        return "failed"

    return "retry"


@trace("retry")
def retry(s):
    return {
        "retry_count": s.get("retry_count", 0) + 1,
        "validation_feedback": s["validation"].get(
            "reason",
            "Answer failed validation."
        )
    }

@trace("validation_failed")
def validation_failed(s):
    return {
        "answer": (
            "I could not generate an answer that passed "
            "validation against the available evidence."
        ),
        "status": "validation_failed"
    }

def make_graph():
    g = StateGraph(State)

    nodes = [
        ('guard', guard),
        ('query_rewriter', query_rewriter),
        ('retrieve', retrieve),
        ('no_evidence', no_evidence),
        ('generate', generate),
        ('validate', validate),
        ('retry', retry),
        ('validation_failed', validation_failed)
    ]

    for name, fn in nodes:
        g.add_node(name, fn)

    g.add_edge(START, "guard")
    g.add_edge("guard", "query_rewriter")
    g.add_edge("query_rewriter", "retrieve")

# Retrieval ke baad routing
    g.add_conditional_edges(
        "retrieve",
        route,
        {
            "generate": "generate",
            "no_evidence": "no_evidence"
        }
    )

    # Answer generation ke baad validation
    g.add_edge("generate", "validate")

    # Validation ke baad routing
    g.add_conditional_edges(
        "validate",
        route_validation,
        {
            "success": END,
            "blocked": END,
            "retry": "retry",
            "failed": "validation_failed"
        }
    )

    # Retry flow
    g.add_edge("retry", "generate")

    # Terminal nodes
    g.add_edge("no_evidence", END)
    g.add_edge("validation_failed", END)


    return g.compile()


graph = make_graph()


@trace("chat")
def chat(p, question, history=None, gateway=None):
    r = graph.invoke({
        'principal': p,
        'question': question,
        'history': history or [],
        'gateway': gateway or get_default_gateway(),
        'retry_count': 0
    })

    # Routing and validation explanations are also untrusted model output.
    for field in ('routing', 'validation', 'validation_routing'):
        if r.get(field) and isinstance(r[field].get('reason'), str):
            r[field] = {**r[field], 'reason': check_output(r[field]['reason'])}

    return {
        'answer': r['answer'],
        'sources': r.get('sources', []),
        'status': r.get('status', 'answered'),
        'routing': r.get('routing', {}),
        'validation': r.get('validation', {}),
        'validation_routing': r.get('validation_routing', {})
    }

@trace("embed")
def embed(text, model=None):
    body = json.dumps({
        'inputText': text,
        'dimensions': settings().embed_dim,
        'normalize': True
    })

    result = client('bedrock-runtime')

    final_res = result.invoke_model(modelId=model or settings().bedrock_embed_model, body=body)
    try:
        values = json.loads(final_res['body'].read())['embedding']
    finally:
        final_res['body'].close()
    if (not isinstance(values, list) or len(values) != settings().embed_dim
            or any(type(value) not in (int, float) or not math.isfinite(value) for value in values)):
        raise ValueError('Invalid embedding returned by Bedrock')
    return values

def get_chunks_by_ids(tenant: str, chunk_ids: list[str], groups, owner: str):
    if not chunk_ids:
        return []

    with connection() as conn:
        rows = conn.execute("""
            SELECT c.chunk_id,c.document_id,c.version,c.chunk_index,
                   c.title,c.page,c.text,
                   d.owner_sub,d.allowed_groups
            FROM document_chunks c
            JOIN documents d ON d.id = c.document_id AND d.organization_id = c.organization_id
            WHERE c.organization_id = %s
              AND c.chunk_id = ANY(%s)
              AND d.status = 'ready'
              AND c.version = d.current_version
              AND (d.owner_sub = %s OR d.allowed_groups && %s::text[])
        """, (tenant, chunk_ids, owner, list(groups))).fetchall()

    return [dict(r) for r in rows]