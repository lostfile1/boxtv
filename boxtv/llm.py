"""Talk to a local model through llama.cpp's OpenAI-compatible server (llama-server)."""
import json
import re
import urllib.request


class LLMError(RuntimeError):
    pass


def chat(cfg, system, user, max_tokens=None, temperature=None):
    llm = cfg["llm"]
    body = {
        "model": llm["model"],
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        "temperature": llm["temperature"] if temperature is None else temperature,
        "max_tokens": max_tokens or llm["max_tokens"],
        "stream": False,
    }
    req = urllib.request.Request(
        llm["url"], data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=llm["timeout"]) as resp:
            data = json.load(resp)
        text = data["choices"][0]["message"]["content"] or ""
    except Exception as exc:
        raise LLMError(f"model call failed ({llm['url']}): {exc}") from exc
    # Reasoning models sometimes wrap their thinking in tags; the script is what follows.
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.S)
    return text.split("</think>")[-1].strip()
