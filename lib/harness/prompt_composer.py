"""Composable Layer / Role / Prompt builder and terminal tool contract."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Sequence

COMPLETE_TOOL = "complete"
FAIL_TOOL = "fail"

COMPLETE_TOOL_SPEC: dict[str, Any] = {
    "name": COMPLETE_TOOL,
    "description": "Terminate the run with a verified final result.",
    "parameters": {
        "type": "object",
        "required": ["result"],
        "properties": {
            "result": {"type": "string"},
            "summary": {"type": "string"},
        },
    },
}

FAIL_TOOL_SPEC: dict[str, Any] = {
    "name": FAIL_TOOL,
    "description": "Terminate the run explicitly when the task cannot be completed safely.",
    "parameters": {
        "type": "object",
        "required": ["reason"],
        "properties": {
            "reason": {"type": "string"},
            "error_code": {"type": "string"},
        },
    },
}


def is_terminal_tool(tool_name: str) -> bool:
    """Return True if tool_name is part of the terminal tool contract."""
    return tool_name in (COMPLETE_TOOL, FAIL_TOOL)


@dataclass(frozen=True)
class Layer:
    """One named section of a composed prompt.

    Empty optional layers are dropped cleanly during composition; empty required
    layers raise ValueError so misconfigured prompts fail fast.
    """

    name: str
    content: str
    required: bool = False
    header: str | None = None

    def render(self) -> str:
        body = self.content.strip()
        if not body:
            return ""
        if self.header:
            return f"{self.header.strip()}\n{body}"
        return body


@dataclass(frozen=True)
class Role:
    """Structured agent role broken into identity, directives, and output_contract."""

    identity: str
    directives: tuple[str, ...] = ()
    output_contract: str = ""

    def to_layers(self) -> list[Layer]:
        directives_body = "\n".join(
            f"- {item.strip()}" for item in self.directives if item and item.strip()
        )
        return [
            Layer(name="identity", content=self.identity, required=True, header="# Identity"),
            Layer(name="directives", content=directives_body, required=False, header="# Directives"),
            Layer(
                name="output_contract",
                content=self.output_contract,
                required=False,
                header="# Output Contract",
            ),
        ]


@dataclass
class Prompt:
    """Composable prompt built from an optional Role and ordered Layers."""

    role: Role | None = None
    layers: list[Layer] = field(default_factory=list)
    separator: str = "\n\n"

    def with_layer(self, layer: Layer) -> Prompt:
        return Prompt(
            role=self.role,
            layers=[*self.layers, layer],
            separator=self.separator,
        )

    def _all_layers(self) -> list[Layer]:
        combined: list[Layer] = []
        if self.role is not None:
            combined.extend(self.role.to_layers())
        combined.extend(self.layers)
        return combined

    def render(self) -> str:
        rendered_parts: list[str] = []
        for layer in self._all_layers():
            text = layer.render()
            if not text:
                if layer.required:
                    raise ValueError(f"required prompt layer {layer.name!r} is empty")
                continue
            rendered_parts.append(text)
        return self.separator.join(rendered_parts)

    def included_layer_names(self) -> list[str]:
        names: list[str] = []
        for layer in self._all_layers():
            text = layer.render()
            if not text:
                if layer.required:
                    raise ValueError(f"required prompt layer {layer.name!r} is empty")
                continue
            names.append(layer.name)
        return names

    def to_system_message(self) -> dict[str, Any]:
        return {"role": "system", "content": self.render()}


def compose_prompt(
    *,
    role: Role | None = None,
    layers: Sequence[Layer] = (),
    separator: str = "\n\n",
) -> str:
    """Render a Prompt directly to a string."""
    return Prompt(role=role, layers=list(layers), separator=separator).render()
