# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 The Linux Foundation

"""PyYAML's safe loaders, with ``<<`` merge keys bounded.

PyYAML copies every entry a merge names into the merging mapping's node
before it builds a value, and names the same node through each alias. A
few lines, each merging the last twice, would copy exponentially many
entries and exhaust memory before any later check could run.
"""

from __future__ import annotations

import yaml
from yaml.constructor import ConstructorError

# The most mapping entries '<<' merge keys may copy, all told, while one
# document loads. A real INFO.yaml merges a few dozen at most.
MAX_MERGED_ENTRIES = 100_000

_MERGE_TAG = "tag:yaml.org,2002:merge"
_VALUE_TAG = "tag:yaml.org,2002:value"


def _merge_sources(node: yaml.Node, value: yaml.Node) -> list[yaml.MappingNode]:
    """The mappings a merge key's ``value`` names, refusing anything else."""
    if isinstance(value, yaml.MappingNode):
        return [value]
    if not isinstance(value, yaml.SequenceNode):
        raise ConstructorError(
            "while constructing a mapping",
            node.start_mark,
            "expected a mapping or list of mappings for merging, "
            f"but found {value.tag}",
            value.start_mark,
        )
    sources: list[yaml.MappingNode] = []
    for item in value.value:
        if not isinstance(item, yaml.MappingNode):
            raise ConstructorError(
                "while constructing a mapping",
                node.start_mark,
                f"expected a mapping for merging, but found {item.tag}",
                item.start_mark,
            )
        sources.append(item)
    return sources


class _BoundedMerges:
    """PyYAML 6's ``flatten_mapping``, counting the entries it copies.

    Past ``MAX_MERGED_ENTRIES`` in one document it raises the loader's
    own ``ConstructorError``, so the document is refused as invalid YAML.
    """

    merged_entries = 0

    def flatten_mapping(self, node: yaml.MappingNode) -> None:
        """Replace ``node``'s merge keys with the entries they name."""
        merge: list[tuple[yaml.Node, yaml.Node]] = []
        index = 0
        while index < len(node.value):
            key_node, value_node = node.value[index]
            if key_node.tag != _MERGE_TAG:
                if key_node.tag == _VALUE_TAG:
                    key_node.tag = "tag:yaml.org,2002:str"
                index += 1
                continue
            del node.value[index]
            sources = _merge_sources(node, value_node)
            for source in sources:
                # Counted as each source is flattened, not after them all:
                # flattening rescans a source each time an alias names it.
                self.flatten_mapping(source)
                self.merged_entries += len(source.value)
                if self.merged_entries > MAX_MERGED_ENTRIES:
                    raise ConstructorError(
                        "while constructing a mapping",
                        node.start_mark,
                        f"merge keys copy more than {MAX_MERGED_ENTRIES:,} entries",
                        source.start_mark,
                    )
            for source in reversed(sources):
                merge.extend(source.value)
        if merge:
            node.value = merge + node.value


class BoundedSafeLoader(_BoundedMerges, yaml.SafeLoader):
    """The pure-Python safe loader, with merges bounded."""


BoundedCSafeLoader: type[yaml.CSafeLoader] | None = None
if yaml.__with_libyaml__:

    class _BoundedCSafeLoader(_BoundedMerges, yaml.CSafeLoader):
        """The libyaml safe loader, with merges bounded."""

    BoundedCSafeLoader = _BoundedCSafeLoader
