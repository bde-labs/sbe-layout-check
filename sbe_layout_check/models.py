from __future__ import annotations

from dataclasses import dataclass
from typing import Any


class InputError(Exception):
    """An input cannot be interpreted safely."""


@dataclass
class Finding:
    file: str
    check_id: str
    message: str
    expected: Any
    stated: Any
    severity: str = 'error'


def finding(file: str, check_id: str, expected: Any, stated: Any) -> Finding:
    return Finding(file, check_id, 'expected %r; stated %r' % (expected, stated), expected, stated)


# Width, wire minimum, wire maximum, optional minimum, optional maximum, null.
PRIMITIVES = {
    'char': (1, 0, 255, 32, 126, 0),
    'int8': (1, -128, 127, -127, 127, -128),
    'uint8': (1, 0, 255, 0, 254, 255),
    'int16': (2, -32768, 32767, -32767, 32767, -32768),
    'uint16': (2, 0, 65535, 0, 65534, 65535),
    'int32': (4, -(2**31), 2**31-1, -(2**31)+1, 2**31-1, -(2**31)),
    'uint32': (4, 0, 2**32-1, 0, 2**32-2, 2**32-1),
    'int64': (8, -(2**63), 2**63-1, -(2**63)+1, 2**63-1, -(2**63)),
    'uint64': (8, 0, 2**64-1, 0, 2**64-2, 2**64-1),
    'float': (4, None, None, None, None, None),
    'double': (8, None, None, None, None, None),
}

@dataclass
class PrimitiveSpec:
    name: str
    width: int


@dataclass
class SchemaType:
    name: str
    kind: str


@dataclass
class Composite:
    name: str
    members: list


@dataclass
class EnumType:
    name: str
    values: list


@dataclass
class SetType:
    name: str
    choices: list


@dataclass
class Field:
    name: str
    type_name: str


@dataclass
class Group:
    name: str
    children: list


@dataclass
class Data:
    name: str
    type_name: str


@dataclass
class Message:
    name: str
    children: list


@dataclass
class LayoutRecord:
    name: str
    offset: int
    size: int
