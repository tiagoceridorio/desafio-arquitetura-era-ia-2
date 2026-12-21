import httpx
from opentelemetry import trace

from . import config, telemetry

_client = httpx.Client(
    base_url=config.PROVIDER_BASE_URL,
    headers={"Authorization": f"Bearer {config.PROVIDER_API_KEY}"},
    timeout=20.0,
)


def chat(messages: list[dict]) -> tuple[str, dict]:
    """Devolve o texto gerado e o objeto usage do provider. Um span por chamada, com os atributos gen_ai."""
    with telemetry.span(f"chat {config.CHAT_MODEL}", kind=trace.SpanKind.CLIENT,
                        **{"gen_ai.operation.name": "chat", "gen_ai.provider.name": "openai",
                           "gen_ai.request.model": config.CHAT_MODEL}) as span:
        telemetry.capture(span, "gen_ai.input.messages", messages)
        response = _client.post("/chat/completions", json={"model": config.CHAT_MODEL, "messages": messages})
        response.raise_for_status()
        body = response.json()
        usage = body.get("usage", {})
        span.set_attribute("gen_ai.response.model", body.get("model", config.CHAT_MODEL))
        span.set_attribute("gen_ai.usage.input_tokens", usage.get("prompt_tokens", 0))
        span.set_attribute("gen_ai.usage.output_tokens", usage.get("completion_tokens", 0))
        span.set_attribute("gen_ai.usage.cache_read.input_tokens",
                           (usage.get("prompt_tokens_details") or {}).get("cached_tokens", 0))
        text = body["choices"][0]["message"]["content"]
        telemetry.capture(span, "gen_ai.output.messages", [{"role": "assistant", "content": text}])
        return text, usage


def embed(texts: list[str]) -> list[list[float]]:
    with telemetry.span(f"embeddings {config.EMBEDDING_MODEL}", kind=trace.SpanKind.CLIENT,
                        **{"gen_ai.operation.name": "embeddings", "gen_ai.provider.name": "openai",
                           "gen_ai.request.model": config.EMBEDDING_MODEL}) as span:
        response = _client.post("/embeddings", json={"model": config.EMBEDDING_MODEL, "input": texts})
        response.raise_for_status()
        body = response.json()
        span.set_attribute("gen_ai.usage.input_tokens", (body.get("usage") or {}).get("prompt_tokens", 0))
        data = sorted(body["data"], key=lambda item: item["index"])
        return [item["embedding"] for item in data]
