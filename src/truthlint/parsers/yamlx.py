"""Safe YAML loading that keeps line numbers.

Mappings get two hidden keys: ``__line__`` (line of the mapping) and
``__lines__`` ({key: (value_line, is_block_scalar)}). Sequence entries use
``(key, index)`` for their own locations. Only ``yaml.SafeLoader``
constructors are used, so no arbitrary objects can be instantiated.
"""

from __future__ import annotations

from typing import Any

import yaml


class _LineLoader(yaml.SafeLoader):
    pass


def _construct_mapping(loader: _LineLoader, node: yaml.MappingNode, deep: bool = False) -> dict:
    mapping = yaml.SafeLoader.construct_mapping(loader, node, deep=True)
    lines: dict[Any, tuple[int, bool]] = {}
    for key_node, value_node in node.value:
        try:
            key = loader.construct_object(key_node, deep=True)
        except Exception:  # pragma: no cover - exotic keys
            continue
        if isinstance(key, list | dict):
            continue
        block = isinstance(value_node, yaml.ScalarNode) and value_node.style in ("|", ">")
        lines[key] = (value_node.start_mark.line + 1, block)
        if isinstance(value_node, yaml.SequenceNode):
            for index, item in enumerate(value_node.value):
                if isinstance(item, yaml.ScalarNode):
                    lines[key, index] = (item.start_mark.line + 1, item.style in ("|", ">"))
    mapping["__line__"] = node.start_mark.line + 1
    mapping["__lines__"] = lines
    return mapping


_LineLoader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _construct_mapping)


def load_yaml(text: str) -> Any:
    """Raises yaml.YAMLError on malformed input."""
    return yaml.load(text, Loader=_LineLoader)


def items(mapping: Any) -> list[tuple[Any, Any]]:
    if not isinstance(mapping, dict):
        return []
    return [(k, v) for k, v in mapping.items() if k not in ("__line__", "__lines__")]


def value_line(mapping: Any, key: Any) -> int | None:
    if isinstance(mapping, dict):
        info = mapping.get("__lines__", {}).get(key)
        if info:
            line, block = info
            return line + 1 if block else line
        return mapping.get("__line__")
    return None


def strip_meta(obj: Any) -> Any:
    if isinstance(obj, dict):
        return {k: strip_meta(v) for k, v in obj.items() if k not in ("__line__", "__lines__")}
    if isinstance(obj, list):
        return [strip_meta(x) for x in obj]
    return obj
