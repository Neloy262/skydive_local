"""Local Decision Model powered by Apple MLX-LM (Qwen3-4B-Instruct-2507-4bit default)."""

from __future__ import annotations

import ast
import json
import re
import time
from dataclasses import dataclass, field
from typing import Any
from uuid import uuid4

_THINK_BLOCK_RE = re.compile(r"<think>.*?</think>", flags=re.DOTALL)
_UNCLOSED_THINK_RE = re.compile(r"<think>.*$", flags=re.DOTALL)
_TOOL_CALL_RE = re.compile(r"<tool_call>\s*(.*?)\s*</tool_call>", flags=re.DOTALL)
_JSON_FENCE_RE = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", flags=re.DOTALL)

_TOOL_POSITIONAL_ARGS: dict[str, tuple[str, ...]] = {
    "open_app": ("app_name",),
    "search_in_app": ("app_name", "query"),
    "quit_app": ("app_name",),
    "open_url": ("url", "browser"),
    "web_search": ("query", "engine", "browser"),
    "system_control": ("action", "value"),
    "find_files": ("query", "directory", "reveal_first"),
    "create_note": ("title", "body"),
    "list_ui_elements": ("app_name", "query"),
    "inspect_screen_ocr": (),
    "scroll_view": ("direction", "amount"),
    "browser_control": ("action", "browser"),
    "window_control": ("action", "app_name", "window_title"),
    "click_ui_element": ("target_label", "element_id", "double_click", "text", "press_enter"),
    "keyboard_input": ("text", "hotkey", "press_enter"),
    "app_menu": ("action", "path", "app_name", "query"),
    "run_applescript": ("script",),
    "run_shell": ("command",),
}
_KNOWN_TOOL_CALL_START_RE = re.compile(
    r"\b(" + "|".join(sorted(_TOOL_POSITIONAL_ARGS.keys(), key=len, reverse=True)) + r")\s*\("
)


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: dict[str, Any] = field(default_factory=dict)


@dataclass
class ParsedDecision:
    content: str
    tool_calls: list[ToolCall]
    raw_output: str
    latency_ms: float = 0.0
    prompt_tokens: int = 0
    cached_prefix_tokens: int = 0
    generation_tokens: int = 0


def _decode_tool_payload(payload_str: str, idx: int) -> ToolCall | None:
    try:
        data = json.loads(payload_str)
    except json.JSONDecodeError:
        return None
    if not isinstance(data, dict):
        return None
    name = data.get("name")
    if not isinstance(name, str) or not name.strip():
        return None

    raw_args = data.get("arguments", {})
    if isinstance(raw_args, str):
        try:
            parsed_args = json.loads(raw_args)
            args = parsed_args if isinstance(parsed_args, dict) else {}
        except json.JSONDecodeError:
            args = {}
    elif isinstance(raw_args, dict):
        args = raw_args
    else:
        args = {}

    call_id = f"call_{idx}_{uuid4().hex[:6]}"
    return ToolCall(id=call_id, name=name.strip(), arguments=args)


def _extract_balanced_call(text: str, start_idx: int) -> tuple[str, int] | None:
    """Extract a balanced `func(...)` substring starting at `start_idx` (handling quoted parens)."""
    open_paren = text.find("(", start_idx)
    if open_paren < 0:
        return None
    depth = 0
    in_quote: str | None = None
    escaped = False
    for i in range(open_paren, len(text)):
        ch = text[i]
        if in_quote is not None:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == in_quote:
                in_quote = None
            continue
        if ch in {"'", '"'}:
            in_quote = ch
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                return text[start_idx : i + 1], i + 1
    return None


