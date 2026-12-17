"""Unit tests for Qwen3 / MLX assistant output & tool-call parsing."""

from skydive.llm import parse_assistant_output


def test_strip_think_block_and_plain_response():
    raw = "<think>\nLet me reason about this.\n</think>\nYour volume is currently 50%."
    content, calls = parse_assistant_output(raw)
    assert content == "Your volume is currently 50%."
    assert calls == []


def test_strip_unclosed_think_block():
    raw = "Checking status.<think>unfinished reasoning that hit max tokens"
    content, calls = parse_assistant_output(raw)
    assert content == "Checking status."
    assert calls == []


def test_parse_single_tool_call_dict_arguments():
    raw = (
        "<think>\n\n</think>\n"
        '<tool_call>\n{"name": "open_app", "arguments": {"app_name": "Safari"}}\n</tool_call>'
    )
    content, calls = parse_assistant_output(raw)
    assert content == ""
    assert len(calls) == 1
    assert calls[0].name == "open_app"
    assert calls[0].arguments == {"app_name": "Safari"}
    assert calls[0].id.startswith("call_0_")


def test_parse_multiple_tool_calls_and_stringified_arguments():
    raw = (
        '<tool_call>{"name": "open_app", "arguments": {"app_name": "Notes"}}</tool_call>\n'
        '<tool_call>{"name": "system_control", "arguments": "{\\"action\\": \\"set_volume\\", \\"value\\": \\"40\\"}"}</tool_call>'
    )
    content, calls = parse_assistant_output(raw)
    assert content == ""
    assert len(calls) == 2
    assert calls[0].name == "open_app"
    assert calls[0].arguments == {"app_name": "Notes"}
    assert calls[1].name == "system_control"
    assert calls[1].arguments == {"action": "set_volume", "value": "40"}


def test_parse_json_fence_fallback():
    raw = (
        "I will search YouTube for you.\n"
        "```json\n"
        '{"name": "web_search", "arguments": {"query": "Apple M4", "engine": "youtube"}}\n'
        "```"
    )
    content, calls = parse_assistant_output(raw)
    assert content == "I will search YouTube for you."
    assert len(calls) == 1
    assert calls[0].name == "web_search"
    assert calls[0].arguments == {"query": "Apple M4", "engine": "youtube"}


def test_plain_response_without_tool_calls():
    raw = "Done! I set your volume to 35 percent."
    content, calls = parse_assistant_output(raw)
    assert content == "Done! I set your volume to 35 percent."
    assert calls == []


def test_parse_python_style_tool_call_fallback():
    raw = 'web_search(query="I became my own ISP", engine="youtube", browser="Helium")'
    content, calls = parse_assistant_output(raw)
    assert content == ""
    assert len(calls) == 1
    assert calls[0].name == "web_search"
    assert calls[0].arguments == {
        "query": "I became my own ISP",
        "engine": "youtube",
        "browser": "Helium",
    }


def test_parse_bare_json_and_multiple_python_tool_calls():
    bare = '{"name": "click_ui_element", "arguments": {"element_id": 6}}'
    _, bare_calls = parse_assistant_output(bare)
    assert len(bare_calls) == 1
    assert bare_calls[0].name == "click_ui_element"
    assert bare_calls[0].arguments == {"element_id": 6}

    multi = 'system_control(action="mute")\nsystem_control("open_settings", "wifi")'
    _, multi_calls = parse_assistant_output(multi)
    assert len(multi_calls) == 2
    assert multi_calls[0].arguments == {"action": "mute"}
    assert multi_calls[1].arguments == {"action": "open_settings", "value": "wifi"}
