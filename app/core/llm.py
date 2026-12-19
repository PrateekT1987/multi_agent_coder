from langchain_ollama import ChatOllama

from app.core.config import settings


def get_llm(
    temperature: float = 0.1,
    json_mode: bool = False,
    num_ctx: int | None = None,
    num_predict: int | None = None,
):
    """
    Provider-dispatched chat model. (Can chose your own model and provider)
    - ollama: local qwen2.5-coder:3b. 3B degrades beyond 8k context, json_mode
      mitigates weak tool-calling, repeat_penalty curbs degenerate loops.
    - openrouter: hosted OpenAI-compatible endpoint. Reasoning models bill
      reasoning tokens inside max_tokens, so budget 2x the token target.
    Both are non-streaming with a hard request timeout so a pathological
    generation cannot hang the graph forever (safe_invoke adds a deadline too).
    """
    if settings.llm_provider == "openrouter":
        from langchain_openai import ChatOpenAI

        if not settings.openrouter_api_key:
            raise RuntimeError("LLM_PROVIDER=openrouter but OPENROUTER_API_KEY is not set")
        return ChatOpenAI(
            model=settings.openrouter_model,
            base_url=settings.openrouter_base_url,
            api_key=settings.openrouter_api_key,
            temperature=temperature,
            max_tokens=2 * (num_predict or settings.llm_num_predict),
            timeout=settings.llm_request_timeout,
            max_retries=3,  # free tier rate-limits (429) are common
            disable_streaming=True,
        )
    return ChatOllama(
        model=settings.ollama_model,
        base_url=settings.ollama_base_url,
        temperature=temperature,
        num_ctx=num_ctx or settings.llm_num_ctx,
        num_predict=num_predict or settings.llm_num_predict,
        format="json" if json_mode else None,
        keep_alive="30m",
        disable_streaming=True,
        repeat_penalty=1.2,  # 3B json mode sometimes degenerates into repetition loops
        repeat_last_n=128,
        client_kwargs={"timeout": settings.llm_request_timeout},
    )


def get_embed_llm():
    from langchain_ollama import OllamaEmbeddings

    return OllamaEmbeddings(
        model=settings.embed_model,
        base_url=settings.ollama_base_url,
    )