def _parse_python_tool_calls(text: str) -> tuple[str, list[ToolCall]]:
    """Safely parse raw Python-style tool invocations like web_search(query='...', engine='youtube')."""
    calls: list[ToolCall] = []
    consumed: list[tuple[int, int]] = []
    pos = 0
    while pos < len(text):
        m = _KNOWN_TOOL_CALL_START_RE.search(text, pos)
        if not m:
            break
        extracted = _extract_balanced_call(text, m.start())
        if extracted is None:
            pos = m.end()
            continue
        expr, end_idx = extracted
        try:
            tree = ast.parse(expr, mode="eval")
        except SyntaxError:
            pos = m.end()
            continue
        if not (isinstance(tree.body, ast.Call) and isinstance(tree.body.func, ast.Name)):
            pos = end_idx
            continue
        fn_name = tree.body.func.id
        if fn_name not in _TOOL_POSITIONAL_ARGS:
            pos = end_idx
            continue
        args_dict: dict[str, Any] = {}
        valid = True
        pos_names = _TOOL_POSITIONAL_ARGS[fn_name]
        for idx_arg, arg_node in enumerate(tree.body.args):
            if idx_arg >= len(pos_names):
                valid = False
                break
            try:
                args_dict[pos_names[idx_arg]] = ast.literal_eval(arg_node)
            except (ValueError, SyntaxError):
                valid = False
                break
        if valid:
            for kw in tree.body.keywords:
                if kw.arg is None:
                    valid = False
                    break
                try:
                    args_dict[kw.arg] = ast.literal_eval(kw.value)
                except (ValueError, SyntaxError):
                    valid = False
                    break
        if valid:
            calls.append(
                ToolCall(
                    id=f"call_{len(calls)}_{uuid4().hex[:6]}",
                    name=fn_name,
                    arguments=args_dict,
                )
            )
            consumed.append((m.start(), end_idx))
        pos = end_idx

    if not calls:
        return text, []

    parts: list[str] = []
    cursor = 0
    for s, e in consumed:
        parts.append(text[cursor:s])
        cursor = e
    parts.append(text[cursor:])
    remaining = "".join(parts).replace("```python", "").replace("```", "").strip()
    return remaining, calls


def parse_assistant_output(raw_text: str) -> tuple[str, list[ToolCall]]:
    """Strip Qwen3 <think> blocks and extract <tool_call> payloads (with JSON and Python-call fallbacks)."""
    cleaned = _THINK_BLOCK_RE.sub("", raw_text)
    cleaned = _UNCLOSED_THINK_RE.sub("", cleaned)

    tool_calls: list[ToolCall] = []
    matches = _TOOL_CALL_RE.findall(cleaned)
    if matches:
        for idx, block in enumerate(matches):
            tc = _decode_tool_payload(block.strip(), idx)
            if tc is not None:
                tool_calls.append(tc)
        content = _TOOL_CALL_RE.sub("", cleaned).strip()
        return content, tool_calls

    # Fallback 1: fenced JSON block containing {"name": ..., "arguments": ...}
    fence_matches = list(_JSON_FENCE_RE.finditer(cleaned))
    if fence_matches:
        consumed_spans: list[tuple[int, int]] = []
        for idx, m in enumerate(fence_matches):
            tc = _decode_tool_payload(m.group(1).strip(), idx)
            if tc is not None:
                tool_calls.append(tc)
                consumed_spans.append(m.span())
        if consumed_spans:
            parts: list[str] = []
            cursor = 0
            for start, end in consumed_spans:
                parts.append(cleaned[cursor:start])
                cursor = end
            parts.append(cleaned[cursor:])
            content = "".join(parts).strip()
            return content, tool_calls

    # Fallback 2: bare JSON object {"name": ..., "arguments": ...}
    stripped = cleaned.strip()
    if stripped.startswith("{") and stripped.endswith("}") and '"name"' in stripped:
        bare_tc = _decode_tool_payload(stripped, 0)
        if bare_tc is not None and bare_tc.name in _TOOL_POSITIONAL_ARGS:
            return "", [bare_tc]

    # Fallback 3: raw Python-style function calls emitted by local 4B models on multi-turn chats
    rem_text, py_calls = _parse_python_tool_calls(cleaned)
    if py_calls:
        return rem_text, py_calls

    return cleaned.strip(), []


