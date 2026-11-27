"""配置：xwiki.json + .env + 环境变量，零依赖。"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Dict, Optional

DEFAULTS: Dict[str, Any] = {
    "vault": "vault",
    "index_dir": "index",
    "exclude": ["_templates", ".obsidian", ".trash", "node_modules", "90-Attachments"],
    "llm": {
        "provider": "auto",
        "base_url": "https://api.deepseek.com/v1",
        "model": "deepseek-chat",
        "api_key_env": "XWIKI_API_KEY",
        "temperature": 0.2,
        "max_tokens": 1800,
    },
    "embed": {
        "provider": "none",
        "base_url": "http://localhost:11434",
        "model": "bge-m3",
        "api_key_env": "XWIKI_EMBED_API_KEY",
    },
    "retrieval": {"top_k": 8, "per_note": 2, "candidate_k": 40, "rrf_k": 60},
    "web": {
        "title": "昆虫学知识库",
        "description": "害虫防治与昆虫学笔记：可搜索、可追溯出处。",
        "out_dir": "site",
        "ask_token": "",
        "ask_rate_limit": 30,
        "cors": "",
        "trust_proxy": False,
    },
}

# 环境变量 -> 配置路径
ENV_MAP = {
    "XWIKI_VAULT": "vault",
    "XWIKI_INDEX_DIR": "index_dir",
    "XWIKI_LLM_PROVIDER": "llm.provider",
    "XWIKI_LLM_BASE_URL": "llm.base_url",
    "XWIKI_LLM_MODEL": "llm.model",
    "XWIKI_LLM_TEMPERATURE": "llm.temperature",
    "XWIKI_EMBED_PROVIDER": "embed.provider",
    "XWIKI_EMBED_BASE_URL": "embed.base_url",
    "XWIKI_EMBED_MODEL": "embed.model",
    "XWIKI_WEB_TITLE": "web.title",
    "XWIKI_WEB_DESCRIPTION": "web.description",
    "XWIKI_WEB_TOKEN": "web.ask_token",
}


def _deep_merge(base: Dict[str, Any], over: Dict[str, Any]) -> Dict[str, Any]:
    out = dict(base)
    for k, v in over.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def _load_dotenv(path: Path) -> None:
    """极简 .env 解析：KEY=VALUE，支持 # 注释与引号。"""
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        if key and not os.environ.get(key):
            os.environ[key] = value


def _find_root(start: Optional[Path] = None) -> Path:
    """向上找含 xwiki.json 或 vault/ 的目录；找不到就用当前目录。"""
    cur = (start or Path.cwd()).resolve()
    for candidate in [cur, *cur.parents]:
        if (candidate / "xwiki.json").is_file() or (candidate / "vault").is_dir():
            return candidate
    return cur


class Ctx:
    """一次命令运行的上下文：根目录、vault 路径、配置。"""

    def __init__(self, root: Optional[Path] = None, config_path: Optional[Path] = None):
        self.root = Path(root).resolve() if root else _find_root()
        _load_dotenv(self.root / ".env")

        cfg_file = Path(config_path) if config_path else (self.root / "xwiki.json")
        data: Dict[str, Any] = {}
        if cfg_file.is_file():
            try:
                data = json.loads(cfg_file.read_text(encoding="utf-8"))
            except json.JSONDecodeError as exc:
                raise SystemExit(
                    "配置解析失败：%s\n%s\n（JSON 不支持注释，检查逗号和引号）" % (cfg_file, exc)
                )
        self.data = _deep_merge(DEFAULTS, data)
        self._apply_env()
        self.config_file = cfg_file

        self.vault_dir = (self.root / self.data["vault"]).resolve()
        self.index_dir = (self.root / self.data["index_dir"]).resolve()

    def _apply_env(self) -> None:
        for env_key, dotted in ENV_MAP.items():
            val = os.environ.get(env_key)
            if val is None or val == "":
                continue
            if dotted in ("llm.temperature",):
                try:
                    val = float(val)
                except ValueError:
                    continue
            self._set(dotted, val)

    def _set(self, dotted: str, value: Any) -> None:
        node = self.data
        parts = dotted.split(".")
        for part in parts[:-1]:
            node = node.setdefault(part, {})
        node[parts[-1]] = value

    def get(self, dotted: str, default: Any = None) -> Any:
        node: Any = self.data
        for part in dotted.split("."):
            if not isinstance(node, dict) or part not in node:
                return default
            node = node[part]
        return default if node is None or node == "" else node

    @property
    def llm(self) -> Dict[str, Any]:
        return self.data.get("llm", {})

    @property
    def embed(self) -> Dict[str, Any]:
        return self.data.get("embed", {})

    @property
    def retrieval(self) -> Dict[str, Any]:
        return self.data.get("retrieval", {})
