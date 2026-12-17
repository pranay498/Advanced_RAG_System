from functools import lru_cache
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config=SettingsConfigDict(env_file='.env',extra='ignore')
    cognito_region:str='us-east-1'
    cognito_user_pool_id:str=''
    cognito_client_id:str=''
    aws_region:str='us-east-1'
    cognito_user_pool_id:str=''
    cognito_app_client_id:str=''
    aws_access_key_id:str=''
    aws_secret_access_key:str=''
    s3_bucket:str=''
    database_url:str=''  # Render PostgreSQL External Database URL
    bedrock_embed_model:str='amazon.titan-embed-text-v2:0'
    bedrock_chat_model:str='amazon.nova-lite-v1:0'
    embed_dim:int=1024
    max_upload_bytes:int=10485760
    pinecone_api_key:str=''
    pinecone_index_name:str='atlas-enterprise-ai-index'
    pinecone_cloud:str='aws'
    pinecone_region:str='us-east-1'
    pinecone_ready_timeout:int=180
    min_relevance:float=0.25
    hitl_enabled:bool=True
    memory_turns:int=6
    gemini_api_key:str=''
    gemini_chat_model:str='gemini-2.5-flash'
    grok_api_key:str=''
    grok_chat_model:str='grok-2-latest'
    routing_provider:str='bedrock'
    routing_model:str=''
    cohere_api_key:str=''
    cohere_rerank_model:str='rerank-v4.0-pro'
    rerank_top_n:int=5
    rerank_candidate_limit:int=20
    redis_url: str = ""
    session_encryption_key: str = ""


@lru_cache
def get_settings() -> Settings:
    return Settings()

settings = get_settings