class MLXPrefixCachedModel:
    """Reusable MLX-LM wrapper with zero-cold-start trimmed KV prefix caching."""

    def __init__(
        self,
        model_id: str,
        temperature: float = 0.0,
        max_tokens: int = 512,
        use_prompt_cache: bool = True,
    ) -> None:
        self.model_id = model_id
        self.temperature = temperature
        self.max_tokens = max_tokens
        self.use_prompt_cache = use_prompt_cache
        self.model: Any = None
        self.tokenizer: Any = None
        self.sampler: Any = None
        self._kv_cache: Any = None
        self._cached_tokens: list[int] = []

    def reset_cache(self) -> None:
        self._kv_cache = None
        self._cached_tokens = []

    def share_weights_from(self, other: MLXPrefixCachedModel) -> None:
        """Share read-only MLX weights/tokenizer from another loaded model while keeping an independent KV cache."""
        if other.model is None or other.tokenizer is None:
            other.load()
        self.model = other.model
        self.tokenizer = other.tokenizer
        if self.temperature == other.temperature and other.sampler is not None:
            self.sampler = other.sampler
        else:
            from mlx_lm.sample_utils import make_sampler

            self.sampler = make_sampler(temp=self.temperature)
        self.reset_cache()

    def load(self) -> float:
        """Load the MLX model and sampler into unified memory."""
        if self.model is not None and self.tokenizer is not None:
            return 0.0

        from mlx_lm import load as mlx_load
        from mlx_lm.sample_utils import make_sampler

        t0 = time.perf_counter()
        self.model, self.tokenizer = mlx_load(self.model_id)
        self.sampler = make_sampler(temp=self.temperature)
        self.reset_cache()
        return (time.perf_counter() - t0) * 1000.0

    def warmup(self) -> float:
        return self.load()

    def _build_prompt(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
    ) -> str:
        assert self.tokenizer is not None
        if tools is not None:
            try:
                return self.tokenizer.apply_chat_template(
                    messages,
                    tools=tools,
                    tokenize=False,
                    add_generation_prompt=True,
                    enable_thinking=False,
                )
            except TypeError:
                try:
                    return self.tokenizer.apply_chat_template(
                        messages,
                        tools=tools,
                        tokenize=False,
                        add_generation_prompt=True,
                    )
                except TypeError:
                    pass
        try:
            return self.tokenizer.apply_chat_template(
                messages,
                tokenize=False,
                add_generation_prompt=True,
                enable_thinking=False,
            )
        except TypeError:
            return self.tokenizer.apply_chat_template(
                messages,
                tokenize=False,
                add_generation_prompt=True,
            )

    @staticmethod
    def _common_prefix_len(a: list[int], b: list[int], max_len: int) -> int:
        limit = min(len(a), len(b), max_len)
        i = 0
        while i < limit and a[i] == b[i]:
            i += 1
        return i

    def _warmup_static_prefix(
        self,
        system_prompt: str,
        tools: list[dict[str, Any]] | None = None,
    ) -> float:
        """Pre-fill the static system prompt (+ optional tool schemas) KV prefix once."""
        if self.model is None or self.tokenizer is None:
            self.load()
        if not self.use_prompt_cache or not hasattr(self.tokenizer, "encode"):
            return 0.0

        p1 = self._build_prompt(
            [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": "Alpha"},
            ],
            tools=tools,
        )
        p2 = self._build_prompt(
            [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": "Bravo"},
            ],
            tools=tools,
        )
        bos = getattr(self.tokenizer, "bos_token", None)
        add_special = bos is None or not p1.startswith(bos)
        t1 = list(self.tokenizer.encode(p1, add_special_tokens=add_special))
        t2 = list(self.tokenizer.encode(p2, add_special_tokens=add_special))
        prefix_len = self._common_prefix_len(t1, t2, max_len=min(len(t1), len(t2)))
        if prefix_len <= 0:
            return 0.0

        prefix_tokens = t1[:prefix_len]
        if (
            self._kv_cache is not None
            and len(self._cached_tokens) >= prefix_len
            and self._cached_tokens[:prefix_len] == prefix_tokens
        ):
            return 0.0

        import mlx.core as mx
        from mlx_lm.models.cache import make_prompt_cache

        t0 = time.perf_counter()
        cache = make_prompt_cache(self.model)
        chunk_size = 512
        for start in range(0, len(prefix_tokens), chunk_size):
            chunk = mx.array(prefix_tokens[start : start + chunk_size])
            self.model(chunk[None], cache=cache)
            mx.eval([c.state for c in cache])
        self._kv_cache = cache
        self._cached_tokens = prefix_tokens
        return (time.perf_counter() - t0) * 1000.0

    def _generate_with_prefix_cache(
        self, prompt_str: str
    ) -> tuple[str, int, int, int]:
        import mlx.core as mx
        from mlx_lm.generate import stream_generate
        from mlx_lm.models.cache import (
            can_trim_prompt_cache,
            make_prompt_cache,
            trim_prompt_cache,
        )

        bos = getattr(self.tokenizer, "bos_token", None)
        add_special = bos is None or not prompt_str.startswith(bos)
        full_tokens = list(
            self.tokenizer.encode(prompt_str, add_special_tokens=add_special)
        )
        if len(full_tokens) <= 1:
            from mlx_lm import generate as mlx_generate

            raw = mlx_generate(
                self.model,
                self.tokenizer,
                prompt=prompt_str,
                max_tokens=self.max_tokens,
                sampler=self.sampler,
                verbose=False,
            )
            return raw, len(full_tokens), 0, 0

        if self._kv_cache is None:
            self._kv_cache = make_prompt_cache(self.model)
            self._cached_tokens = []

        mx.eval([c.state for c in self._kv_cache])
        actual_offset = int(self._kv_cache[0].offset) if self._kv_cache else 0
        valid_cached = self._cached_tokens[:actual_offset]
        common_len = self._common_prefix_len(
            valid_cached, full_tokens, max_len=len(full_tokens) - 1
        )

        if (
            common_len > 0
            and can_trim_prompt_cache(self._kv_cache)
            and actual_offset >= common_len
        ):
            to_trim = actual_offset - common_len
            if to_trim > 0:
                trim_prompt_cache(self._kv_cache, to_trim)
            if int(self._kv_cache[0].offset) != common_len:
                self._kv_cache = make_prompt_cache(self.model)
                common_len = 0
        else:
            self._kv_cache = make_prompt_cache(self.model)
            common_len = 0

        suffix_tokens = full_tokens[common_len:]
        text_parts: list[str] = []
        gen_tokens: list[int] = []
        for resp in stream_generate(
            self.model,
            self.tokenizer,
            prompt=suffix_tokens,
            max_tokens=self.max_tokens,
            sampler=self.sampler,
            prompt_cache=self._kv_cache,
        ):
            text_parts.append(resp.text)
            if resp.finish_reason is None:
                gen_tokens.append(int(resp.token))

        mx.eval([c.state for c in self._kv_cache])
        raw_output = "".join(text_parts)
        self._cached_tokens = full_tokens + gen_tokens
        return raw_output, len(full_tokens), common_len, len(gen_tokens)

    def generate_raw(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
    ) -> tuple[str, float, int, int, int]:
        if self.model is None or self.tokenizer is None:
            self.load()

        prompt = self._build_prompt(messages, tools=tools)
        t0 = time.perf_counter()
        prompt_tokens = 0
        cached_prefix_tokens = 0
        generation_tokens = 0

        if self.use_prompt_cache and hasattr(self.tokenizer, "encode"):
            (
                raw_output,
                prompt_tokens,
                cached_prefix_tokens,
                generation_tokens,
            ) = self._generate_with_prefix_cache(prompt)
        else:
            from mlx_lm import generate as mlx_generate

            raw_output = mlx_generate(
                self.model,
                self.tokenizer,
                prompt=prompt,
                max_tokens=self.max_tokens,
                sampler=self.sampler,
                verbose=False,
            )

        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        return (
            raw_output,
            elapsed_ms,
            prompt_tokens,
            cached_prefix_tokens,
            generation_tokens,
        )


