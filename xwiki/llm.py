"""模型调用：Ollama 本地 / OpenAI 兼容接口（DeepSeek、智谱、通义、OpenAI…）。

只用标准库 urllib，避免安装依赖。
"""
from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from typing import Any, Dict, List, Optional

from .config import Ctx

OLLAMA_DEFAULT = "http://localhost:11434"
OLLAMA_DEFAULT_MODEL = "qwen2.5:7b-instruct"


class LLMError(RuntimeError):
    pass


def _post_json(
    url: str, payload: Dict[str, Any], headers: Optional[Dict[str, str]] = None, timeout: int = 180
) -> Dict[str, Any]:
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=body, method="POST")
    req.add_header("Content-Type", "application/json")
    for key, value in (headers or {}).items():
        req.add_header(key, value)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:600]
        raise LLMError("接口返回 %s：%s" % (exc.code, detail))
    except urllib.error.URLError as exc:
        raise LLMError("连不上 %s（%s）" % (url, getattr(exc, "reason", exc)))
    except TimeoutError:
        raise LLMError("请求超时：%s" % url)
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        raise LLMError("接口返回的不是 JSON：%s" % raw[:300])


def _get_json(url: str, timeout: int = 5) -> Optional[Dict[str, Any]]:
    try:
        req = urllib.request.Request(url)
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8", "replace"))
    except Exception:
        return None


def ollama_up(base: str = OLLAMA_DEFAULT) -> bool:
    return _get_json(base.rstrip("/") + "/api/tags", timeout=2) is not None


def _api_key(ctx: Ctx) -> str:
    env_name = str(ctx.get("llm.api_key_env", "XWIKI_API_KEY") or "XWIKI_API_KEY").strip()
    # 防呆：这里应该填"环境变量名"，不是密钥本身
    if env_name.startswith(("sk-", "ghp_", "Bearer ")) or not env_name.replace("_", "").isalnum():
        raise LLMError(
            "xwiki.json 的 llm.api_key_env 填错了：这里要填**环境变量名**（如 XWIKI_API_KEY），"
            "真正的密钥请写进项目根目录的 .env 文件，例如：\n  XWIKI_API_KEY=sk-xxxx"
        )
    key = (os.environ.get(env_name) or "").strip()
    if key.startswith("XWIKI_"):
        raise LLMError("读到的 %s 看起来是变量名而不是密钥，检查 .env 里是否写成了 XWIKI_API_KEY=XWIKI_API_KEY" % env_name)
    return key


def resolve(ctx: Ctx) -> Optional[Dict[str, Any]]:
    """返回 {provider, base_url, model, api_key}，不可用时返回 None。"""
    cfg = ctx.llm
    provider = str(cfg.get("provider") or "auto").strip().lower()
    model = str(cfg.get("model") or "").strip()
    base = str(cfg.get("base_url") or "").strip()
    key = _api_key(ctx)

    if provider in ("none", "off", "null"):
        return None

    if provider == "auto":
        if key:
            provider = "openai"
        elif ollama_up(OLLAMA_DEFAULT):
            provider = "ollama"
        else:
            return None

    if provider == "ollama":
        return {
            "provider": "ollama",
            "base_url": (base or OLLAMA_DEFAULT).rstrip("/"),
            "model": model if ":" in model else OLLAMA_DEFAULT_MODEL,
            "api_key": "",
        }

    if provider in ("openai", "deepseek", "compatible"):
        if not key:
            raise LLMError(
                "还没有 API Key。在 .env 里写 XWIKI_API_KEY=... ，"
                "或把 xwiki.json 的 llm.provider 改成 \"ollama\" 用本地模型。"
            )
        if not base:
            raise LLMError("缺少 llm.base_url，例如 https://api.deepseek.com/v1")
        if not model:
            raise LLMError("缺少 llm.model，例如 deepseek-chat")
        return {"provider": provider, "base_url": base.rstrip("/"), "model": model, "api_key": key}

    raise LLMError("未知的 llm.provider：%s（可选 auto / ollama / openai / none）" % provider)


