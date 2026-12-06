from __future__ import annotations

from .models import PRIMITIVES, finding
from .schema_loader import integer


def effective_presence(node, types):
    while node is not None:
        if 'presence' in node.attrib:
            return node.get('presence')
        node = types.get(node.get('type')) if node.tag in ('field', 'ref') else None
    return 'required'


def size(node, types, seen=(), presence=None):
    if presence is None:
        presence = effective_presence(node, types)
    if presence == 'constant':
        return 0
    if node.tag in ('field', 'ref'):
        name = node.get('type')
        if name in seen:
            return 0
        if name in types:
            return size(types[name], types, seen + (name,), presence)
        return PRIMITIVES[name][0]
    if node.tag == 'type':
        return PRIMITIVES[node.get('primitiveType')][0] * integer(node.get('length', '1'))
    if node.tag in ('enum', 'set'):
        name = node.get('encodingType')
        return size(types[name], types, seen + (name,)) if name in types else PRIMITIVES[name][0]
    if node.tag == 'composite':
        return positions(node, types)[1]
    return 0


def positions(node, types, file=None):
    offset = 0
    result = {}
    errors = []
    for child in node:
        if child.tag not in ('field', 'type', 'ref', 'composite', 'enum', 'set'):
            continue
        if effective_presence(child, types) == 'constant':
            result[child.get('name')] = offset
            continue
        start = integer(child.get('offset', str(offset)))
        if start < offset and file is not None:
            errors.append(finding(file, 'layout', 'offset >= %d' % offset, start))
        result[child.get('name')] = start
        offset = max(offset, start + size(child, types))
    if node.tag in ('message', 'group') and node.get('blockLength') is not None:
        block = integer(node.get('blockLength'))
        if block < offset and file is not None:
            errors.append(finding(file, 'layout', 'blockLength >= %d' % offset, block))
        offset = max(offset, block)
    return result, offset, errors


def check(root, types, file):
    out = []
    for node in root.iter():
        if node.tag in ('composite', 'message', 'group'):
            out.extend(positions(node, types, file)[2])
    return out
