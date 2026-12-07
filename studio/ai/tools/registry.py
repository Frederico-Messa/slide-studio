from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

MAX_ARGUMENT = 512


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    required: dict[str, dict[str, Any]] = field(default_factory=dict)
    optional: dict[str, dict[str, Any]] = field(default_factory=dict)
    edits: bool = False

    def definition(self) -> dict[str, Any]:
        return {'type': 'function', 'function': {'name': self.name, 'description': self.description, 'parameters': {
            'type': 'object', 'properties': {**self.required, **self.optional}, 'required': list(self.required), 'additionalProperties': False,
        }}}

    def check_text_arguments(self, arguments: Any) -> dict[str, str]:
        if not isinstance(arguments, dict) or not set(self.required).issubset(arguments) or set(arguments) - set(self.required) - set(self.optional):
            raise ValueError(f'Invalid arguments for {self.name}')
        if any(not isinstance(value, str) or len(value) > MAX_ARGUMENT or (not value and key in self.required) for key, value in arguments.items()):
            raise ValueError(f'Invalid arguments for {self.name}')
        return arguments


IDENTIFIER = {'type': 'string', 'description': 'Registered identifier, not a filesystem path.'}
