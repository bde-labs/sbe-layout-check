from __future__ import annotations

import re
from .models import InputError, PRIMITIVES, finding
from .schema_loader import integer

UNSIGNED = {'uint8', 'uint16', 'uint32', 'uint64'}
HEADER_MEMBERS = ('blockLength', 'templateId', 'schemaId', 'version')


def number(raw, primitive):
    raw = raw.strip()
    if primitive == 'char' and not re.fullmatch(r'-?[0-9]+', raw):
        if len(raw) == 1 and ord(raw) < 128:
            return ord(raw)
        raise ValueError(raw)
    if primitive in ('float', 'double'):
        return float(raw)
    return integer(raw)


def check(root, types, file):
    out = []
    def add(expected, stated):
        out.append(finding(file, 'schema-rules', expected, stated))
    version = integer(root.get('version', '0'))
    if root.get('byteOrder', 'littleEndian') not in ('littleEndian', 'bigEndian'):
        add('littleEndian or bigEndian', root.get('byteOrder'))
    for node in root.iter():
        if node.tag in ('type', 'composite', 'enum', 'set', 'message', 'field', 'group', 'data', 'validValue', 'choice'):
            v = integer(node.get('sinceVersion', '0'))
            if not 0 <= v <= version:
                add('sinceVersion in [0, %d]' % version, v)
        if node.tag in ('message', 'group'):
            order = {'field': 0, 'group': 1, 'data': 2}
            last = 0
            for child in node:
                if child.tag in order:
                    if order[child.tag] < last:
                        add('field, group, data order', child.tag)
                    last = max(last, order[child.tag])
            if node.tag == 'group' and not any(c.tag == 'field' for c in node):
                add('group with a field', node.get('name'))
        if node.tag not in ('type', 'field'):
            continue
        base = node if node.tag == 'type' else types.get(node.get('type'))
        primitive = (base.get('primitiveType') if base is not None and base.tag == 'type' else node.get('type'))
        if primitive not in PRIMITIVES:
            continue
        spec = PRIMITIVES[primitive]
        attrs = dict(base.attrib) if base is not None else {}
        attrs.update(node.attrib)
        presence = attrs.get('presence', 'required')
        values = {}
        for key in ('minValue', 'maxValue', 'nullValue'):
            if key in attrs:
                try:
                    value = number(attrs[key], primitive)
                    values[key] = value
                    if spec[1] is not None and not spec[1] <= value <= spec[2]:
                        add('%s within wire range' % key, value)
                except (ValueError, OverflowError, InputError):
                    add('valid %s' % key, attrs[key])
        if presence == 'required' and 'nullValue' in attrs:
            add('no nullValue on required value', attrs['nullValue'])
        lo = values.get('minValue', spec[3] if presence == 'optional' or primitive == 'char' else spec[1])
        hi = values.get('maxValue', spec[4] if presence == 'optional' or primitive == 'char' else spec[2])
        null = values.get('nullValue', spec[5])
        if lo is not None and hi is not None and lo > hi:
            add('minValue <= maxValue', [lo, hi])
        if presence == 'optional' and None not in (lo, hi, null) and lo <= null <= hi:
            add('nullValue outside range', null)
    header = types.get('messageHeader')
    if root.get('headerType', 'messageHeader') != 'messageHeader':
        add('messageHeader', root.get('headerType'))
    if header is None or header.tag != 'composite':
        add('messageHeader composite', None)
    else:
        members = {c.get('name'): c for c in header}
        for name in HEADER_MEMBERS:
            if name not in members:
                add('header member ' + name, None)
    def attributes(node):
        seen = set()
        attrs = {}
        while node is not None:
            name = node.get('type') if node.tag in ('ref', 'field') else node.get('encodingType') if node.tag in ('enum', 'set') else None
            attrs = dict(node.attrib, **attrs)
            if not name or name in seen:
                break
            seen.add(name)
            if name in PRIMITIVES and name not in types:
                attrs.setdefault('primitiveType', name)
                break
            node = types.get(name)
        return attrs

    if header is not None and header.tag == 'composite':
        for child in header:
            a = attributes(child)
            constant = a.get('presence', 'required') == 'constant'
            if constant and child.get('name') in HEADER_MEMBERS:
                # The decoder reads these from the wire; a constant has no wire bytes.
                add('non-constant header member ' + child.get('name'), 'constant')
            elif not constant and (a.get('primitiveType') not in UNSIGNED or a.get('length', '1') != '1'):
                add('unsigned scalar header member', a.get('primitiveType'))

    def members(composite):
        return {c.get('name'): c for c in composite} if composite is not None and composite.tag == 'composite' else {}

    def unsigned_scalar(node, required=False):
        if node is None:
            return False
        a = attributes(node)
        return (a.get('primitiveType') in UNSIGNED and a.get('length', '1') == '1'
                and (not required or (a.get('presence', 'required') == 'required' and 'nullValue' not in a)))

    for node in root.iter():
        if node.tag == 'group':
            dimension = types.get(node.get('dimensionType', 'groupSizeEncoding'))
            parts = members(dimension)
            for name in ('blockLength', 'numInGroup'):
                if not unsigned_scalar(parts.get(name)):
                    add('unsigned scalar dimension ' + name, name)
            for child in parts.values():
                a = attributes(child)
                if a.get('presence', 'required') != 'constant' and a.get('primitiveType') not in UNSIGNED:
                    add('unsigned dimension member', child.get('name'))
        if node.tag == 'data':
            composite = types.get(node.get('type'))
            parts = members(composite)
            length, var = parts.get('length'), parts.get('varData')
            if not unsigned_scalar(length, True):
                add('required unsigned scalar data length', node.get('name'))
            a = attributes(var) if var is not None else {}
            if a.get('primitiveType') not in ('uint8', 'char') or a.get('length') != '0':
                add('zero-length byte varData', node.get('name'))
            if composite is not None and length is not None and var is not None and list(composite).index(length) >= list(composite).index(var):
                add('length before varData', node.get('name'))
        if node.tag in ('enum', 'set'):
            a = attributes(node)
            primitive = a.get('primitiveType')
            allowed = UNSIGNED | ({'char'} if node.tag == 'enum' else set())
            if primitive not in allowed or a.get('length', '1') != '1':
                add('scalar encoding for ' + node.tag, primitive)
            children = [c for c in node if c.tag == ('validValue' if node.tag == 'enum' else 'choice')]
            if node.tag == 'enum' and not children:
                add('at least one validValue', node.get('name'))
            names, values = set(), set()
            for child in children:
                try:
                    value = number(child.text or '', primitive) if node.tag == 'enum' else integer(child.text or '')
                except (ValueError, InputError, TypeError):
                    add('valid ordinal', child.text)
                    continue
                if node.tag == 'enum' and primitive in PRIMITIVES:
                    spec = PRIMITIVES[primitive]
                    if spec[1] is not None and not spec[1] <= value <= spec[2]:
                        add('validValue within wire range', value)
                if child.get('name') in names or value in values:
                    add('unique names and values', child.get('name'))
                names.add(child.get('name'))
                values.add(value)
                if node.tag == 'set' and primitive in PRIMITIVES and not 0 <= value < PRIMITIVES[primitive][0] * 8:
                    add('choice ordinal within bit width', value)
    return out