class DecisionModel(MLXPrefixCachedModel):
    def __init__(
        self,
        model_id: str = "mlx-community/Qwen3-4B-Instruct-2507-4bit",
        temperature: float = 0.0,
        max_tokens: int = 512,
        use_prompt_cache: bool = True,
    ) -> None:
        super().__init__(
            model_id=model_id,
            temperature=temperature,
            max_tokens=max_tokens,
            use_prompt_cache=use_prompt_cache,
        )

    def warmup_prefix(
        self,
        system_prompt: str,
        tools: list[dict[str, Any]],
    ) -> float:
        """Pre-fill the static system prompt + tool schema KV prefix once for instant first-command latency."""
        return self._warmup_static_prefix(system_prompt, tools=tools)

    def decide(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
    ) -> ParsedDecision:
        (
            raw_output,
            elapsed_ms,
            prompt_tokens,
            cached_prefix_tokens,
            generation_tokens,
        ) = self.generate_raw(messages, tools=tools)

        content, tool_calls = parse_assistant_output(raw_output)
        return ParsedDecision(
            content=content,
            tool_calls=tool_calls,
            raw_output=raw_output,
            latency_ms=elapsed_ms,
            prompt_tokens=prompt_tokens,
            cached_prefix_tokens=cached_prefix_tokens,
            generation_tokens=generation_tokens,
        )
