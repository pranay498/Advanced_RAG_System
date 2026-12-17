from pydantic import BaseModel, Field
from langchain_core.output_parsers import PydanticOutputParser

from app.llm import get_default_gateway
from app.config import settings
from app.prompts.query_rewrite import QUERY_REWRITE_PROMPT


# Output Schema
class RewrittenQuery(BaseModel):

    standalone_query: str = Field(
        min_length=1,
        description="Standalone version of the user's question"
    )

    similar_queries: list[str] = Field(
        min_length=3,
        max_length=3,
        description="Three alternative search queries with the same intent"
    )


# Structured Output Parser
parser = PydanticOutputParser(
    pydantic_object=RewrittenQuery
)


def rewrite_query(question: str,history: list | None = None,gateway=None) -> RewrittenQuery:

    history = history or []

    formatted_history = "\n".join(
        f"{message['role']}: {message['content']}"
        for message in history
    )

    prompt_value = QUERY_REWRITE_PROMPT.invoke({
        "history": formatted_history,
        "question": question,
        "format_instructions": parser.get_format_instructions()
    })

    role_mapping = {
        "system": "system",
        "human": "user",
        "ai": "assistant"
    }

    messages = [
        {
            "role": role_mapping[message.type],
            "content": message.content
        }
        for message in prompt_value.messages
    ]

    system = '\n'.join(message['content'] for message in messages if message['role'] == 'system')
    messages = [message for message in messages if message['role'] != 'system']
    gw = gateway or get_default_gateway()

    response = gw.chat(
        provider="bedrock",
        model=settings().bedrock_chat_model,
        messages=messages,
        system=system
    )

    return parser.parse(response)