from __future__ import annotations

from .editing import OPERATIONS, apply_operations, operations_reference
from .images import IMAGE_TOOLS
from .reading import READ_TOOLS
from .registry import Tool

APPLY_EDITS = Tool(
    'apply_edits',
    'Apply edit operations to the working state, in order and as one transaction: if one operation fails, none is applied and the error is returned. '
    'Later reads, including rendered slides, see the result. Every presentation operation names its presentation. Operations:\n' + operations_reference(),
    {'edits': {'type': 'array', 'minItems': 1, 'items': {'type': 'object', 'properties': {'op': {'type': 'string', 'enum': list(OPERATIONS)}}, 'required': ['op'], 'additionalProperties': True}}},
    edits=True,
)

TOOLS: tuple[Tool, ...] = (*READ_TOOLS, *IMAGE_TOOLS, APPLY_EDITS)
IMAGE_TOOL_NAMES = frozenset(tool.name for tool in IMAGE_TOOLS)


def find_tool(name: str) -> Tool:
    tool = next((item for item in TOOLS if item.name == name), None)
    if tool is None:
        raise ValueError(f'Unknown tool: {name}')
    return tool


def tool_definitions(allow_edit: bool) -> list[dict]:
    return [tool.definition() for tool in TOOLS if allow_edit or not tool.edits]


def tools_reference() -> str:
    lines = ['# AI tools', '', 'Generated from `studio/ai/tools/` by `python3 -m studio.ai.tools`.', '']
    for tool in TOOLS:
        lines.extend([f'## `{tool.name}`', '', tool.description.split('\n')[0], ''])
        if tool.edits:
            lines.extend(['Available only when the message allows editing.', ''])
        if tool.required or tool.optional:
            parameters = [f'`{name}`' for name in tool.required] + [f'`{name}` (optional)' for name in tool.optional]
            lines.extend(['Parameters: ' + ', '.join(parameters) + '.', ''])
    lines.extend(['# Edit operations', '', 'Each operation passed to `apply_edits` is an object with an `op` field and the fields listed here.', '', '| Operation | Fields | Effect |', '| --- | --- | --- |'])
    for name, operation in OPERATIONS.items():
        lines.append(f"| `{name}` | `{operation.fields.replace('|', chr(92) + '|')}` | {operation.effect} |")
    return '\n'.join(lines) + '\n'


__all__ = ['APPLY_EDITS', 'IMAGE_TOOL_NAMES', 'TOOLS', 'Tool', 'apply_operations', 'find_tool', 'tool_definitions', 'tools_reference']