def chat(
    ctx: Ctx,
    messages: List[Dict[str, str]],
    temperature: Optional[float] = None,
    max_tokens: Optional[int] = None,
    quiet: bool = False,
) -> str:
    target = resolve(ctx)
    if target is None:
        raise LLMError(
            "没有可用的语言模型。\n"
            "  本地：装 Ollama（ollama.com）后执行  ollama pull qwen2.5:7b-instruct\n"
            "  云端：在 .env 里填 XWIKI_API_KEY，xwiki.json 里配 base_url / model\n"
            "  只看检索结果：xwiki ask \"问题\" --dry-run"
        )
    temperature = float(
        temperature if temperature is not None else ctx.get("llm.temperature", 0.2)
    )
    max_tokens = int(max_tokens if max_tokens is not None else ctx.get("llm.max_tokens", 1800))

    if target["provider"] == "ollama":
        url = target["base_url"] + "/api/chat"
        payload = {
            "model": target["model"],
            "messages": messages,
            "stream": False,
            "options": {"temperature": temperature, "num_predict": max_tokens},
        }
        data = _post_json(url, payload)
        content = (data.get("message") or {}).get("content")
        if not content:
            raise LLMError("Ollama 返回为空：%s" % json.dumps(data)[:300])
        return content.strip()

    url = target["base_url"] + "/chat/completions"
    payload = {
        "model": target["model"],
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
    }
    data = _post_json(url, payload, headers={"Authorization": "Bearer " + target["api_key"]})
    choices = data.get("choices") or []
    if not choices:
        raise LLMError("接口没有返回 choices：%s" % json.dumps(data)[:300])
    content = (choices[0].get("message") or {}).get("content") or ""
    return content.strip()


# ---------------- 向量 ----------------

def embed_provider(ctx: Ctx) -> Optional[Dict[str, Any]]:
    provider = str(ctx.get("embed.provider", "none") or "none").strip().lower()
    if provider in ("none", "", "off"):
        return None
    model = str(ctx.get("embed.model") or "").strip()
    base = str(ctx.get("embed.base_url") or "").strip()
    if provider == "ollama":
        return {"provider": "ollama", "base_url": (base or OLLAMA_DEFAULT).rstrip("/"), "model": model or "bge-m3", "api_key": ""}
    if provider in ("openai", "compatible"):
        env_name = str(ctx.get("embed.api_key_env", "XWIKI_EMBED_API_KEY") or "XWIKI_EMBED_API_KEY")
        key = (os.environ.get(env_name) or os.environ.get("XWIKI_API_KEY") or "").strip()
        if not key or not base or not model:
            return None
        return {"provider": "openai", "base_url": base.rstrip("/"), "model": model, "api_key": key}
    return None


def embed_texts(ctx: Ctx, texts: List[str], quiet: bool = False) -> Optional[List[List[float]]]:
    target = embed_provider(ctx)
    if target is None or not texts:
        return None

    out: List[List[float]] = []
    batch_size = 16
    try:
        for start in range(0, len(texts), batch_size):
            batch = [t[:3000] for t in texts[start : start + batch_size]]
            if target["provider"] == "ollama":
                try:
                    data = _post_json(
                        target["base_url"] + "/api/embed",
                        {"model": target["model"], "input": batch},
                        timeout=300,
                    )
                    vectors = data.get("embeddings")
                    if vectors:
                        out.extend(vectors)
                        continue
                except LLMError:
                    pass
                for text in batch:  # 老版本 Ollama 的退路
                    data = _post_json(
                        target["base_url"] + "/api/embeddings",
                        {"model": target["model"], "prompt": text},
                        timeout=300,
                    )
                    out.append(data["embedding"])
            else:
                data = _post_json(
                    target["base_url"] + "/embeddings",
                    {"model": target["model"], "input": batch},
                    headers={"Authorization": "Bearer " + target["api_key"]},
                    timeout=300,
                )
                items = sorted(data.get("data", []), key=lambda d: d.get("index", 0))
                out.extend([item["embedding"] for item in items])
            if not quiet:
                print("  向量化 %d/%d" % (min(start + batch_size, len(texts)), len(texts)), end="\r")
    except (LLMError, KeyError, TypeError) as exc:
        if not quiet:
            print("\n向量化失败：%s" % exc)
        return None
    if not quiet and texts:
        print(" " * 30, end="\r")
    return out if len(out) == len(texts) else None
