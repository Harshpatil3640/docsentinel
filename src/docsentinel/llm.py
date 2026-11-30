"""Pick the language model from settings in .env."""

import os

from dotenv import load_dotenv
from langchain_core.language_models.chat_models import BaseChatModel


def get_llm(provider: str | None = None, model: str | None = None) -> BaseChatModel:
    """Return a chat model. Arguments override LLM_PROVIDER / *_MODEL in .env."""
    load_dotenv()
    provider = (provider or os.getenv("LLM_PROVIDER", "groq")).lower()
    if provider == "groq":
        from langchain_groq import ChatGroq

        model = model or os.getenv("GROQ_MODEL", "openai/gpt-oss-120b")
        return ChatGroq(model=model, temperature=0, max_retries=2)
    if provider == "ollama":
        from langchain_ollama import ChatOllama

        model = model or os.getenv("OLLAMA_MODEL", "llama3.2:3b")
        return ChatOllama(model=model, temperature=0)
    raise ValueError(f"Unknown LLM_PROVIDER '{provider}'. Use groq or ollama.")
